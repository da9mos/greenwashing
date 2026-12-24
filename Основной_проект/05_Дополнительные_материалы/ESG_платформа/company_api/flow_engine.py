"""Bind to a pinned, read-only copy of the real one-company runner (no CLI model privileges)."""
import hashlib
import json
import os
from pathlib import Path
import sys

from prepare_engine import REVISION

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
