"""Loopback HTTP interface to an isolated, bounded, multi-user queue."""
from collections import deque
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import discovery
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid

import catalog

ROOT=Path(os.environ['STATE_DIRECTORY'])/'runs'
LOCK=threading.RLock()
JOBS=threading.Condition(LOCK)
WORKERS=2
LIMIT=12
WAIT=deque()
GROUPS={}   # validated company key -> running or queued work
MEMBER={}   # private ticket folder -> group, removed on completion/cancellation
MIN_FREE=700_000_000
RESERVE=550_000_000
RATE=deque()
BASE='/esg/api/run'
ORIGIN='https://synapt.tech'
ROUTE=re.compile(r'/esg/api/run/([a-f0-9]{32})(?:/(cancel|workbook|download))?')
ACTIVE={'queued','running'}
TTL=7*86400
FILES={'workbook':('result.xlsx','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
       'download':('result.zip','application/zip')}


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def store(path,value):
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    temp.replace(path)


def status(folder):
    with LOCK:
        state=read(folder/'state.json')
        group=MEMBER.get(folder)
        if group:
            if group['running']:
                state.update(status='running',message='Начинаем поиск')
                progress=group['owner']/'progress.json'
                if progress.is_file(): state.update(read(progress))
            else:
                state['position']=WAIT.index(group)+1
                state['message']=f"Место в очереди — {state['position']}. Можно вернуться по ссылке."
        if state['status'] in ACTIVE:
            state['elapsed']=round(max(0,time.time()-state['started']),1)
        return state


def finish(folder,result,**extra):
    with LOCK:
        state=status(folder)
        if state['status'] in ACTIVE:
            state.update(status=result,**extra)
            state.pop('position',None)
            store(folder/'state.json',state)
            group=MEMBER.pop(folder,None)
            if group:
                group['members'].remove(folder)
                if not group['members']:
                    if not group['running']: WAIT.remove(group)
                    GROUPS.pop(group['key'],None)
        return state


def deliver(group,result,**fields):
    with LOCK:
        for folder in list(group['members']):
            if result=='done' and folder!=group['owner']:
                for filename,_ in FILES.values():
                    os.link(group['owner']/filename,folder/filename)
            finish(folder,result,**fields)


def worker(folder,job):
    from flow_engine import RunError
    from flow_run import run
    def save(**fields):
        store(folder/'progress.json',fields)
    try:
        initial=read(folder/'state.json')
        result=run(initial['name'],job,folder,save,refresh=initial.get('refresh',False))
        store(folder/'completed.json',dict(result,status='done'))
    except RunError as error:
        store(folder/'completed.json',dict(status='error',message=str(error)))
    except Exception as error:
        # Only traceback locations, never document data or the contents of HTTP requests.
        print('Run failed',type(error).__name__,[(Path(f.filename).name,f.lineno) for f in traceback.extract_tb(error.__traceback__)])
        raise SystemExit(1)


def execute(group):
    folder=group['owner']
    if shutil.disk_usage(ROOT).free<MIN_FREE+RESERVE:
        deliver(group,'error',message='Временно недостаточно места для проверки. Повторите позже.')
        return
    with tempfile.TemporaryDirectory(prefix='esg-') as tmp:
        proc=subprocess.Popen([sys.executable,'-B','-u',__file__,'worker',folder.name,tmp],
                              start_new_session=True)
        try:
            until=time.monotonic()+1200
            while proc.poll() is None:
                if not group['members']:return
                if time.monotonic()>=until:
                    deliver(group,'error',message='Истекло время обработки. Проверка не завершена.')
                    return
                time.sleep(.25)
            if proc.returncode or not (folder/'completed.json').is_file():
                raise RuntimeError('Worker failed')
            result=read(folder/'completed.json')
            deliver(group,result.pop('status'),**result)
        finally:
            if proc.poll() is None:
                try: os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError: pass
                proc.wait()


def cleanup(start=False):
    for folder in ROOT.iterdir():
        if not re.fullmatch('[a-f0-9]{32}',folder.name) or folder.is_symlink():continue
        if not (folder/'state.json').is_file(): continue
        st=status(folder)
        if start and st['status'] in ACTIVE:
            finish(folder,'error',message='Обработка прервана после перезапуска сервера. Запустите поиск заново.')
        elif st['status'] not in ACTIVE and time.time()-st['started']>TTL:
            shutil.rmtree(folder)


def consume():
    while True:
        with JOBS:
            while not WAIT:
                if not JOBS.wait(timeout=600): cleanup()
            group=WAIT.popleft()
            group['running']=True
        try:
            execute(group)
        except Exception as e:
            print('Queue failure',type(e).__name__)
            deliver(group,'error',message='Ошибка обработки отчётов. Попробуйте позже.')


def start(name,ip,refresh=False):
    # Equal jobs share expensive work, never a ticket or a cancellation capability.
    form=catalog.RU_FORM.match(catalog.norm(name))
    key=(discovery._key(discovery._company(name)),refresh,form[0].strip() if form else '')
    if not key[0] or re.search(r'[:/@\?#]',name):
        return 422,dict(message='Введите название компании.')
    with JOBS:
        now=time.time()
        while RATE and now-RATE[0][0]>3600: RATE.popleft()
        group=GROUPS.get(key)
        if sum(addr==ip for _,addr,_ in RATE)>=36 or len(RATE)>=160:
            return 429,dict(message='Слишком много запусков. Повторите позже.')
        if not group:
            if len(WAIT)>=LIMIT:
                return 429,dict(message='Все места в очереди заняты. Повторите через минуту.')
            if sum(fresh for _,_,fresh in RATE)>=40 or sum(fresh and addr==ip for _,addr,fresh in RATE)>=16:
                return 429,dict(message='Достигнут часовой лимит новых проверок. Повторите позже.')
            if shutil.disk_usage(ROOT).free<MIN_FREE+RESERVE:
                return 503,dict(message='Временно недостаточно места для проверки.')
        folder=ROOT/uuid.uuid4().hex
        folder.mkdir(mode=0o700)
        state=dict(id=folder.name,name=name,status='queued',stage=0,progress=0,started=now,
                   elapsed=0,reports=[],warnings=[],summary=None,message='Ожидаем начала обработки',
                   refresh=refresh)
        store(folder/'state.json',state)
        RATE.append((now,ip,group is None))
        if not group:
            group=GROUPS[key]=dict(owner=folder,key=key,running=False,members=set())
            WAIT.append(group)
        group['members'].add(folder)
        MEMBER[folder]=group
        JOBS.notify()
        return 202,status(folder)


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def headers_for(self,code,kind,size):
        self.send_response(code)
        self.send_header('Content-Type',kind)
        self.send_header('Content-Length',str(size))
        self.send_header('Cache-Control','private, no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')

    def reply(self,code,payload=None):
        # Existing links can still refer to runs produced with older UI messages.
        if payload:
            payload=dict(payload)
            if payload.get('message'):
                payload['message']=payload['message'].replace('DeepSeek','модели')
            if payload.get('warnings'):
                payload['warnings']=[w.replace('к DeepSeek','к модели').replace('DeepSeek','модели')
                                     for w in payload['warnings']]
        data=json.dumps(payload or {},ensure_ascii=False,allow_nan=False).encode()
        self.headers_for(code,'application/json; charset=utf-8',len(data))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path=='/ready':
            with LOCK:
                return self.reply(200,dict(ready=True,workers=WORKERS,queued=len(WAIT),running=len(GROUPS)-len(WAIT)))
        hit=ROUTE.fullmatch(self.path)
        if not hit or hit[2]=='cancel': return self.reply(404)
        folder=ROOT/hit[1]
        try:
            state=status(folder)
            if not hit[2]: return self.reply(200,state)
            if state['status']!='done': return self.reply(409)
            name,kind=FILES[hit[2]]
            with (folder/name).open('rb') as f:
                self.headers_for(200,kind,os.fstat(f.fileno()).st_size)
                self.send_header('Content-Disposition','attachment; filename="esg-'+hit[1][:10]+Path(name).suffix+'"')
                self.end_headers()
                shutil.copyfileobj(f,self.wfile)
        except FileNotFoundError: return self.reply(404)
        except (BrokenPipeError,ConnectionResetError): return

    def do_POST(self):
        if self.headers.get('Origin')!=ORIGIN or self.headers.get('Sec-Fetch-Site','same-origin')!='same-origin':
            return self.reply(403)
        if self.headers.get_content_type()!='application/json' or self.headers.get('Transfer-Encoding'):
            return self.reply(415)
        try:
            size=int(self.headers.get('Content-Length','0'))
            if not 1<=size<=768: return self.reply(413)
            data=json.loads(self.rfile.read(size).decode())
            if not isinstance(data,dict): return self.reply(400)
        except (ValueError,RecursionError): return self.reply(400)
        hit=ROUTE.fullmatch(self.path)
        if hit and hit[2]=='cancel' and not data:
            try: return self.reply(200,finish(ROOT/hit[1],'cancelled',message='Проверка отменена'))
            except FileNotFoundError:return self.reply(404)
        if self.path!=BASE: return self.reply(404)
        name=catalog.clean(data.get('name'))
        if not name or set(data)-{'name','refresh'} or type(data.get('refresh',False)) is not bool or name.isdigit():
            return self.reply(422,dict(message='Введите название компании, например «Сбербанк».'))
        self.reply(*start(name,self.headers.get('X-Real-IP',self.client_address[0]),data.get('refresh',False)))


if __name__=='__main__':
    if len(sys.argv)==4 and sys.argv[1]=='worker' and re.fullmatch('[a-f0-9]{32}',sys.argv[2]):
        worker(ROOT/sys.argv[2],Path(sys.argv[3]))
    elif len(sys.argv)==1:
        ROOT.mkdir(mode=0o700,exist_ok=True)
        cleanup(start=True)
        for _ in range(WORKERS):
            threading.Thread(target=consume,daemon=True).start()
        ThreadingHTTPServer(('127.0.0.1',19877),Handler).serve_forever()
