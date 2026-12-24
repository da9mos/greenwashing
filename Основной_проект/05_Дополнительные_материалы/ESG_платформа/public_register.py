"""Export only the public fields of the verified annual register. Pass the demo directory."""
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

project = Path(__file__).resolve().parents[2]
demo = Path(sys.argv[1])
sys.path.insert(0, str(project/'04_Итоги_проверки'))
from verify_register import verify

corpus = project / '04_Итоги_проверки/Реестры'
benchmark_dir = project / '06_Прогон_корпуса/Итерация_3/Оценка_эталона_150'
library = json.loads((demo / 'catalogue/library.json').read_text())
companies = {item['code']: item['name'] for item in json.loads((demo / 'catalogue/companies.json').read_text())}
suffixes = {'ОУР': 'our', 'ИО': 'io', 'ЭО': 'eo', 'ГО': 'go'}
summary = json.loads((corpus / 'Сводка.json').read_text())
verify(corpus)


def pdf_link(report, page):
    kind = report.rsplit('-', 1)[-1]
    stem = report.removesuffix(kind) + suffixes[kind]
    assert stem in library, report
    if page and 0 < page <= library[stem]['pages']:
        return f'./#pdf/{stem}/{page}'
    return ''


if summary['books'] != summary['companies'] or summary['companies'] != len(companies):
    raise ValueError('Неполный комплект годовых книг')

claims = []
for item in json.loads((corpus/'Реестр.json').read_text()):
    report, page = item['source'].split(', с. ')
    url = urlsplit(item['external'])
    if item['external'] and (url.scheme != 'https' or not url.hostname or url.username or url.password):
        raise ValueError(item['id'])
    if item['company'] != companies[item['code']]:
        raise ValueError(item['id'])
    link = pdf_link(report, int(page))
    if not link or not item['pdf'].endswith(link.split('/')[2]+'.pdf#page='+page):
        raise ValueError(item['id'])
    row = {key: item[key] for key in ('id','company','year','kind','theme','status','source','external','origin')}
    row.update(quote=re.sub(r'[\uf06e\uf0b7\uf0a7]', '•', item['quote']), pdf=link,
               reason=(item.get('scope', '') + ' ' + item['reason']).strip() if item.get('scope') else item['reason'],
               citation=item['citation'].rstrip('.') + '. ' + item['cross'] + '.')
    if re.findall(r'\d+', row['quote']) != re.findall(r'\d+', item['quote']):
        raise ValueError(f"Изменились числа в записи {item['id']}")
    row.update(code=item['code'],review=item['source_review'],research=item['research_status'])
    claims.append(row)

with (benchmark_dir / 'gold_150_v2.csv').open(encoding='utf-8-sig', newline='') as source:
    benchmark = [
        dict(id=row['claim_id'], company=row['компания'], year=int(row['год']), quote=row['текст заявления'],
             a=row['класс_A_round2'], b=row['класс_B_round2'], status=row['gold_label'],
             reason=row['gold_reason'], source=f"{row['отчёт']}, с. {row['страница отчёта']}",
             pdf=pdf_link(row['отчёт'], int(row['страница отчёта']) if row['страница отчёта'].isdecimal() else None))
        for row in csv.DictReader(source, delimiter=';')
    ]

# The historical benchmark uses printed page numbers for three Mosvodokanal rows.
# Their exact quotes occur only on the physical pages already verified for the register.
physical_pages = {'MVDK-2023-010': 91, 'MVDK-2025-003': 73, 'MVDK-2025-007': 142}
for row in benchmark:
    if row['id'] in physical_pages:
        reference = next(c for c in claims if c['id'] == row['id'])
        assert reference['pdf'].endswith('/' + str(physical_pages[row['id']]))
        assert re.sub(r'\W', '', reference['quote']).lower() == re.sub(r'\W', '', row['quote']).lower()
        row.update(source=reference['source'], pdf=reference['pdf'])

assert len({r['id'] for r in claims}) == len(claims) == summary['claims']
assert len({r['id'] for r in benchmark}) == len(benchmark) == summary['benchmark_rows']
assert {r['id'] for r in benchmark} <= {r['id'] for r in claims}
assert all(r['a'] and r['b'] for r in benchmark)
agreed = sum(r['a'] == r['b'] for r in benchmark)
assert agreed == summary['benchmark_metrics']['matches_before_adjudication']
counts = Counter(r['status'] for r in claims)
assert all(summary['claim_statuses'][key] == value for key, value in counts.items())
groups = [counts['Недостаточно данных'], counts['Внешняя проверка частичная'], counts['Общая декларация']]
groups.append(len(claims) - sum(groups))
overview = dict(claims=len(claims), reports=summary['reports'], companies=len(companies), groups=groups,
                tested=len(benchmark), agreed=agreed, kappa=summary['benchmark_metrics']['kappa_archive'],
                complete=summary['research'].get('complete',0), packets=summary['linked_live_packets'], comparisons=summary['interyear_comparisons'],
                goals=sum(summary['goals'].values()), events=summary['event_candidates'])
journals={}
for code in companies:
    detail=json.loads((corpus/'Журналы'/(code+'.json')).read_text())
    claims_for_code={r['id']:r for r in claims if r['code']==code}
    assert set(detail['claims'])==set(claims_for_code)
    searches={}
    passages={}
    for cid,result in detail['claims'].items():
        assert result['status']==claims_for_code[cid]['research']
        order=result['searches']
        passages[cid]=[order,result['related'],result['checked_at'][:10]]
        for key in order:
            q=detail['searches'][key]
            links=q.get('opened',[])
            assert all(urlsplit(url).scheme=='https' for url in [q['tool_ref'],*links])
            searches[key]=[q['tool'],q['query'],q['status'],q['tool_ref'],links,q['outcome_note'],q['searched_at']]
    journals[code]=dict(queries=searches,claims=passages)
print(json.dumps(dict(overview=overview, claims=claims, benchmark=benchmark,journals=journals),ensure_ascii=False,separators=(',',':')))
