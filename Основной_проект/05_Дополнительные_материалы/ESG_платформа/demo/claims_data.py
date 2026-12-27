"""Read the verified annual register and the observed-headcount Variant E summary."""
import csv
import json
from pathlib import Path
import subprocess
import sys

demo = Path(__file__).resolve().parent
if sys.argv[1:] == ['--scores']:
    runner = demo.parents[2]/'06_Прогон_корпуса'
    sys.path.insert(0, str(runner))
    from iteration3_scorecard import APPROVED_INDEX_CONFIG
    sheet = runner/'Итерация_3/Полный_прогон_30_компаний/Сводка_30_компаний.csv'
    # Use one snapshot for both the public download and the chart data.
    source = sheet.read_text(encoding='utf-8-sig')
    rows = list(csv.DictReader(source.splitlines(), delimiter=';'))
    metrics = sheet.with_name('Метрики_качества_и_статистика_30_компаний.csv')
    with metrics.open(encoding='utf-8-sig',newline='') as f:
        quality = {r['срез'].split()[-1]:float(r['значение']) for r in csv.DictReader(f, delimiter=';')
                   if r['раздел']=='Текущая' and r['показатель']=='Macro-F1'}
    if set(quality) != {'150','80','30'}:
        raise ValueError('Не удалось проверить срезы качества')
    decisions={}
    with sheet.with_name('Карта_решений.csv').open(encoding='utf-8-sig',newline='') as f:
        for r in csv.DictReader(f,delimiter=';'):
            cid=r['claim_id']
            if cid in decisions:
                raise ValueError('Повтор ID '+cid)
            decisions[cid] = ('excluded' if r['included']=='0' else
                              'missed' if r['basis']=='missed_goal' else r['tz_class'])
    print(json.dumps(dict(config=APPROVED_INDEX_CONFIG,source=source,rows=rows,quality=quality,decisions=decisions),ensure_ascii=False))
else:
    subprocess.run([sys.executable, str(demo.parent/'public_register.py'), str(demo)], check=True)
