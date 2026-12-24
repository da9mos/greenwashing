"""Fast path only after discovery and a byte-for-byte match of fresh downloads."""
import hashlib
import json
import os
import time
import zipfile

from flow_engine import sources

MAX_AGE=12*3600


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked(folder,company,found):
    root=company+'/'
    with zipfile.ZipFile(folder/'result.zip') as z:
        def load(rel):
            return json.loads(z.read(root+rel))
        if load('Источники/engine.json')!=sources: return False
        reports=load('Источники/reports.json')
        originals=sorted((int(r['year']),r['report_type'],r['physical_pages'],r['pdf_source_url'],
                          r['pdf_source_sha256']) for r in reports if r['company']==company)
        current=sorted((int(d['year']),d['type'],d['pages'],d['url'],d['sha256']) for d in found)
        if current!=originals or len(reports)!=len(current): return False
        calls=load('Источники/calls.json')['requests']
        if not calls or not all(c['model_ok'] for c in calls): return False
        files=load('sha256.json')
        book=f'Реестры/{company}/{company}.xlsx'
        if files[book]!=digest((folder/'result.xlsx').read_bytes()): return False
        if set(z.namelist())!={root+p for p in [*files,'sha256.json']}: return False
        return all(digest(z.read(root+path))==sha for path,sha in files.items())


def recent(target,company,found):
    if target.parent.name!='runs' or not all(d.get('sha256') for d in found): return
    candidates=[]
    for path in target.parent.glob('*/state.json'):
        if path.parent==target: continue
        try:
            state=json.loads(path.read_bytes())
            if (state['status']=='done' and not state.get('reused') and state.get('summary')
                    and 0<=time.time()-state['started']<MAX_AGE
                    and len(state['reports'])==len(found)):
                candidates.append((state['started'],path.parent,state))
        except (KeyError,ValueError,TypeError,OSError):
            continue
    for started,folder,state in sorted(candidates,reverse=True):
        try:
            if not checked(folder,company,found): continue
            os.link(folder/'result.zip',target/'result.zip')
            try:
                os.link(folder/'result.xlsx',target/'result.xlsx')
            except OSError:
                (target/'result.zip').unlink()
                raise
            return dict(summary=state['summary'],warnings=state.get('warnings',[]),
                        checked_at=started,reused=True)
        except (KeyError,ValueError,TypeError,OSError,zipfile.BadZipFile):
            continue
