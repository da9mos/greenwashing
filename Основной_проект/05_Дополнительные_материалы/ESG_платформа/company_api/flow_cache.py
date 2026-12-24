"""Reuse only server-generated, completed jobs. No lookup by the user's search string."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time
from zipfile import BadZipFile, ZipFile

from deepseek_api import MODEL
from flow_engine import rc, sources
import flow_reuse


def candidates(company, age):
    if not os.getenv('STATE_DIRECTORY'):
        return
    root = Path(os.environ['STATE_DIRECTORY']) / 'runs'
    now = time.time()
    results = []
    for folder in root.glob('*'):
        if not re.fullmatch('[a-f0-9]{32}', folder.name) or folder.is_symlink():
            continue
        try:
            state = json.loads((folder / 'state.json').read_bytes())
            if (state['status'] == 'done' and not state.get('reused') and 0 <= now - state['started'] < age
                    and state['reports'] and state['reports'][0]['title'].startswith(company + ' · ')):
                results.append((state['started'], folder, state))
        except (KeyError, ValueError, TypeError, OSError, AttributeError):
            continue
    yield from sorted(results, reverse=True)


def verified_json(archive, prefix, name, hashes):
    entry = archive.getinfo(prefix + name)
    if entry.file_size > 5_000_000:
        raise ValueError('Oversized archive metadata')
    raw = archive.read(entry)
    if hashlib.sha256(raw).hexdigest() != hashes[name]:
        raise ValueError('Invalid archive checksum')
    return json.loads(raw)


def annotations(reports, bundles, system, decode):
    """Revalidate every saved tag against the exact same packet and original source span."""
    fields = ('company', 'report_id', 'pdf_source_sha256', 'packaged_md_sha256')
    def identity(items):
        return [tuple(r[k] for k in fields) for r in items]
    signature = identity(reports)
    company = reports[0]['company']
    prefix = company + '/'
    prompts = [rc.digest(system + '\n' + text) for text, _ in bundles]
    saved = {}
    for started, folder, state in candidates(company, 7 * 86400):
        if state.get('reused_at') or len(state['reports']) != len(reports):
            continue
        try:
            with ZipFile(folder / 'result.zip') as archive:
                hashes = json.loads(archive.read(prefix + 'sha256.json'))
                def load(name):
                    return verified_json(archive, prefix, 'Источники/' + name + '.json', hashes)
                if identity(load('reports')) != signature or load('engine') != sources:
                    continue
                calls = load('calls')
                usage = [v for v in calls['usage'] if v['kind'] == 'extraction']
                if not usage or any(v['model'] != MODEL for v in usage):
                    continue
                decisions = {(d['report_id'], d['ref']): (d['code'], d['anchor'])
                             for d in load('decisions')}
                for item in calls['requests']:
                    i = item['packet'] - 1
                    if (i in saved or not 0 <= i < len(bundles) or not item['model_ok']
                            or item.get('cached_at') or item['prompt_sha256'] != prompts[i]
                            or item['rejected'] or item['model_ids'] != item['blocks']):
                        continue
                    ids = bundles[i][1]
                    if item['blocks'] != len(ids) or not any(v['status'] == 'ok' for v in usage):
                        continue
                    entries = [[n, *decisions[row[:2]]] for n, row in ids.items() if row[:2] in decisions]
                    subset, errors = decode({'items': entries}, ids)
                    if errors or len(subset) != len(ids) or any(subset.get(row[:2]) != decisions[row[:2]]
                                                               for row in ids.values()):
                        continue
                    saved[i] = (subset, dict(item, cached_at=started))
        except (KeyError, IndexError, TypeError, ValueError, OSError, BadZipFile):
            continue
        if len(saved) == len(bundles):
            break
    return saved


def fingerprint(found, requested_form=''):
    """Include every report, its edition and origin, the worker version and the pinned engine."""
    code = Path(__file__).parent
    digest = hashlib.sha256()
    for path in sorted([*code.glob('flow_*.py'), code/'evidence.py', code/'deepseek_api.py']):
        digest.update(path.read_bytes())
    docs = [(d['company'],d.get('code'),d['year'],d['type'],d['url'],d['pages'],
             d.get('sha256') or rc.base.sha(d['path'])) for d in found]
    digest.update(json.dumps([docs, requested_form, sources], sort_keys=True).encode())
    return digest.hexdigest()


def recent(company, signature, target, found):
    """Use the queue's retention policy and revalidate downloads, code and both artifacts."""
    for started, folder, state in candidates(company, flow_reuse.MAX_AGE):
        if state.get('reused_at') or state.get('fingerprint') != signature:
            continue
        info = state.get('summary') or {}
        if not info.get('claims') or info.get('reviewed') != info['claims'] or not info.get('model_complete'):
            continue
        try:
            files = ['result.zip', 'result.xlsx']
            if any(rc.base.sha(folder / name) != state['files'][name] for name in files):
                continue
            if not flow_reuse.checked(folder, company, found):
                continue
            for name in files:
                shutil.copyfile(folder / name, target / name)
            return dict(stage=6, progress=100, message='Открыта недавняя проверка',
                        reports=state['reports'], summary=info, warnings=state['warnings'],
                        reused=True, checked_at=started, reused_at=started)
        except (KeyError, TypeError, ValueError, OSError, BadZipFile):
            continue
