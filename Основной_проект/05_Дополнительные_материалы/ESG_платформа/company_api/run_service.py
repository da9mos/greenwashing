"""Loopback HTTP interface to an isolated, bounded, single-worker queue."""
from collections import deque
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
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
WAIT=queue.Queue(maxsize=3)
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
    state=read(folder/'state.json')
    if state['status']=='running' and (folder/'progress.json').is_file():
        state.update(read(folder/'progress.json'))
    if state['status'] in ACTIVE:
        state['elapsed']=round(time.time()-state['started'],1)
    return state


def finish(folder,result,**extra):
    with LOCK:
        state=status(folder)
        if state['status'] in ACTIVE:
            state.update(status=result,**extra)
            store(folder/'state.json',state)
        return state


def worker(folder,job):
    from flow_engine import RunError
    from flow_run import run
    def save(**fields):
        store(folder/'progress.json',fields)
    try:
        result=run(read(folder/'state.json')['name'],job,folder,save)
        store(folder/'completed.json',dict(result,status='done'))
    except RunError as error:
        store(folder/'completed.json',dict(status='error',message=str(error)))
    except Exception as error:
        # Only traceback locations, never document data or the contents of HTTP requests.
        print('Run failed',type(error).__name__,[(Path(f.filename).name,f.lineno) for f in traceback.extract_tb(error.__traceback__)])
        raise SystemExit(1)


def execute(folder):
    with LOCK:
        state=status(folder)
        if state['status']!='queued': return
        store(folder/'state.json',dict(state,status='running',message='Начинаем поиск'))
    with tempfile.TemporaryDirectory(prefix='esg-') as tmp:
        proc=subprocess.Popen([sys.executable,'-B','-u',__file__,'worker',folder.name,tmp],
                              start_new_session=True)
        try:
            until=time.monotonic()+1200
            while proc.poll() is None:
                if status(folder)['status']=='cancelled':return
                if time.monotonic()>=until:
                    finish(folder,'error',message='Истекло время обработки. Проверка не завершена.')
                    return
                time.sleep(.25)
            if proc.returncode or not (folder/'completed.json').is_file():
                raise RuntimeError('Worker failed')
            result=read(folder/'completed.json')
            finish(folder,result.pop('status'),**result)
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
        try: folder=WAIT.get(timeout=600)
        except queue.Empty:
            with LOCK: cleanup()
            continue
        try:
            execute(folder)
        except Exception as e:
            print('Queue failure',type(e).__name__)
            finish(folder,'error',message='Ошибка обработки отчётов. Попробуйте позже.')
        finally:
            WAIT.task_done()


def start(name,ip):
    with LOCK:
        now=time.time()
        while RATE and now-RATE[0][0]>3600: RATE.popleft()
        if WAIT.full() or len(RATE)>=20 or sum(x[1]==ip for x in RATE)>=6:
            return 429,dict(message='Очередь заполнена. Повторите позже.')
        if shutil.disk_usage(ROOT).free<1_500_000_000:
            return 503,dict(message='Временно недостаточно места для проверки.')
        RATE.append((now,ip))
        folder=ROOT/uuid.uuid4().hex
        folder.mkdir(mode=0o700)
        state=dict(id=folder.name,name=name,status='queued',stage=0,progress=0,started=now,
                   elapsed=0,reports=[],warnings=[],summary=None,message='Ожидаем начала обработки')
        store(folder/'state.json',state)
        WAIT.put_nowait(folder)
        return 202,state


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
        data=json.dumps(payload or {},ensure_ascii=False,allow_nan=False).encode()
        self.headers_for(code,'application/json; charset=utf-8',len(data))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path=='/ready': return self.reply(200,{'ready':True})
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
        if not name or set(data)!={'name'} or name.isdigit():
            return self.reply(422,dict(message='Введите название компании, например «Сбербанк».'))
        self.reply(*start(name,self.headers.get('X-Real-IP',self.client_address[0])))


if __name__=='__main__':
    if len(sys.argv)==4 and sys.argv[1]=='worker' and re.fullmatch('[a-f0-9]{32}',sys.argv[2]):
        worker(ROOT/sys.argv[2],Path(sys.argv[3]))
    elif len(sys.argv)==1:
        ROOT.mkdir(mode=0o700,exist_ok=True)
        cleanup(start=True)
        threading.Thread(target=consume,daemon=True).start()
        ThreadingHTTPServer(('127.0.0.1',19877),Handler).serve_forever()
