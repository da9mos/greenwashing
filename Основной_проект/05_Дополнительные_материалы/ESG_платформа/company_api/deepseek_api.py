"""Fixed upstream, systemd credential, and one shared limit for this demo."""
import datetime as dt
import json
import os
import sqlite3
from pathlib import Path

import catalog

ENDPOINT = 'https://api.deepseek.com/chat/completions'
MODEL = 'deepseek-flash'
DAILY_MAX = 20
NAME_MAX = 4


def reserve(kind):
    # Commit before the HTTP request. Timeouts use an attempt too.
    day = dt.datetime.now(dt.timezone.utc).date().isoformat()
    path = Path(os.environ['STATE_DIRECTORY']) / 'model-budget.sqlite'
    with sqlite3.connect(path, timeout=.5) as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS spend (day TEXT PRIMARY KEY, used INTEGER NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS lookups (day TEXT PRIMARY KEY, used INTEGER NOT NULL)')
        db.execute('INSERT OR IGNORE INTO spend VALUES(?,0)', (day,))
        if db.execute('SELECT used FROM spend WHERE day=?', (day,)).fetchone()[0] >= DAILY_MAX:
            return False
        if kind == 'name':
            db.execute('INSERT OR IGNORE INTO lookups VALUES(?,0)', (day,))
            if not db.execute('UPDATE lookups SET used=used+1 WHERE day=? AND used<?',
                              (day, NAME_MAX)).rowcount:
                return False
        db.execute('UPDATE spend SET used=used+1 WHERE day=?', (day,))
        return True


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
        result = catalog.fetch(ENDPOINT, data=json.dumps(payload,ensure_ascii=False).encode(),
                    headers={'Content-Type':'application/json','Authorization':'Bearer '+key},
                    timeout=13 if chat else 2.2, limit=32768)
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
