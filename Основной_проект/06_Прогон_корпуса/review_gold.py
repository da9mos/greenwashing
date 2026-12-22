"""Prepare a blind review workbook and compare two independently returned copies."""
import argparse
import csv
import json
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.worksheet.datavalidation import DataValidation

from iteration3_acceptance import cohen_kappa
from run_longitudinal import (
    GOLD, PILOT, PROJECT, ReportBook, csv_rows, locate_unique_page, page_match,
    pdf_link, read_cited_pdf_pages, read_json, report_structure, scan_unmatched_pdf_quotes,
    sheets, substantial_url,
)

LABELS = {
    'подтверждено': 'supported',
    'декларативно': 'declarative',
    'противоречит фактам': 'contradicted',
}
TAB = 'Разметка 150'
HEADERS = ('ID', 'Компания', 'Отчёт', 'Физическая страница', 'Заявление', 'PDF',
           'Класс', 'Обоснование', 'Источник проверки', 'Страница или локатор')
AUDIT = GOLD.with_name('Сверка_цитат_эталона.csv')


def frozen_sample():
    reports = {row['report_id']: row for row in read_json(PROJECT / '00_Отчёты/manifest.json')}
    sample = []
    for row in csv_rows(GOLD):
        rid = row['отчёт']
        page = int(row['страница отчёта'])
        report = reports[rid]
        if report['company_id'] != row['код компании'] or not 1 <= page <= report['physical_pages']:
            raise ValueError(f'Некорректный источник эталонной строки {row["claim_id"]}')
        sample.append((row['claim_id'], row['компания'], rid, page, row['текст заявления'],
                       pdf_link(report['pdf_source_url'], page)))
    if len(sample) != 150 or len({row[0] for row in sample}) != 150:
        raise ValueError('Эталон должен содержать ровно 150 уникальных строк')
    return sample


def source_packet(ids):
    facts = {row['fact_id']: row for row in csv_rows(PILOT / 'external_facts.csv')}
    linked = []
    for row in csv_rows(PILOT / 'claim_fact_links.csv'):
        cid = row['claim_id']
        fact = facts.get(row['fact_id'])
        if cid in ids and fact and substantial_url(fact['source_url']):
            linked.append((cid, fact['event_date'], fact['publisher'], fact['locator'],
                           fact['excerpt'], ('Открыть источник', fact['source_url'])))
    dynamics = []
    for row in csv_rows(PILOT / 'dynamics.csv'):
        if row['claim_id'] in ids and substantial_url(row['source_url']):
            dynamics.append((row['claim_id'], row['indicator'], row['unit'], row['basis_scope'],
                             row['year_2023'], row['year_2024'], row['year_2025'],
                             row['locator'], ('Открыть источник', row['source_url'])))
    archived = next(PROJECT.glob('05_Дополнительные_материалы/Работы_Никиты_2026-11-15/03_*/outputs/review_v3/workbook_input.json'), None)
    measurements = []
    if archived:
        data = sheets(archived)
        relevant = {row['Цель ID']: row for row in data['Динамика'] if row['Заявление ID'] in ids}
        for row in data['Новые доказательства']:
            goal = relevant.get(row['Цель ID'])
            if (not goal or row['Заменено проверкой'] or row['Сопоставимо'] != 'Да'
                    or row['Компания'] != goal['Компания'] or not substantial_url(row['Источник'] or '')):
                continue
            measurements.append((goal['Заявление ID'], goal['Показатель'], row['Год'], row['Найденное значение'],
                                 row['Отчёт'], row['Страница'], row['Точная цитата'],
                                 ('Открыть источник', row['Источник'])))
    return linked, dynamics, measurements


def write_template(output, sample):
    book = ReportBook()
    sheet = book.table(TAB, HEADERS, (23, 27, 24, 15, 72, 22, 25, 55, 40, 30),
                       [(*row[:5], ('Открыть страницу', row[5]), None, None, None, None)
                        for row in sample])
    choices = DataValidation(type='list', formula1='"' + ','.join(LABELS) + '"',
                             allow_blank=True, showErrorMessage=True, errorStyle='stop')
    choices.error = 'Выберите класс по кодбуку.'
    sheet.add_data_validation(choices)
    choices.add('G2:G151')
    linked, dynamics, measurements = source_packet({row[0] for row in sample})
    book.table('Внешние свидетельства', ('ID', 'Дата события', 'Издатель', 'Локатор',
                                         'Фрагмент источника', 'Источник'),
               (24, 17, 38, 38, 72, 24), linked)
    book.table('Ряды показателей', ('ID', 'Показатель', 'Единица', 'Периметр и база',
                                    '2023', '2024', '2025', 'Локатор', 'Источник'),
               (24, 60, 18, 48, 14, 14, 14, 38, 24), dynamics)
    book.table('Измерения по отчётам', ('ID', 'Показатель', 'Год измерения', 'Значение',
                                       'Отчёт', 'Страница', 'Фрагмент источника', 'Источник'),
               (24, 52, 18, 17, 28, 15, 68, 23), measurements)
    if AUDIT.is_file():
        audit = csv_rows(AUDIT)
        expected = [(item[0], item[2], str(item[3])) for item in sample]
        actual = [(item['ID'], item['Отчёт'], item['Страница в эталоне']) for item in audit]
        if expected != actual:
            raise ValueError('Сверка цитат относится к другой версии выборки')
        if any(row['PDF'] != pdf_link(item[5], row['Найденная страница'] or item[3])
               for row, item in zip(audit, sample)):
            raise ValueError('Ссылка в сверке цитат не совпадает с источником эталона')
        book.table('Сверка цитат', ('ID', 'Страница в эталоне', 'Сверка', 'Найденная страница',
                                   'Источник совпадения', 'PDF'),
                   (24, 21, 37, 22, 24, 23),
                   [(item['ID'], item['Страница в эталоне'], item['Сверка'], item['Найденная страница'],
                     item['Источник совпадения'], ('Открыть страницу', item['PDF'])) for item in audit])
    book.save(output)


def read_reviews(path, sample):
    workbook = load_workbook(path)
    sheet = workbook[TAB]
    if tuple(c.value for c in sheet[1]) != HEADERS:
        raise ValueError(f'Заголовки разметки изменены: {path.name}')
    expected = {r[0]: r for r in sample}
    seen, annotations = set(), {}
    for cells in list(sheet.rows)[1:]:
        if all(c.value is None for c in cells):
            continue
        values = tuple(c.value for c in cells)
        cid = values[0]
        original = expected.get(cid)
        if (cid in seen or not original or values[:5] != original[:5]
                or not cells[5].hyperlink or cells[5].hyperlink.target != original[5]):
            raise ValueError(f'Строка отсутствует, изменена или задвоена: {cid}')
        seen.add(cid)
        label, reason, source, locator = values[6:]
        if not any(v is not None for v in values[6:]):
            continue
        if (any(c.data_type == 'f' for c in cells[6:]) or label not in LABELS
                or not all(isinstance(x, str) and x.strip() for x in (reason, source))
                or not substantial_url(source.strip())
                or locator is None or not str(locator).strip()):
            raise ValueError(f'Нужны класс, обоснование, ссылка и локатор: {cid}')
        annotations[cid] = {'label': LABELS[label], 'reason': reason.strip(),
                            'source': source.strip(), 'locator': str(locator).strip()}
    if seen != set(expected):
        raise ValueError(f'Часть строк удалена: {path.name}')
    return annotations


def compare(left, right, sample, names):
    if len({name.strip().casefold() for name in names if name.strip()}) != 2:
        raise ValueError('Укажите имена двух разных участников')
    if left.resolve() == right.resolve():
        raise ValueError('Нужны два независимо заполненных файла')
    first = read_reviews(left, sample)
    second = read_reviews(right, sample)
    ids = [row[0] for row in sample if row[0] in first and row[0] in second]
    disagreements = [{'claim_id': cid, 'first': first[cid], 'second': second[cid]}
                     for cid in ids if first[cid]['label'] != second[cid]['label']]
    complete = len(ids) == len(sample)
    kappa = cohen_kappa([first[cid]['label'] for cid in ids], [second[cid]['label'] for cid in ids]) if complete else None
    return {
        'first_reviewer': names[0].strip(), 'second_reviewer': names[1].strip(),
        'total': len(sample), 'first_annotated': len(first), 'second_annotated': len(second),
        'both_annotated': len(ids), 'kappa_before_adjudication': kappa,
        'disagreements': disagreements,
        'method': 'Проверены строки, классы и ссылки; независимость работы участники подтверждают отдельно.',
    }


def audit_citations(sample, pdf_dir, output):
    registry = {row['report_id']: row for row in read_json(PROJECT / '00_Отчёты/manifest.json')}
    md_pages = {}
    diagnostics = []
    originals = []
    for cid, _, rid, page, quote, _ in sample:
        originals.append({'Заявление ID': cid, 'Отчёт': rid, 'Страница': page, 'Точная цитата': quote})
        if rid not in md_pages:
            diag, md_pages[rid] = report_structure(
                registry[rid], PROJECT / registry[rid]['repository_path'], pdf_dir / f'{rid}.pdf')
            diagnostics.append(diag)
    inputs = {'Заявления': originals, 'Новые доказательства': []}
    pdf_pages = read_cited_pdf_pages(inputs, [], diagnostics, pdf_dir)
    original_order = read_cited_pdf_pages(inputs, [], diagnostics, pdf_dir, sort=False)
    matches = scan_unmatched_pdf_quotes(
        [row for row in originals if not page_match(original_order[row['Отчёт']],
                                                   row['Страница'], row['Точная цитата'])],
        md_pages, pdf_pages, pdf_dir)
    descriptions = {'cited': 'Совпадает на указанной странице', 'other': 'Найдена на другой странице',
                    'ambiguous': 'Совпадение на нескольких страницах', 'missing': 'Требуется сверка',
                    'truncated': 'Обрыв цитаты посреди слова'}
    with output.open('x', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream, delimiter=';', lineterminator='\n')
        writer.writerow(('ID', 'Компания', 'Отчёт', 'Страница в эталоне', 'Сверка',
                         'Найденная страница', 'Источник совпадения', 'PDF'))
        for cid, company, rid, cited, quote, link in sample:
            page = page_match(pdf_pages[rid], cited, quote) or page_match(original_order[rid], cited, quote)
            origin = 'Текстовый слой PDF'
            if page is None:
                page = page_match(md_pages[rid], cited, quote)
                origin = 'Markdown'
            kind = 'cited'
            if page is None:
                page = locate_unique_page(md_pages[rid], quote)
                kind = 'other'
            if page is None:
                page, kind = matches[cid]
                origin = 'Текстовый слой PDF' if page else ''
            writer.writerow((cid, company, rid, cited, descriptions[kind], page, origin,
                             pdf_link(link, page or cited)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    tmpl = sub.add_parser('template')
    tmpl.add_argument('output', type=Path)
    check = sub.add_parser('compare')
    check.add_argument('first', type=Path)
    check.add_argument('second', type=Path)
    check.add_argument('--first-reviewer', required=True)
    check.add_argument('--second-reviewer', required=True)
    audit = sub.add_parser('audit')
    audit.add_argument('--pdf-dir', required=True, type=Path)
    audit.add_argument('output', type=Path)
    args = parser.parse_args()
    sample = frozen_sample()
    if args.command == 'template':
        if args.output.exists():
            raise FileExistsError(args.output)
        write_template(args.output, sample)
    elif args.command == 'compare':
        print(json.dumps(compare(args.first, args.second, sample,
                                 (args.first_reviewer, args.second_reviewer)), ensure_ascii=False, indent=2))
    else:
        audit_citations(sample, args.pdf_dir, args.output)


if __name__ == '__main__':
    main()
