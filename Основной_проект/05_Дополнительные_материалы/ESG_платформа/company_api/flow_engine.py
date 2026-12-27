"""Use a pinned engine in the service and repository sources in the local CLI."""
import hashlib
import json
import os
from pathlib import Path
import sys

from prepare_engine import REVISION

if os.environ.get('ESG_LOCAL_CHECKOUT') == '1':
    # The CLI reads the current project. The service still requires its audited, pinned build.
    from prepare_engine import PARTS, REPO, ROOT
    import subprocess
    ENGINE = REPO
    try:
        REVISION = subprocess.check_output(['git', '-C', str(REPO), 'rev-parse', 'HEAD'],
                                           stderr=subprocess.DEVNULL, text=True, timeout=5).strip()
    except (OSError, subprocess.SubprocessError):
        REVISION = 'local'
    files = [Path(ROOT)/folder/name for folder, names in PARTS.items() for name in names]
    files.extend(p.relative_to(ENGINE) for p in sorted(Path(__file__).resolve().parent.glob('*.py'))
                 if p.name.startswith('flow_') or p.name in ('evidence.py','catalog.py','discovery.py','deepseek_api.py'))
    files.extend((Path('company.py'), Path(__file__).resolve().with_name('reports_seed.json').relative_to(ENGINE)))
    sources = dict(revision=REVISION, mode='checkout', sha256={
        str(k): hashlib.sha256((ENGINE/k).read_bytes()).hexdigest() for k in files})
else:
    ENGINE = Path(os.environ.get('ESG_ENGINE', Path(__file__).parent / 'engine')).resolve()
    sources = json.loads((ENGINE / 'sources.json').read_text())
    if sources['revision'] != REVISION or any(
            hashlib.sha256((ENGINE/k).read_bytes()).hexdigest() != v for k,v in sources['sha256'].items()):
        raise RuntimeError('Unexpected processing scripts')
PROJECT = ENGINE / 'Основной_проект'
sys.path[:0] = [str(PROJECT/'06_Прогон_корпуса'), str(PROJECT/'04_Итоги_проверки')]
import run_company as rc
import run_local as local
from register_report import register
import prepare_company_export as final_export
from iteration3 import register_decision


def write_json(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


class RunError(Exception):
    """Only these curated errors are returned to the user."""
