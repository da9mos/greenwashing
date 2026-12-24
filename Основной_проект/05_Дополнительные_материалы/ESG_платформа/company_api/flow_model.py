"""Model access for the pipeline. No user-supplied host, model, tools or prompt."""
import json
import os
from pathlib import Path
import threading
import time
from urllib.error import HTTPError

import catalog
import deepseek_api as provider

# The pipeline budget is separate from the chat and company lookup allowances. Failed attempts count.
class Reviewer:
    def __init__(self):
        self.lock=threading.Lock()
        self.calls=[]
        self.remaining=8

    def request(self, system, prompt, *, extraction=False):
        entry={'kind':'extraction' if extraction else 'evidence','model':provider.MODEL,'input_chars':len(prompt)+len(system)}
        started=time.monotonic()
        with self.lock:
            self.calls.append(entry)
        try:
            if len(prompt)+len(system) > (970000 if extraction else 52000):
                entry['status']='too_large'
                return None
            if os.environ.get('ESG_REMOTE_MODEL')!='1':
                entry['status']='disabled'
                return None
            credential=Path(os.environ['CREDENTIALS_DIRECTORY'])/'deepseek'
            token=credential.read_text().strip()
            if not token:
                entry['status']='disabled'
                return None
            with self.lock:
                if self.remaining<=0 or not provider.reserve('pipeline'):
                    entry['status']='run_limit' if self.remaining<=0 else 'quota'
                    return None
                self.remaining-=1
            body=json.dumps({'model':provider.MODEL,'messages':[
                {'role':'system','content':system},{'role':'user','content':prompt}],
                'response_format':{'type':'json_object'}, 'stream':False,'temperature':0,
                'thinking':{'type':'disabled'},'max_tokens':8192 if extraction else 3000},ensure_ascii=False).encode()
            reply= catalog.fetch(provider.ENDPOINT,data=body,
                  headers={'Content-Type':'application/json','Authorization':'Bearer '+token},
                  timeout=320 if extraction else 65,limit=1_600_000)
            choice=reply['choices'][0]
            entry['usage']={k:v for k,v in reply.get('usage',{}).items()
                            if k in ('prompt_tokens','completion_tokens') and type(v)==int}
            if choice['finish_reason']!='stop':
                entry['status']='incomplete'
                return None
            decoded=json.loads(choice['message']['content'])
            if not isinstance(decoded,dict):
                entry['status']='format'
                return None
            entry['status']='ok'
            return decoded
        except HTTPError as e:
            entry['status']='http_'+str(e.code)
        except Exception as e:
            entry['status']=type(e).__name__
        finally:
            entry['seconds']=round(time.monotonic()-started,2)
        return None
