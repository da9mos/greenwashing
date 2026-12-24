"""Fixed upstream and separate persistent quotas for short questions and long documents."""
import datetime as dt
import json
import os
import http.client
import threading
import time
from contextlib import closing
import sqlite3
import select
from pathlib import Path

import catalog

ENDPOINT = 'https://api.deepseek.com/chat/completions'
MODEL = 'deepseek-flash'
DAILY_MAX = 20
CHAT_MAX = 200
NAME_MAX = 4


def reserve(kind):
    # Commit before the HTTP request. Timeouts use an attempt too.
    day = dt.datetime.now(dt.timezone.utc).date().isoformat()
    path = Path(os.environ['STATE_DIRECTORY']) / 'model-budget.sqlite'
    limits={'report':('chat_requests',CHAT_MAX),'pipeline':('spend',DAILY_MAX),'name':('lookups',NAME_MAX)}
    table,cap=limits[kind]
    # Keep the original pipeline counter intact across deployment and restarts.
    with closing(sqlite3.connect(path,timeout=2)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute(f'CREATE TABLE IF NOT EXISTS {table} (day TEXT PRIMARY KEY, used INTEGER NOT NULL)')
        db.execute(f'INSERT OR IGNORE INTO {table} VALUES(?,0)', (day,))
        return bool(db.execute(f'UPDATE {table} SET used=used+1 WHERE day=? AND used<?',
                               (day,cap)).rowcount)


_connections=threading.local()


def chat_post(data,headers):
    # One TLS connection per chat worker. No redirects or unverified TLS.
    # Never replay a POST after it has been sent. A dropped response may still be billed.
    conn=getattr(_connections,'conn',None)
    if conn and (time.monotonic()-_connections.last>15 or conn.sock is None
                 or select.select([conn.sock],[],[],0)[0]):
        conn.close()
        conn=None
    if not conn:
        conn=http.client.HTTPSConnection('api.deepseek.com',timeout=11)
    _connections.conn=None
    try:
        conn.request('POST','/chat/completions',body=data,headers=headers)
        with conn.getresponse() as response:
            if response.status!=200: return None
            body=response.read(32769)
            if len(body)>32768: return None
            data=json.loads(body)
            if not response.will_close and conn.sock is not None:
                _connections.last=time.monotonic()
                _connections.conn=conn
            return data
    finally:
        if _connections.conn is None:conn.close()


def complete(kind, system, prompt):
    if os.getenv('ESG_REMOTE_MODEL') != '1' or kind not in ('report','name'):
        return None
    try:
        key = (Path(os.environ['CREDENTIALS_DIRECTORY']) / 'deepseek').read_text().strip()
        chat = kind == 'report'
        if not key or len(prompt) > (10000 if chat else 400):
            return None
        payload = {
            'model': MODEL, 'thinking': {'type': 'disabled'}, 'stream': False,
            'temperature': 0, 'max_tokens': 480 if chat else 4,
            'messages': [{'role': 'system','content': system}, {'role': 'user','content': prompt}]
        }
        if chat:
            payload['response_format'] = {'type':'json_object'}
        if not reserve(kind):
            return None
        encoded=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()
        headers={'Content-Type':'application/json','Authorization':'Bearer '+key,'Accept':'application/json'}
        result=(chat_post(data=encoded,headers=headers) if chat else
                catalog.fetch(ENDPOINT,data=encoded,headers=headers,timeout=2.2,limit=32768))
        choice = result['choices'][0]
        if choice['finish_reason'] != 'stop':
            return None
        content = choice['message']['content'].strip()
        if not content or key in content:
            return None
        return json.loads(content) if chat else content
    except Exception:
        # Never pass provider errors, headers, prompts or raw responses to the client/log.
        return None
