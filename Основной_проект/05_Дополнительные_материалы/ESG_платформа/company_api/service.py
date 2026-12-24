"""Isolated company-name endpoint, bound to loopback behind nginx."""
import collections
import concurrent.futures as futures
import ipaddress
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import catalog
import deepseek_api
import report_chat

ROUTE = '/esg/api/company'
ORIGINS = {'https://synapt.tech', 'https://www.synapt.tech'}
LOCAL = 'http://127.0.0.1:19875/v1/completions'
CHAT_ROUTE = '/esg/api/chat'
CHAT_CAPACITY = 6
CHAT_PER_MINUTE = 15
CHAT_SLOTS = threading.BoundedSemaphore(CHAT_CAPACITY)
CHAT_WORKERS = futures.ThreadPoolExecutor(max_workers=CHAT_CAPACITY,thread_name_prefix='esg-report')
CHAT_WINDOW = collections.deque()
CACHE = collections.OrderedDict()
WINDOW = collections.deque()
LOCK = threading.Lock()
CAPACITY = threading.BoundedSemaphore(6)
MODEL_SLOT = threading.BoundedSemaphore(1)
DIRECTORIES = futures.ThreadPoolExecutor(max_workers=6,thread_name_prefix='esg-directory')
MODEL = futures.ThreadPoolExecutor(max_workers=1,thread_name_prefix='esg-model')


def admit(ip, now, chat=False):
    with LOCK:
        while WINDOW and WINDOW[0][0]<=now-60:
            WINDOW.popleft()
        if chat:
            while CHAT_WINDOW and CHAT_WINDOW[0][0]<=now-60:
                CHAT_WINDOW.popleft()
            if len(CHAT_WINDOW)>=90 or sum(who==ip for _,who in CHAT_WINDOW)>=CHAT_PER_MINUTE:
                return False
            CHAT_WINDOW.append((now,ip))
            return True
        if len(WINDOW)>=80 or sum(who==ip for _,who in WINDOW)>=15:
            return False
        WINDOW.append((now,ip))
        return True


def cached(key):
    with LOCK:
        val=CACHE.get(key)
        if val and val[0]>time.monotonic():
            CACHE.move_to_end(key)
            return val[1]
        CACHE.pop(key,None)
        return None


def store(key,result):
    ttl={'verified':12*3600,'ambiguous':600,'unknown':90}.get(result['status'])
    if ttl and not result['deepseek'] and os.getenv('ESG_LOCAL_MODEL')=='1':
        ttl=min(ttl,90)
    if ttl:
        with LOCK:
            CACHE[key]=(time.monotonic()+ttl,result)
            if len(CACHE)>800: CACHE.popitem(last=False)
    return result


def slot_prompt(query, name):
    # Names have already passed an independent, exact directory match.
    left, right = catalog.short(query)[:100], catalog.short(name)[:100]
    return ('Company matching. 1=same name; 0=different.\n'
            f'Gaz|Gaz:1\nTesla|Intel:0\n{left}|{right}:')


def model_choice(query,name):
    if os.getenv('ESG_REMOTE_MODEL')=='1':
        # The API only sees the two normalized, independently matched names.
        names=json.dumps([catalog.short(query)[:100],catalog.short(name)[:100]],ensure_ascii=False)
        vote=deepseek_api.complete('name','Two company names. Reply with exactly 1 for the same name or 0 for different names. No other text.',names)
        if vote in ('0','1'):
            return int(vote)
    if os.getenv('ESG_LOCAL_MODEL')!='1':
        return None
    try:
        payload={'model':'deepseek-company','temperature':0,'stream':False,'max_tokens':1,
                 'prompt':slot_prompt(query,name),'grammar':'root ::= [01]'}
        j=catalog.fetch(LOCAL, data=json.dumps(payload,ensure_ascii=False).encode(),
                        headers={'Content-Type':'application/json'},timeout=3.3,limit=16384)
        vote=j['choices'][0]['text'].strip()
        if vote in ('0','1'):
            return int(vote)
    except Exception:
        return None


def confirm(query, outcome):
    # Never use a model to disambiguate different legal entities with the same name.
    if outcome['status']!='verified' or query.isdigit(): return False
    if not MODEL_SLOT.acquire(blocking=False): return False
    try:
        job=MODEL.submit(model_choice,query,outcome['name'])
    except RuntimeError:
        MODEL_SLOT.release()
        return False
    job.add_done_callback(lambda _: MODEL_SLOT.release())
    try:
        return job.result(timeout=3.5)==1
    except futures.TimeoutError:
        return False


def resolve(name):
    query=catalog.ALIASES.get(catalog.norm(name),name)
    key=catalog.norm(query)
    hit=cached(key)
    if hit: return hit
    if query.isdigit():
        sources=[catalog.egrul]+([catalog.gleif] if len(query)==13 else [])
    elif re.search(r'[а-яё]',query,re.I):
        sources=[catalog.gleif,catalog.wikidata,catalog.egrul]
        if catalog.RU_FORM.match(catalog.norm(query)):
            sources=[catalog.egrul,catalog.gleif,catalog.wikidata]
    else:
        sources=[catalog.sec,catalog.gleif,catalog.wikidata]
    deadline=time.monotonic()+5.3
    hits=0
    for source in sources:
        remaining=deadline-time.monotonic()
        if remaining<.15: break
        try:
            outcome=DIRECTORIES.submit(source,query).result(timeout=min(remaining,3.7))
            hits+=1
        except Exception:
            continue
        if not outcome: continue
        # Evidence precedes inference. No model-supplied records can be served.
        outcome['deepseek']=confirm(query,outcome)
        return store(key,outcome)
    return store(key,dict(status='unknown' if hits else 'unavailable',name=name,deepseek=False))


class Handler(BaseHTTPRequestHandler):
    server_version='Company'
    sys_version=''
    def log_message(self,*args):
        pass

    def send_result(self,code,out=None):
        public=dict(out or {'status':'unavailable','name':''})
        if 'deepseek' in public:
            public['name_confirmed']=public.pop('deepseek')
        body=json.dumps(public,
                        ensure_ascii=False,separators=(',',':')).encode()
        self.send_response(code)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        if code==429: self.send_header('Retry-After','60')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        # Local readiness only. nginx exposes no GET method or health path.
        if self.path=='/ready':
            return self.send_result(200,{'ready':True})
        self.send_result(405)

    def ask(self,body):
        if not CHAT_SLOTS.acquire(blocking=False):
            return self.send_result(429)
        started=time.monotonic()
        try:
            job=CHAT_WORKERS.submit(report_chat.respond,body)
        except RuntimeError:
            CHAT_SLOTS.release()
            return self.send_result(503)
        job.add_done_callback(lambda _: CHAT_SLOTS.release())
        try:
            result=job.result(timeout=15)
        except Exception:
            result={'status':'unavailable'}
        try:
            print('chat',result['status'],round(time.monotonic()-started,3),flush=True)
            self.send_result(200,result)
        except (ConnectionError,TimeoutError):
            pass

    def do_POST(self):
        self.connection.settimeout(4)
        chat=self.path==CHAT_ROUTE
        if not chat and self.path!=ROUTE: return self.send_result(404)
        if chat and self.headers.get('Origin') not in ORIGINS:
            return self.send_result(403)
        if self.headers.get('Origin') and self.headers['Origin'] not in ORIGINS:
            return self.send_result(403)
        if self.headers.get('Sec-Fetch-Site') not in (None,'same-origin','none'):
            return self.send_result(403)
        if self.headers.get_content_type()!='application/json': return self.send_result(415)
        length=self.headers.get('Content-Length','')
        if not re.fullmatch(r'[0-9]{1,4}',length) or not 1<=int(length)<=(2048 if chat else 768):
            return self.send_result(413)
        try:
            ip=str(ipaddress.ip_address(self.headers.get('X-Real-IP',self.client_address[0])))
            body=json.loads(self.rfile.read(int(length)).decode('utf8'))
            if chat:
                if not report_chat.validate(body): raise ValueError
            elif not isinstance(body,dict) or set(body)!={'name'}:
                raise ValueError
        except (ValueError,TypeError,OSError,RecursionError):
            return self.send_result(400)
        if not admit(ip,time.monotonic(),chat): return self.send_result(429)
        if chat:
            return self.ask(body)
        name=catalog.clean(body['name'])
        if not name: return self.send_result(400,{'status':'unknown','name':'','deepseek':False})
        if not CAPACITY.acquire(blocking=False): return self.send_result(429)
        try:
            result=resolve(name)
            self.send_result(200,result)
        except (ConnectionError,TimeoutError):
            pass
        except Exception:
            self.send_result(503)
        finally:
            CAPACITY.release()


if __name__=='__main__':
    server=ThreadingHTTPServer(('127.0.0.1',19874),Handler)
    server.serve_forever()
