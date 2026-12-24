"""Collect an audited subset of the pinned Git object without checking out another branch."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys

REVISION = '2c8d418b0ef34048f921864697134060d2bb2eb4'
ROOT = 'Основной_проект'
REPO = Path(__file__).resolve().parents[4]
PARTS = {
    '02_Аналитика_заявлений/Агент/scripts': [
        'register_report.py', 'esg_agent_v3.py', 'esg_agent_v3_1.py', 'review_response.py',
        'iteration3.py', 'prepare_corpus.py', 'quote_assembly.py', 'annual_table.py'],
    '02_Аналитика_заявлений/Агент/agent': [
        'esg_agent_v3_1.md', 'iteration3.md', 'taxonomy_v3_1.csv', 'decision_rules_v3_1.json'],
    '03_Фактчекинг/Агент': ['FACT_CHECK_AGENT.md', 'SOURCES.md', 'factcheck.py', 'longitudinal.py'],
    '04_Итоги_проверки': ['prepare_company_export.py', 'annotate_company_workbook.py',
                          'build_company_excel.mjs', 'verify_register.py'],
    '05_Дополнительные_материалы/ESG_платформа': ['worker.py'],
    '06_Прогон_корпуса': ['run_company.py', 'run_corpus.py', 'iteration3_scorecard.py',
                          'run_local.py','run_longitudinal.py','local_selection.py','pdf_index.py',
                          'Мастер_промпт.md','Итерация_3/Оценка_эталона_150/gold_150_v2.csv'],
    '': ['Новая_компания.md']
}


def prepare(dest):
    if dest.exists():
        raise FileExistsError('Build into a fresh staging directory')
    checksums = {}
    for folder, files in PARTS.items():
        for name in files:
            rel = str(Path(ROOT) / folder / name)
            data = subprocess.check_output(['git', '-C', str(REPO), 'show', REVISION + ':' + rel])
            target = dest / rel
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(data)
            checksums[rel] = hashlib.sha256(data).hexdigest()
    (dest/'sources.json').write_text(json.dumps({'revision': REVISION, 'sha256': checksums}, ensure_ascii=False, indent=2))
    print(REVISION, len(checksums), 'verified upstream files')


if __name__ == '__main__':
    prepare(Path(sys.argv[1]))
