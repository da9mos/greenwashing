"""Verify the registered corpus and build company books from recorded evidence."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from math import isclose
from pathlib import Path
import re
import sys
from urllib.parse import urldefrag, urlsplit

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

PROJECT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
PILOT = HERE / 'Итерация_3/Пилот_9_компаний'
GOLD = HERE / 'Итерация_3/Оценка_эталона_150/gold_150_v2.csv'
sys.path.insert(0, str(PROJECT / '03_Фактчекинг/Агент'))
import factcheck
from longitudinal import (amount, attainment, compare_disclosures, goal_operator, locate_pdf_quote, locate_unique_page, normalized, page_numbers, page_match,
                          report_structure, restatement_candidates, screen_event, truncated_pdf_quote,
                          truncated_word_suggestion)

STATUSES = {
    'supported': 'Подтверждено в архиве',
    'contradicted': 'Расхождение в архиве — к ручной сверке',
    'partial': 'Частичное соответствие — к сверке',
    'insufficient_evidence': 'Недостаточно данных',
    'not_due': 'Срок впереди',
    'not_researched': 'Внешняя проверка открыта',
    'declarative': 'Общая декларация',
}

SEARCH_REFERENCE = r'turn\d+(?:view|search|news|calculator|image|click)\d+'
SEARCH_REFERENCE_LIST = re.compile(rf'\s*\({SEARCH_REFERENCE}(?:[\s,;и]+{SEARCH_REFERENCE})*\)')


def evidence_description(text):
    """Keep references to source documents and omit links to the local search transcript."""
    return SEARCH_REFERENCE_LIST.sub('', text)


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def csv_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as file:
        return list(csv.DictReader(file, delimiter=';'))


def sheets(workbook):
    return {sheet['name']: [dict(zip(sheet['headers'], row)) for row in sheet['rows']]
            for sheet in read_json(workbook)['sheets']}


def pdf_link(url, page):
    return f'{urldefrag(url).url}#page={page}' if page else url


def substantial_url(value):
    scheme = urlsplit(value)
    return scheme.scheme in ('https', 'http') and bool(scheme.netloc)


class ReportBook:
    def __init__(self):
        self.book = Workbook()
        self.book.remove(self.book.active)

    def table(self, title, columns, widths, rows):
        sheet = self.book.create_sheet(title)
        sheet.append(columns)
        for cell in sheet[1]:
            cell.fill = PatternFill('solid', fgColor='244466')
            cell.font = Font(name='Arial', bold=True, color='FFFFFF')
            cell.alignment = Alignment(wrap_text=True, vertical='center')
        for index, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(index)].width = width
        sheet.row_dimensions[1].height = 32
        for row in rows:
            sheet.append([value[0] if isinstance(value, tuple) else value for value in row])
            cells = sheet[sheet.max_row]
            lines = 1
            for index, (cell, value) in enumerate(zip(cells, row)):
                if isinstance(cell.value, str):
                    cell.data_type = 's'
                cell.font = Font(name='Arial', size=10, color='17283A')
                cell.alignment = Alignment(vertical='top', wrap_text=True)
                if sheet.max_row % 2 == 0:
                    cell.fill = PatternFill('solid', fgColor='F0F5FA')
                if isinstance(value, tuple) and substantial_url(value[1]):
                    cell.hyperlink = value[1]
                    cell.font = Font(name='Arial', size=10, color='0563C1', underline='single')
                if cell.value is not None:
                    lines = max(lines, sum(1 + len(line) // max(6, int(widths[index] * 0.87))
                                           for line in str(cell.value).splitlines()))
            sheet.row_dimensions[sheet.max_row].height = min(400, max(22, lines * 15 + 6))
        sheet.freeze_panes = 'A2'
        sheet.auto_filter.ref = sheet.dimensions
        sheet.sheet_view.showGridLines = False
        return sheet

    def save(self, path):
        self.book.save(path)


def audit_reports(reports, out, pdf_dir):
    by_id, pages_by_id, diagnostics = {}, {}, []
    for report in reports:
        rid = report['report_id']
        if rid in by_id:
            raise ValueError(f'Duplicate report {rid}')
        diag, pages = report_structure(report, PROJECT / report['repository_path'],
                                       pdf_dir / f'{rid}.pdf' if pdf_dir else None)
        by_id[rid], pages_by_id[rid] = report, pages
        diagnostics.append(diag)
    with (out / 'Структура_отчётов.csv').open('w', encoding='utf-8-sig', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=diagnostics[0], delimiter=';', lineterminator='\n')
        writer.writeheader()
        writer.writerows(diagnostics)
    failed = [r['report_id'] for r in diagnostics if any(value is False for value in r.values())]
    if failed:
        raise ValueError(f'Failed report structure check: {failed}')
    return by_id, pages_by_id, diagnostics


def pilot_predictions():
    from iteration3_bridge import (evaluate_claims_batch, load_claim_fact_links,
                                   load_dynamics_verdicts, load_external_facts)
    sys.path.insert(0, str(PILOT))
    import build_scorecards as pilot
    rows = pilot.load_claims()
    verdicts, stats = evaluate_claims_batch(
        rows, external_facts=load_external_facts(PILOT / 'external_facts.csv'),
        claim_links=load_claim_fact_links(PILOT / 'claim_fact_links.csv'),
        dynamics=load_dynamics_verdicts(PILOT / 'dynamics.csv'), web_factchecks=pilot.load_web_factchecks())
    return {row['id']: (row, verdict) for row, verdict in zip(rows, verdicts)}, stats


def live_results(directories):
    recorded = {}
    for directory in directories:
        for path in sorted(directory.glob('*.json')):
            result = read_json(path)
            run_path = result.get('research_run')
            if not run_path or result.get('status') == 'failed':
                continue
            run = Path(run_path)
            plan = factcheck.load(run)
            if 'required_search_stages' not in plan or len(plan['claims']) != 1:
                raise ValueError(f'Expected a current research run for {path.name}')
            item = plan['claims'][0]
            packet = factcheck.results(run, plan).get(item['id'])
            if not packet:
                continue
            status, _ = factcheck.disposition(run, plan, packet)
            key = item['source_id'], plan['report_id'], item['quote'], plan['md_sha256']
            recorded[key] = status, packet
    return recorded


def claim_rows(claims, reports, pages, pilot, pdf_pages, live, pdf_matches=None):
    pdf_matches = pdf_matches or {}
    output = defaultdict(list)
    counts = Counter()
    seen = set()
    for claim in claims:
        cid = claim['Заявление ID']
        if cid in seen:
            raise ValueError(f'Duplicate claim {cid}')
        seen.add(cid)
        rid = claim['Отчёт']
        report = reports[rid]
        company, year = claim['Компания'], str(claim['Год'])
        if company != report['company_id'] or year != report['year']:
            raise ValueError(f'Report mismatch for {cid}')
        quote = claim['Точная цитата']
        page = page_match(pages[rid], claim['Страница'], quote)
        source = 'Markdown'
        if page is None:
            page = page_match(pdf_pages.get(rid, {}), claim['Страница'], quote)
            source = 'текстовом слое PDF'
        cited_page_confirmed = bool(page)
        quote_status = f'Найдена в {source} на указанной странице' if page else 'Сверить цитату в PDF'
        if page is None:
            page = locate_unique_page(pages[rid], quote)
            if page:
                quote_status = f'В Markdown найдена на другой странице. В выборке указана с. {claim["Страница"]}'
        location_label = 'Найдена на другой странице Markdown' if page and not cited_page_confirmed else quote_status
        if page is None and cid in pdf_matches:
            page, kind = pdf_matches[cid]
            if kind == 'cited':
                cited_page_confirmed = True
                quote_status = location_label = 'Найдена в текстовом слое PDF на указанной странице'
            elif kind == 'other':
                quote_status = f'В текстовом слое PDF найдена на другой странице. В выборке указана с. {claim["Страница"]}'
                location_label = 'Найдена на другой странице PDF'
            elif kind == 'formatting':
                quote_status = location_label = 'Найдена в PDF после сверки переносов и пробелов'
            elif kind == 'formatting_other':
                quote_status = f'В текстовом слое PDF найдена на другой странице после сверки форматирования. В выборке указана с. {claim["Страница"]}'
                location_label = 'Найдена на другой странице PDF после сверки форматирования'
            elif kind == 'ambiguous':
                quote_status = 'Несколько совпадений в PDF. Уточнить физическую страницу'
            elif kind == 'truncated':
                quote_status = 'Цитата обрывается внутри слова на указанной странице PDF'
        counts[location_label] += 1
        status = 'Общая декларация' if claim['Проверка утверждения'] == 'нет операционального критерия' else STATUSES['not_researched']
        reason, proof_link = 'Требуется проверка первичных сведений.', ('', '')
        if status == 'Общая декларация':
            reason = 'Исходный отбор не выделил измеримый критерий.'
        if cid in pilot:
            old, result = pilot[cid]
            if cited_page_confirmed and old['report_id'] == rid and old['statement'].strip() == quote.strip():
                status = STATUSES[result['label']]
                if result['label'] != 'not_researched':
                    reason = result['reason']
                    source = next(iter(result.get('evidence', [])), {})
                    proof_link = ('Открыть свидетельство', source['source']) if substantial_url(source.get('source', '')) else ('', '')
        live_result = live.get((cid, rid, quote, report['packaged_md_sha256']))
        if page and live_result:
            state, packet = live_result
            if state == 'complete':
                verdict = factcheck.canonical_response(packet)['verdict']
                status = {'true': 'Правда', 'false': 'Неправда', 'partial': 'Частично правда'}.get(
                    verdict, STATUSES.get(verdict, 'Проверка открыта'))
                reason = evidence_description(packet['reason'])
            elif state in {'pending_review', 'returned'}:
                status = 'Требуется ручная сверка'
                reason = 'В исследовании есть противоречие. Итог зависит от сверки первичных документов.'
            else:
                status = 'Внешняя проверка частичная'
                reason = evidence_description(packet['reason'])
            sources = {src['id']: src['url'] for src in packet['sources']}
            primary = next((e['source_id'] for e in packet['evidence'] if 'evidence_basis' in e), None)
            fallback = next((e['source_id'] for e in packet['evidence']), None)
            url = sources.get(primary or fallback)
            if url:
                proof_link = ('Открыть документ' if primary else 'Источник из журнала', url)
        counts[status] += 1
        output[company, year].append((quote, claim['Тип'], claim['Блок'], status, reason, quote_status,
                                      (f"{rid}, с. {page or claim['Страница']}", pdf_link(report['pdf_source_url'], page)),
                                      proof_link, cid))
    return output, counts


def observations(data, reports, pages, pdf_pages):
    observed = defaultdict(list)
    for item in data['Новые доказательства']:
        if item['Заменено проверкой'] or item['Сопоставимо'] != 'Да' or not item['Год']:
            continue
        rid = item['Отчёт']
        if rid not in reports or item['Компания'] != reports[rid]['company_id']:
            continue
        page = page_match(pages[rid], item['Страница'], item['Точная цитата'])
        if page is None:
            page = page_match(pdf_pages.get(rid, {}), item['Страница'], item['Точная цитата'])
        observed[item['Цель ID']].append({
            'period': int(item['Год']), 'report_year': int(reports[rid]['year']),
            'value': item['Найденное значение'], 'page': page, 'comparable': True,
            'link': pdf_link(reports[rid]['pdf_source_url'], page), 'report': rid})
    return observed


def goal_rows(data, reports, pages, pdf_pages):
    observed = observations(data, reports, pages, pdf_pages)
    targets = list(data['Динамика'])
    revisions = {row['Цель ID']: row for row in data['Сопоставления']}
    supplements = read_json(HERE / 'Итерация_3/Дополнительные_источники.json')
    additional_reports = supplements['reports']
    if reports.keys() & additional_reports.keys():
        raise ValueError('Supplemental sources must have distinct report IDs')
    comparison_reports = reports | additional_reports
    comparison_pages = pages | {
        rid: {int(page): normalized(excerpt) for page, excerpt in report['pages'].items()}
        for rid, report in additional_reports.items()
    }
    checked_rules = {}
    checked_origins = {}
    for sample in read_json(HERE / 'Итерация_3/Контроль_целей.json'):
        rid, page = sample['report'], sample['page']
        orig, original_page = sample['original_report'], sample['original_page']
        gid = sample['goal_id']
        if not (page_match(pages[rid], page, sample['excerpt'])
                and page_match(pages[orig], original_page, sample['original_excerpt'])):
            raise ValueError(f'Cannot locate goal and result for {sample["goal_id"]}')
        if sample.get('original_anchor') and not page_match(pages[orig], original_page, sample['original_anchor']):
            raise ValueError(f'Cannot locate baseline for {sample["goal_id"]}')
        checked_origins[gid] = (f'{orig}, с. {original_page}', pdf_link(reports[orig]['pdf_source_url'], original_page))
        if 'operator' in sample:
            checked_rules[gid] = (sample['operator'], amount(sample['target']))
        definition = sample.get('new_goal')
        if definition:
            company = reports[rid]['company_id']
            if gid in revisions or reports[orig]['company_id'] != company:
                raise ValueError(f'Invalid newly verified goal: {gid}')
            targets.append({
                'Цель ID': gid, 'Компания': company, 'Показатель': definition['metric'],
                'Единица': definition['unit'], 'Срок': definition['deadline'], 'Цель': sample['target'],
                'Правило сравнения': sample['operator'], 'Отчёт цели': checked_origins[gid][1],
            })
            revisions[gid] = {'Периметр': definition['boundary'], 'Правило': sample['operator'], 'База': None,
                              'После проверки v3': None, 'Вывод и исправления': definition['note']}
        evidence = {
            'period': sample['period'], 'report_year': int(reports[rid]['year']), 'value': sample['value'],
            'page': page, 'comparable': True, 'link': pdf_link(reports[rid]['pdf_source_url'], page),
            'report': rid}
        if 'assessment_period' in sample:
            period = sample['assessment_period']
            if (not sample.get('assessment_basis') or not sample['period'] < period <= evidence['report_year']
                    or not page_match(pages[rid], page, sample['assessment_anchor'])):
                raise ValueError(f'Cannot verify carried-forward measurement for {sample["goal_id"]}')
            evidence.update(assessment_period=period, assessment_basis=sample['assessment_basis'])
        observed[gid].append(evidence)

    goals, differences = defaultdict(list), defaultdict(list)
    counts = Counter()
    for item in targets:
        gid, company = item['Цель ID'], item['Компания']
        historical = revisions[gid]
        scope, metric = historical['Периметр'], item['Показатель']
        deadline = int(item['Срок'])
        entries = observed[gid]
        matches = [{**r, 'entity': company, 'metric': metric, 'unit': item['Единица'],
                    'boundary': scope, 'method': historical['Правило'], 'baseline': historical['База']}
                   for r in entries]
        for first, second, status in compare_disclosures(matches):
            differences[company].append((metric, str(first['period']), scope, first['value'], second['value'],
                                         status, (first['report'], first['link']), (second['report'], second['link'])))
        revised = historical['После проверки v3'] in {'изменена', 'несопоставимая база'}
        rule = item['Правило сравнения']
        if gid in checked_rules:
            rule, target = checked_rules[gid]
            if target is None or target != amount(item['Цель']):
                raise ValueError(f'Checked threshold does not match {gid}')
        goal = dict(deadline=deadline, revised=revised, unit=item['Единица'], target=item['Цель'], operator=rule)
        status, hit, reason = attainment(goal, entries, 2025)
        counts[status] += 1
        op = goal_operator(goal['operator'], goal['target'])
        criterion = f"{op} {goal['target']} {goal['unit']}" if op else str(goal['operator'])
        result_link = (f"{hit['report']}, с. {hit['page']}", hit['link']) if hit else ('', '')
        context = supplements['goal_context'].get(gid)
        if context and not hit:
            rid, page = context['report'], context['page']
            report = comparison_reports[rid]
            if report['company_id'] != company or not page_match(comparison_pages[rid], page, context['anchor']):
                raise ValueError(f'Cannot verify supplemental context for {gid}')
            reason = context['note']
            result_link = (f'{rid}, с. {page}', pdf_link(report['pdf_source_url'], page))
        goals[company].append((metric, criterion,
                               str(deadline), scope, status, reason,
                               result_link,
                               checked_origins.get(gid, ('Отчёт цели', item['Отчёт цели'])),
                               historical['Вывод и исправления']))
    reviewed = read_json(HERE / 'Итерация_3/Межгодовые_наблюдения.json')
    for row in reviewed:
        report = comparison_reports[row['report']]
        if report['company_id'] != row['entity'] or int(report['year']) != row['report_year']:
            raise ValueError(f'Mismatched metric source: {row["report"]}')
        row['link'] = pdf_link(report['pdf_source_url'], row['page'])
        if not page_match(comparison_pages[row['report']], row['page'], row['row_excerpt']):
            raise ValueError(f'Missing metric row {row["report"]} p.{row["page"]}')
        if not page_match(comparison_pages[row['report']], row['page'], row['year_header']):
            raise ValueError(f'Missing years header {row["report"]} p.{row["page"]}')
        if row.get('restatement') and not page_match(comparison_pages[row['report']],
                                                     row['restatement_page'], row['restatement']):
            raise ValueError(f'Missing restatement note {row["report"]} p.{row["restatement_page"]}')
    for first, second, status in compare_disclosures(reviewed):
        differences[first['entity']].append((first['metric'], str(first['period']), first['boundary'],
            first['value'], second['value'], status, (f"{first['report']}, с. {first['page']}", first['link']),
            (f"{second['report']}, с. {second['page']}", second['link'])))
    return goals, differences, counts


def event_rows(events, data, reports, pages, pdf_dir, *, indexed=None):
    groups = defaultdict(list)
    for report in reports.values():
        groups[report['company_id'], report['year']].append((report['report_id'], pages[report['report_id']]))
    pdf_event_pages = {}

    def find_in_year(event, company, year):
        group = groups[company, year]
        status, hits = screen_event(event, group)
        if hits or not pdf_dir or not group:
            return status, hits
        import pymupdf
        for rid, _ in group:
            if rid not in pdf_event_pages and indexed:
                pdf_event_pages[rid] = {n: v[1] for n, v in indexed(rid).items()}
            if rid not in pdf_event_pages:
                with pymupdf.open(pdf_dir / f'{rid}.pdf') as pdf:
                    pdf_event_pages[rid] = {page.number + 1: normalized(page.get_text(sort=True)) for page in pdf}
        return screen_event(event, [(rid, pdf_event_pages[rid]) for rid, _ in group])

    rows = defaultdict(list)
    for event in events:
        company, year = event['company'], event['date'][:4]
        status, hits = find_in_year(event, company, year)
        if not hits and not event.get('disclosure'):
            _, later_hits = find_in_year(event, company, str(int(year) + 1))
            if later_hits:
                status, hits = 'Найдено позднее упоминание — сверить раскрытие', later_hits
        refs = ', '.join(f'{rid}, с. {page}' for rid, page in hits)
        materiality = event['materiality']
        disclosure = event.get('disclosure')
        if disclosure:
            rid, page = disclosure['report'], disclosure['page']
            report = reports[rid]
            if report['company_id'] != company or report['year'] != year:
                raise ValueError(f'Wrong disclosure scope: {rid}')
            text = pages[rid][page]
            if pdf_dir:
                import pymupdf
                with pymupdf.open(pdf_dir / f'{rid}.pdf') as pdf:
                    text = normalized(pdf[page - 1].get_text())
            actual_match = all(f' {normalized(term)} ' in f' {text} ' for term in disclosure['anchors'])
            if actual_match:
                status = disclosure['status']
                materiality = f"{materiality} {disclosure['note']}"
                refs = (f'{rid}, с. {page}', pdf_link(report['pdf_source_url'], page))
            elif pdf_dir:
                raise ValueError(f'Disclosure not found in PDF text layer: {rid}, {page}')
        rows[company].append((event['date'], event['event'], materiality, status,
                              refs, (event.get('source_label', 'Документ ведомства'), event['url'])))
    source_reviews = read_json(HERE / 'Итерация_3/Сверка_внешних_фактов.json')
    for event in data['Внешние факты']:
        company = event['Компания']
        url = event['Источник']
        review = source_reviews.get(event['Факт ID'])
        status, refs, label = 'Архивное свидетельство — требуется оценка раскрытия', '', 'Архивный источник'
        note = event['Ограничения']
        if review and review['url'] == url:
            status, note, label = review['status'], review['note'], 'Сверенный документ'
            rid = review.get('report')
            if rid:
                report, page = reports[rid], review['page']
                if report['company_id'] != company or report['year'] != event['Дата события'][:4]:
                    raise ValueError(f'Wrong report for archive event {event["Факт ID"]}')
                text = pages[rid][page]
                if pdf_dir:
                    import pymupdf
                    with pymupdf.open(pdf_dir / f'{rid}.pdf') as pdf:
                        text = normalized(pdf[page - 1].get_text())
                if all(f' {normalized(anchor)} ' in f' {text} ' for anchor in review['anchors']):
                    refs = (f'{rid}, с. {page}', pdf_link(report['pdf_source_url'], page))
                elif pdf_dir:
                    raise ValueError(f'Archive event context not found: {rid}, {page}')
        rows[company].append((event['Дата события'], event['Содержание'], note,
                              status, refs, (label, url)))
    return rows


def emit_company(output, company, reports, claims, goals, differences, events, restatements):
    book = ReportBook()
    years = ('2023', '2024', '2025')
    company_reports = [r for r in reports.values() if r['company_id'] == company]
    book.table('Сводка', ('Показатель', 'Значение'), (35, 85),
               [('Компания', company_reports[0]['company']),
                ('Отчётов в реестре', len(company_reports)),
                ('Заявлений', sum(len(claims[company, year]) for year in years)),
                ('Целей с данными для разбора', len(goals[company])),
                ('Границы проверки', 'Структура всех отчётов и цитаты проверены автоматически. '
                 'По каждому заявлению указан отдельный статус внешней проверки. '
                 'Данные по событиям отражают найденные свидетельства и открытые проверки.')])
    for year in years:
        book.table(year, ('№', 'Заявление', 'Тип заявления', 'E/S/G', 'Проверка', 'Причина (источник)',
                          'Сверка цитаты', 'Страница отчёта', 'Внешний источник', 'ID заявления'),
                   (6, 70, 17, 9, 29, 57, 28, 28, 23, 22),
                   [(number, *r) for number, r in enumerate(claims[company, year], 1)])
    book.table('Динамика', ('Показатель', 'Год измерения', 'Периметр', 'Первое значение',
                           'Следующее значение', 'Результат', 'Первый отчёт', 'Следующий отчёт'),
               (54, 15, 34, 15, 15, 27, 26, 26), differences[company])
    book.table('Пересчёты к сверке', ('Год выпуска', 'Более ранние годы рядом', 'Фрагмент поиска', 'Страница отчёта'),
               (16, 22, 95, 31), restatements[company])
    book.table('Обязательства', ('Цель', 'Порог', 'Срок', 'Периметр', 'Результат', 'Причина',
                                 'Отчёт о результате', 'Первоначальная цель', 'Архивная оценка'),
               (48, 19, 10, 27, 28, 44, 26, 23, 54), goals[company])
    book.table('Внешние события', ('Дата', 'Событие', 'Существенность и ограничения', 'Раскрытие', 'Где найдено', 'Источник'),
               (15, 61, 48, 50, 36, 26), events[company])
    book.table('Источники', ('Отчёт', 'Год', 'Страниц', 'PDF'),
               (28, 13, 13, 30), [(r['report_id'], r['year'], r['physical_pages'],
                                    ('Открыть оригинал', r['pdf_source_url'])) for r in company_reports])
    path = output / f'{company}.xlsx'
    book.save(path)
    loaded = load_workbook(path)
    for year in years:
        actual = list(loaded[year].values)[1:]
        expected = claims[company, year]
        if [(row[1], row[9]) for row in actual] != [(row[0], row[8]) for row in expected]:
            raise ValueError(f'Export lost or changed claims: {company} {year}')
    if any(cell.data_type in ('e', 'f') for sheet in loaded for row in sheet for cell in row):
        raise ValueError(f'Unexpected Excel error or formula in {path.name}')


def export_citation_queue(output, originals, claims, reports, pdf_dir=None):
    grouped = defaultdict(list)
    for row in originals:
        grouped[row['Компания'], str(row['Год'])].append(row)
    with output.open('w', encoding='utf-8-sig', newline='') as dst:
        writer = csv.writer(dst, delimiter=';', lineterminator='\n')
        writer.writerow(('claim_id', 'company', 'report_id', 'cited_page', 'review_reason', 'source_url',
                         'word_for_review'))
        for company_year in sorted(grouped):
            for row, result in zip(grouped[company_year], claims[company_year], strict=True):
                if row['Точная цитата'] != result[0]:
                    raise ValueError(f'Citation queue order changed: {row["Заявление ID"]}')
                status = result[5]
                if status.startswith(('Найдена', 'В Markdown найдена', 'В текстовом слое PDF найдена')):
                    continue
                rid = row['Отчёт']
                reference = row['Страница']
                cited = page_numbers(reference)
                report = reports[rid]
                page = cited[0] if len(cited) == 1 and 1 <= cited[0] <= report['physical_pages'] else None
                word = None
                if pdf_dir and page and status.startswith('Цитата обрывается'):
                    import pymupdf
                    with pymupdf.open(pdf_dir / f'{rid}.pdf') as document:
                        text = document[page - 1]
                        word = truncated_word_suggestion(
                            (normalized(text.get_text(sort=order)) for order in (True, False)),
                            row['Точная цитата'])
                writer.writerow((row['Заявление ID'], row['Компания'], rid, reference, status,
                                 pdf_link(report['pdf_source_url'], page), word))


def export_evidence_register(output, originals, reports, live):
    keys = {(row['Заявление ID'], row['Отчёт'], row['Точная цитата'],
             reports[row['Отчёт']]['packaged_md_sha256']) for row in originals}
    states = {'partial': 'Частичная проверка', 'complete': 'Завершена', 'blocked': 'Поиск ограничен',
              'pending_review': 'К ручной сверке', 'returned': 'Возвращена на доработку'}
    origins = {'issuer': 'Компания', 'issuer_republication': 'Перепечатка материалов компании',
               'independent': 'Независимый', 'unknown': 'Не установлена'}
    access = {'full_text': 'Полный текст', 'excerpt': 'Фрагмент документа',
              'snippet': 'Фрагмент из выдачи'}
    relations = {'supports': 'Поддерживает', 'contradicts': 'Противоречит', 'context': 'Контекст'}
    stages = {'disclosures': 'Раскрытия компании', 'registry': 'Реестры', 'courts': 'Суды',
              'regulators': 'Надзорные органы', 'media': 'СМИ', 'primary': 'Первоисточник'}
    directions = {'support': 'Подтверждение', 'contradiction': 'Опровержение'}
    search_status = {'completed': 'Выполнен', 'blocked': 'Ограничен'}
    checks, sources, evidence, searches = [], [], [], []
    claims_by_report = Counter(row['Отчёт'] for row in originals)
    packets_by_report = Counter()
    completed_by_report = Counter()
    for key in sorted(keys.intersection(live)):
        cid, rid, _, _ = key
        status, packet = live[key]
        packets_by_report[rid] += 1
        if status == 'complete':
            completed_by_report[rid] += 1
        checks.append((cid, rid, states[status], evidence_description(packet['reason']),
                       len(packet['searches']), len(packet['evidence'])))
        for source in packet['sources']:
            sources.append((cid, source['id'], source['publisher'], source.get('publication_date'),
                            source['locator'], origins[source['independence']], access[source['access']],
                            ('Открыть источник', source['url'])))
        for item in packet['evidence']:
            evidence.append((cid, item['id'], item['source_id'], relations[item['relation']],
                             evidence_description(item['reason'])))
        for query in packet['searches']:
            searches.append((cid, query['id'], stages[query['stage']], directions[query['direction']],
                             query['query'], search_status[query['status']], query['searched_at'][:10],
                             ', '.join(query['source_ids']), evidence_description(query['outcome_note'])))
    book = ReportBook()
    book.table('Проверки', ('Заявление', 'Отчёт', 'Состояние', 'Основание', 'Записей поиска', 'Связей'),
               (24, 25, 18, 75, 20, 14), checks)
    book.table('Источники', ('Заявление', 'ID источника', 'Издатель', 'Дата публикации', 'Локатор',
                            'Независимость', 'Доступ', 'Источник'),
               (24, 15, 42, 20, 38, 23, 17, 24), sources)
    book.table('Связь с заявлением', ('Заявление', 'ID связи', 'ID источника', 'Отношение', 'Обоснование'),
               (24, 14, 15, 21, 75), evidence)
    book.table('Поиск', ('Заявление', 'ID запроса', 'Где искали', 'Что проверяли',
                         'Запрос', 'Статус', 'Дата поиска', 'ID источников', 'Результат и ограничения'),
               (24, 14, 24, 20, 62, 17, 15, 25, 66), searches)
    book.table('Охват отчётов', ('Компания', 'Отчёт', 'Год', 'Заявления', 'Пакеты веб-проверки',
                               'Завершённые поиски', 'Оригинал PDF'),
               (35, 27, 11, 16, 23, 23, 23),
               [(report['company'], rid, report['year'], claims_by_report[rid], packets_by_report[rid],
                 completed_by_report[rid], ('Открыть отчёт', report['pdf_source_url']))
                for rid, report in reports.items()])
    book.save(output)


def read_cited_pdf_pages(data, gold, diagnostics, pdf_dir, *, sort=True):
    if pdf_dir is None:
        return {}
    import pymupdf
    requested = defaultdict(set)
    for row in data['Заявления'] + data['Новые доказательства']:
        requested[row['Отчёт']].update(page_numbers(row['Страница']))
    for row in gold:
        requested[row['отчёт']].update(page_numbers(row['страница отчёта']))
    result = {}
    for diag in diagnostics:
        rid = diag['report_id']
        if not requested[rid]:
            continue
        with pymupdf.open(pdf_dir / f'{rid}.pdf') as doc:
            result[rid] = {n: normalized(doc[n-1].get_text(sort=sort))
                           for n in requested[rid] if 1 <= n <= len(doc)}
    return result


def scan_unmatched_pdf_quotes(claims, md_pages, cited_pdf_pages, pdf_dir, *, indexed=None):
    """Search the full text layer for unresolved quotes with exact normalized matching."""
    if pdf_dir is None:
        return {}
    import pymupdf
    formatting = read_json(HERE / 'Итерация_3/Сверка_форматирования_цитат.json')

    def without_layout(text):
        return re.sub(r'[\s\-\uffff]', '', text)

    pending = defaultdict(list)
    for row in claims:
        rid = row['Отчёт']
        quote = row['Точная цитата']
        reference = row['Страница']
        if (page_match(md_pages[rid], reference, quote)
                or page_match(cited_pdf_pages.get(rid, {}), reference, quote)
                or locate_unique_page(md_pages[rid], quote)):
            continue
        pending[rid].append(row)
    matches = {}
    for rid, rows in pending.items():
        if indexed:
            variants = indexed(rid)
        else:
            with pymupdf.open(pdf_dir / f'{rid}.pdf') as doc:
                variants = {}
                for i, page in enumerate(doc, 1):
                    layer = page.get_textpage(flags=pymupdf.TEXTFLAGS_TEXT)
                    variants[i] = tuple(dict.fromkeys(
                        normalized(page.get_text(sort=order, textpage=layer)) for order in (False, True)))
        for row in rows:
            quote, reference = row['Точная цитата'], row['Страница']
            page, kind = locate_pdf_quote(variants, reference, quote)
            if kind == 'missing':
                review = formatting.get(row['Заявление ID'])
                if review and review['report'] == rid and page_numbers(reference) == [review['page']]:
                    source_page = review.get('source_page', review['page'])
                    compact_quote = without_layout(normalized(quote))
                    if compact_quote and any(compact_quote in without_layout(text) for text in variants.get(source_page, ())):
                        page = source_page
                        kind = 'formatting' if page == review['page'] else 'formatting_other'
                if kind == 'missing' and truncated_pdf_quote(variants, reference, quote):
                    kind = 'truncated'
            matches[row['Заявление ID']] = page, kind
    return matches


def benchmark(gold):
    from iteration3_acceptance import classification_metrics, cohen_kappa
    false_rows = {row['claim_id']: row for row in csv_rows(GOLD.with_name('error_analysis_150.csv'))}
    ids = {row['claim_id'] for row in gold}
    if len(ids) != len(gold) or len(gold) != 150 or not false_rows.keys() <= ids:
        raise ValueError('Benchmark must contain exactly 150 distinct claims')
    labels = {'декларативно': 'declarative', 'подтверждено': 'supported', 'противоречит фактам': 'contradicted'}
    predictions = {}
    reference = []
    for row in gold:
        cid = row['claim_id']
        expected = labels[row['gold_label']]
        error = false_rows.get(cid)
        if error and error['gold_label'] != expected:
            raise ValueError(f'Gold labels differ for {cid}')
        predicted = error['agent_label'] if error else expected
        reference.append(expected)
        predictions[cid] = predicted
    metrics = classification_metrics(reference, list(predictions.values()))
    macro = metrics['macro_f1']
    archived = read_json(GOLD.with_name('acceptance_report_tz_3class.json'))
    for name, row in metrics['by_class'].items():
        if any(not isclose(v, archived['strict_all_gold']['by_class'][name][k]) for k, v in row.items()):
            raise ValueError(f'Published benchmark metrics do not match {name}')
    a, b = ([labels[row[which]] for row in gold] for which in ('класс_A_round2', 'класс_B_round2'))
    kappa = cohen_kappa(a, b)
    if not isclose(kappa, archived['cohen_kappa']):
        raise ValueError('Benchmark agreement differs from archive')
    return predictions, {'macro_f1_archive': macro, 'kappa_archive': kappa,
                         'matches_before_adjudication': sum(v == w for v, w in zip(a, b))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--pdf-dir', type=Path)
    parser.add_argument('--research-results', type=Path, action='append', default=[])
    parser.add_argument('--workbook-input', type=Path, default=next(PROJECT.glob(
        '05_Дополнительные_материалы/Работы_Никиты_2026-11-15/03_*/outputs/review_v3/workbook_input.json'), None))
    args = parser.parse_args()
    data = sheets(args.workbook_input)
    args.output.mkdir(parents=True)
    reports, pages, diagnostics = audit_reports(read_json(PROJECT / '00_Отчёты/manifest.json'), args.output, args.pdf_dir)
    pilot, pilot_stats = pilot_predictions()
    gold = csv_rows(GOLD)
    pdf_pages = read_cited_pdf_pages(data, gold, diagnostics, args.pdf_dir)
    current = live_results(args.research_results)
    pdf_matches = scan_unmatched_pdf_quotes(data['Заявления'], pages, pdf_pages, args.pdf_dir)
    claims, counts = claim_rows(data['Заявления'], reports, pages, pilot, pdf_pages, current, pdf_matches)
    export_citation_queue(args.output / 'Очередь_сверки_цитат.csv', data['Заявления'],
                          claims, reports, args.pdf_dir)
    if current:
        export_evidence_register(args.output / 'Журнал_внешних_свидетельств.xlsx', data['Заявления'], reports, current)
    pdf_rescan = Counter(kind for _, kind in pdf_matches.values())
    goals, differences, goal_counts = goal_rows(data, reports, pages, pdf_pages)
    events = event_rows(read_json(HERE / 'Итерация_3/Первичные_события.json'), data, reports, pages, args.pdf_dir)
    restatements = defaultdict(list)
    for rid, report in reports.items():
        for page, years, clue in restatement_candidates(pages[rid], int(report['year'])):
            restatements[report['company_id']].append(
                (report['year'], ', '.join(map(str, years)), clue, (f'{rid}, с. {page}', pdf_link(report['pdf_source_url'], page))))
    companies = {r['company_id']: r['company'] for r in reports.values()}
    for company in companies:
        emit_company(args.output, company, reports, claims, goals, differences, events, restatements)
    book = ReportBook()
    book.table('Компании', ('Код', 'Компания', 'Отчётов', 'Заявлений', 'Целей', 'Внешние свидетельства'),
               (15, 35, 14, 16, 14, 24), [(cid, name, sum(r['company_id'] == cid for r in reports.values()),
                                           sum(len(rows) for (c, _), rows in claims.items() if c == cid),
                                           len(goals[cid]), len(events[cid])) for cid, name in companies.items()])
    predictions, benchmark_metrics = benchmark(gold)
    audit_path = GOLD.with_name('Сверка_цитат_эталона.csv')
    citation_audit = {(r['ID'], r['Отчёт'], r['Страница в эталоне']): r['Сверка']
                      for r in csv_rows(audit_path)} if audit_path.is_file() else {}
    gold_export = []
    predicted_labels = {'supported': 'Подтверждено', 'declarative': 'Декларативно',
                        'contradicted': 'Противоречит фактам'}
    for number, row in enumerate(gold, 1):
        cid, rid, page = row['claim_id'], row['отчёт'], row['страница отчёта']
        quote = row['текст заявления']
        citation = citation_audit.get((cid, rid, page))
        if citation is None:
            exact = any(page_match(source.get(rid, {}), page, quote) for source in (pages, pdf_pages))
            citation = 'Найдена на странице' if exact else 'Сверить в PDF'
        gold_export.append((number, row['компания'], row['год'], quote, row['gold_label'],
                            row['gold_reason'], citation, 'Слепая модельная разметка',
                            predicted_labels[predictions[cid]], None, None, None, cid))
    book.table('Эталон 150', ('№', 'Компания', 'Год', 'Заявление', 'Класс эталона', 'Обоснование',
                             'Сверка цитаты', 'Основание разметки', 'Прежняя оценка агента', 'Оценка 1', 'Оценка 2',
                             'Решение команды', 'ID заявления'),
               (6, 26, 10, 68, 21, 52, 32, 32, 29, 19, 19, 23, 22), gold_export)
    book.save(args.output / 'Сводка.xlsx')
    summary = {'reports': len(diagnostics), 'pdfs_opened': sum(r['pdf_pages'] is not None for r in diagnostics),
               'pages': sum(r['pages'] for r in diagnostics), 'companies': len(companies),
               'claims': sum(len(v) for v in claims.values()), 'claim_statuses': dict(counts),
               'full_pdf_quote_rescan': dict(pdf_rescan), 'linked_live_packets': len(current), 'goals': dict(goal_counts), 'interyear_comparisons': sum(map(len, differences.values())),
               'event_candidates': sum(map(len, events.values())),
               'restatement_candidate_pages': sum(map(len, restatements.values())), 'pilot_replay': pilot_stats,
               'benchmark_rows': len(gold), 'benchmark_method': 'model_annotation',
               'benchmark_metrics': benchmark_metrics}
    out = json.dumps(summary, ensure_ascii=False, indent=2)
    (args.output / 'Сводка.json').write_text(out + '\n', encoding='utf-8')
    print(out)


if __name__ == '__main__':
    main()
