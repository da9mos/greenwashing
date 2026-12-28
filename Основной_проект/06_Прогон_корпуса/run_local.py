"""Offline batch. No model invocation, upload, external lookup or automatic publication."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from functools import lru_cache
import json
from pathlib import Path
import random
import re
import sys
import tempfile
import time
from urllib.parse import urlsplit

import run_company as company
import run_longitudinal as checks
import pdf_index
import local_selection

ROOT = checks.PROJECT
MASTER = checks.HERE / 'Мастер_промпт.md'
sys.path.insert(0, str(ROOT / '04_Итоги_проверки'))
from verify_register import verify

SUFFIXES = {'ОУР':'our', 'ИО':'io', 'ЭО':'eo', 'ГО':'go'}


def display_text(text):
    text = re.sub(r'[ \t]+(?=\r?\n)', '', text)
    return re.sub(r'[\uf06e\uf0b7\uf0a7]', '•', text)


def needs_review(citation):
    return citation == 'Сверить цитату в PDF' or citation.startswith('Цитата обрывается')


def config():
    prompt = MASTER.read_text()
    policy = json.loads(prompt.split('~~~json\n')[1].split('~~~')[0])
    if not all(type(v) is int and v > 0 for v in policy.values()) or not (
            policy['jobs'] <= 8 and policy['excel_jobs'] <= 4 and
            policy['sentence_min'] < policy['sentence_max'] <= 600):
        raise ValueError('Некорректные параметры мастер-промпта')
    return policy, company.digest(prompt)


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n')


def stem(rid):
    code, year, kind = rid.rsplit('-', 2)
    return f'{code}-{year}-{SUFFIXES[kind]}'


def report_link(report, page, library):
    if not 1 <= page <= report['physical_pages']:
        raise ValueError(f'Некорректная страница {page}')
    rid = report['report_id']
    if library:
        return f'https://synapt.tech/esg/reports/{stem(rid)}.pdf#page={page}'
    return checks.pdf_link(report['pdf_source_url'], page)


def safe_source(url):
    u = urlsplit(url)
    return bool(u.scheme == 'https' and u.hostname and not u.username and not u.password
                and u.hostname != 'vertexaisearch.cloud.google.com')


def comparison(claim, other_years):
    if not other_years:
        return 'Нет других лет'
    needle = ' ' + checks.normalized(claim) + ' '
    years = [y for y, body in sorted(other_years.items()) if needle in body]
    return 'Точный повтор в ' + ', '.join(years) if years else 'Точного повтора нет'


def citation_in_pdf(quote, variants, page, *, continued=False):
    """Check a reviewed quotation against the physical page or an explicit page break."""
    def compact(text):
        return re.sub(r'[\s\uffff]', '', checks.normalized(text))
    text = compact(quote)
    first = [compact(t) for t in variants.get(page, ())]
    if not text:
        return False
    if not continued:
        return any(text in t for t in first)
    second = [compact(t) for t in variants.get(page + 1, ())]
    return any(any(text[:i] in t for t in first) and any(text[i:] in t for t in second)
               for i in range(20, len(text) - 19))


def restore_reviewed_quotes(rows, reports, indexed):
    """Reapply journalled text repairs only, without copying historical verdicts."""
    root = ROOT / '04_Итоги_проверки' / 'Реестры'
    if not (root/'Реестр.json').is_file():
        return
    reviewed = {r['id']:r for r in checks.read_json(root/'Реестр.json')
                if r.get('origin') == 'archive' and r.get('source_review') == 'verified'}
    journals = {}
    for (code, _), group in rows.items():
        for n, entry in enumerate(group):
            quote, kind, block, status, reason, citation, source, proof, cid = entry
            if not needs_review(citation) or cid not in reviewed:
                continue
            if code not in journals:
                journals[code] = checks.read_json(root/'Журналы'/f'{code}.json')['claims']
            log = journals[code].get(cid, {})
            before = log.get('original', {})
            fixed = reviewed[cid]
            if (before.get('quote') != quote or before.get('source') != source[0]
                    or log.get('verified') != 'verified' or fixed['code'] != code
                    or company.digest(fixed['quote']) != log.get('statement_sha256')):
                continue
            rid, number = fixed['source'].rsplit(', с. ', 1)
            page = int(number)
            if rid not in reports or not source[0].startswith(rid + ', с. '):
                continue
            continued = f'с. {page}–{page+1}' in fixed['citation']
            if not citation_in_pdf(fixed['quote'], indexed(rid), page, continued=continued):
                continue
            link = checks.pdf_link(reports[rid]['pdf_source_url'], page)
            group[n] = (fixed['quote'], kind, block, status, reason, fixed['citation'],
                        (fixed['source'], link), proof, cid)


def prior_rows(reports, pages, indexed, pdf_dir, research, out, full):
    source = next(ROOT.glob('05_Дополнительные_материалы/Работы_Никиты_2026-11-15/03_*/outputs/review_v3/workbook_input.json'), None)
    if not source and not full:
        return {}, dict(research={}, linked_live_packets=0)
    if not source:
        raise FileNotFoundError('Для сверки всего корпуса нужна исходная выборка review_v3')
    data = checks.sheets(source)
    raw = [a for a in data['Заявления'] if a['Отчёт'] in reports]
    if not full and not raw:
        return {}, dict(research={}, linked_live_packets=0)
    pdfs = {rid: {n: v[1] for n, v in indexed(rid).items()} for rid in reports}
    matches = checks.scan_unmatched_pdf_quotes(raw, pages, pdfs, pdf_dir, indexed=indexed)
    pilot, _ = checks.pilot_predictions()
    live = checks.live_results(research)
    rows, _ = checks.claim_rows(raw, reports, pages, pilot, pdfs, live, matches)
    restore_reviewed_quotes(rows, reports, indexed)
    keys = {(a['Заявление ID'], a['Отчёт'], a['Точная цитата'], reports[a['Отчёт']]['packaged_md_sha256']) for a in raw}
    packets = Counter(live[k][0] for k in keys & live.keys())
    info = dict(research=dict(sorted(packets.items())), linked_live_packets=sum(packets.values()))
    if full:
        gold = checks.csv_rows(checks.GOLD)
        _, metrics = checks.benchmark(gold)
        if not {g['claim_id'] for g in gold} <= {k[0] for k in keys}:
            raise ValueError('Утрачена связь с эталоном')
        goals, differences, stats = checks.goal_rows(data, reports, pages, pdfs)
        events = checks.event_rows(checks.read_json(checks.HERE/'Итерация_3/Первичные_события.json'),
                                   data, reports, pages, pdf_dir, indexed=indexed)
        info.update(goals=dict(stats), interyear_comparisons=sum(map(len,differences.values())),
                    event_candidates=sum(map(len,events.values())), benchmark_rows=len(gold), benchmark_metrics=metrics)
        write_json(out/'Сопоставления.json', dict(goals=goals, differences=differences, events=events))
    return rows, info


def records_for(reports, pages, indexed, earlier, policy, library):
    name = reports[0]['company']
    code = reports[0]['company_id']
    index = {r['report_id']: r for r in reports}
    texts = defaultdict(list)
    for rid, report in index.items():
        texts[report['year']].extend(pages[rid].values())
    by_year = {y:' ' + '\n'.join(parts) + ' ' for y, parts in texts.items()}
    existing = [r for r in reports if (company.RESULTS/name/'Данные'/(r['report_id']+'.json')).is_file()]
    saved = company.load_results(existing, company.RESULTS) if existing else {}
    if saved:
        company.workbook_input(existing, saved)
    records = []
    for year in sorted(by_year):
        others = {y:t for y,t in by_year.items() if y != year}
        sources = defaultdict(list)

        def append(rid,page,cid,text,kind,block,status,reason,citation,url,origin):
            report = index[rid]
            if year != report['year'] or report['company_id'] != code:
                raise ValueError(cid)
            if origin != 'archive' and any(duplicate(text, old) for old in sources[rid,page]):
                return
            sources[rid,page].append(text)
            pdf = report_link(report, page, library)
            records.append(dict(id=cid, company=name, code=code, year=int(year), quote=text, kind=kind,
                                theme=block, status=status, reason=reason, citation=citation,
                                source=f'{rid}, с. {page}', pdf=pdf, external=url if safe_source(url) else '',
                                cross=comparison(text, others), origin=origin))

        for q,k,b,s,reason,citation,source,proof,cid in earlier.get((code,year), []):
            rid, number = source[0].split(', с. ')
            append(rid,int(number),cid,q,k,b,s,reason,citation,proof[1],'archive')
        for rid, report in index.items():
            if report['year'] != year:
                continue
            if rid in saved:
                items = [c for c in saved[rid]['claims'] if c['decision']['action']=='review']
                origin, note = 'register', 'Изложение по фрагментам отчёта. Формулировку нужно сверить с оригиналом.'
            else:
                items = local_selection.supplement(report, indexed(rid), policy)
                origin, note = 'local', 'Текст найден на одной странице Markdown и PDF.'
            for c in items:
                append(rid,c['page'],c['id'],c['statement'],c['type'],c['block'],
                       checks.STATUSES['not_researched'], 'Нужны независимые источники.', note, '', origin)
    return records


def duplicate(text, old):
    a,b = (checks.normalized(s).strip(' .') for s in (text,old))
    return a == b or (min(len(a),len(b)) >= 40 and (a in b or b in a)
                      and re.findall(r'\d+',a) == re.findall(r'\d+',b))



def explain_shared_quotes(records, gold):
    """Two separate targets can have the same source paragraph and page."""
    counts = Counter((c['source'], c['quote']) for c in records)
    for c in records:
        if counts[c['source'], c['quote']] < 2:
            continue
        row = gold.get(c['id'])
        if (row and row['текст заявления'] == c['quote']
                and row['отчёт'] + ', с. ' + row['страница отчёта'] == c['source']):
            c['scope'] = re.sub(r'^\[[^]]+\]\s*', '', row['gold_reason'])
        else:
            c['scope'] = 'Совпадают текст и страница. Уточнить границы заявления.'


def workbook(reports, records):
    data = company.workbook_input(reports, {r['report_id']:{'claims':[]} for r in reports})
    for sheet in data['sheets']:
        sheet['evidenceLinks'] = []
        for c in records:
            if str(c['year']) != sheet['id']:
                continue
            source = c['source'].split(', с. ')
            label = f"{source[0].split('-')[-1]} {sheet['id']}, с. {source[1]}"
            comment = c['reason']
            if needs_review(c['citation']):
                comment = c['citation'].rstrip('.') + '. ' + comment
            if c.get('scope'):
                comment = c['scope'] + ' ' + comment
            if c['origin'] == 'register':
                comment = 'Изложение по отчёту. ' + comment
            url = c['external']
            sheet['rows'].append([len(sheet['rows'])+1, display_text(c['quote']), label, c['kind'].capitalize(), c['theme'],
                                  c['cross'], c['status'], comment, 'Источник' if url else '—'])
            sheet['links'].append(c['pdf'])
            sheet['evidenceLinks'].append(url)
    return data


def export(pair):
    data, folder = pair
    with tempfile.TemporaryDirectory() as tmp:
        company.write_book(data, folder, Path(tmp))
        # The Excel exporter creates a diagnostic file beside the workbook.
        (folder/f"{data['company']}.xlsx.inspect.ndjson").unlink(missing_ok=True)
        for sheet in data['sheets']:
            path = folder / 'CSV' / f"{sheet['id']}.csv"
            rows = []
            for n, row in enumerate(sheet['rows']):
                values = list(map(str, row))
                values[2] = sheet['links'][n]
                values[8] = sheet['evidenceLinks'][n] or '—'
                rows.append(values)
            with path.open('w', encoding='utf-8-sig', newline='') as f:
                csv.writer(f, quoting=csv.QUOTE_ALL, lineterminator='\n').writerows([data['headers'], *rows])
            with path.open(encoding='utf-8-sig', newline='') as f:
                if list(csv.reader(f)) != [data['headers'], *rows]:
                    raise ValueError(f'Ошибка записи {path}')


def run(args):
    started = time.monotonic()
    policy, prompt_sha = config()
    registry = checks.read_json(company.REGISTRY)
    selected = [r for r in registry if not args.company or r['company_id'] in args.company]
    codes = sorted({r['company_id'] for r in selected})
    if args.company and set(args.company) != set(codes):
        raise ValueError('Код компании отсутствует в реестре')
    for directory in args.research:
        if not directory.is_dir():
            raise FileNotFoundError(directory)
    if not args.company and len(codes) < policy['min_companies']:
        raise ValueError('Слишком мало компаний для выпуска')
    if args.output.exists() and any(args.output.iterdir()):
        raise FileExistsError('Для сборки нужен новый каталог')
    args.output.mkdir(parents=True, exist_ok=True)
    reports, pages, diag = checks.audit_reports(selected, args.output, args.pdf_dir)
    paths = pdf_index.build(selected, args.pdf_dir, args.cache, policy['jobs'])
    if args.library:
        sums = {line.split()[1]:line.split()[0] for line in args.library.read_text().splitlines()}
        for rid,path in paths.items():
            if sums.get(stem(rid)+'.pdf') != path.name.split('-')[0]:
                raise ValueError(f'{rid}: файл на сайте отличается')
    @lru_cache(maxsize=6)
    def indexed(rid):
        return pdf_index.read(paths[rid])
    earlier, info = prior_rows(reports,pages,indexed,args.pdf_dir,args.research,args.output,not args.company)
    print(f'Архив и сопоставления: {time.monotonic()-started:.2f} с',flush=True)
    gold = {g['claim_id']: g for g in checks.csv_rows(checks.GOLD)}
    records, tasks = [], []
    for code in codes:
        group = [r for r in selected if r['company_id']==code]
        rows = records_for(group,pages,indexed,earlier,policy,args.library)
        explain_shared_quotes(rows, gold)
        records.extend(rows)
        data = workbook(group,rows)
        tasks.append((data,args.output/data['company']))
    if len({c['id'] for c in records}) != len(records):
        raise ValueError('Повтор идентификатора')
    if not args.company:
        sample = random.Random(policy['sample_seed']).choice([c for c in codes if not (company.RESULTS /
                   next(r['company'] for r in selected if r['company_id']==c) / 'Данные').is_dir()] or codes)
        info['sample'] = sample
    info.update(companies=len(codes), reports=len(selected), pages=sum(d['pages'] for d in diag),
                claims=len(records), origins=dict(Counter(c['origin'] for c in records)),
                claim_statuses=dict(Counter(c['status'] for c in records)), master_sha256=prompt_sha,
                unresolved_quotes=sum(needs_review(c['citation']) for c in records),
                exact_repeats=sum(c['cross'].startswith('Точный повтор') for c in records))
    print(info,flush=True)
    write_json(args.output/'Реестр.json', records)
    if not args.data_only:
        with ThreadPoolExecutor(max_workers=policy['excel_jobs']) as pool:
            list(pool.map(export,tasks))
    with (args.output/'Сводка.csv').open('w', encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f,lineterminator='\n')
        writer.writerow(['Код','Компания','Год','Отчётов','Страниц','Заявлений','E','S','G','Открыта внешняя проверка'])
        for code in codes:
            for year in sorted({r['year'] for r in selected if r['company_id']==code}):
                rr=[r for r in selected if r['company_id']==code and r['year']==year]
                rows=[c for c in records if c['code']==code and str(c['year'])==year]
                writer.writerow([code,rr[0]['company'],year,len(rr),sum(r['physical_pages'] for r in rr),len(rows),
                                 *(sum(c['theme']==b for c in rows) for b in 'ESG'),
                                 sum(c['status']==checks.STATUSES['not_researched'] for c in rows)])
    info['books'] = len(tasks) if not args.data_only else 0
    write_json(args.output/'Сводка.json',info)
    if not args.data_only:
        print(verify(args.output))
    print(f'Готово за {time.monotonic()-started:.2f} с',flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pdf-dir', required=True,type=Path)
    parser.add_argument('--cache', required=True,type=Path)
    parser.add_argument('--library', type=Path, help='sha256sum публичных PDF')
    parser.add_argument('--research', type=Path, action='append',default=[])
    parser.add_argument('--company', action='append',default=[])
    parser.add_argument('--output', type=Path,required=True)
    parser.add_argument('--data-only',action='store_true')
    run(parser.parse_args())
