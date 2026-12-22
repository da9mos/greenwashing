"""Rebuild the blinded annotation packets from the three pinned project CSVs."""
import argparse
import csv
import hashlib
import json
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import quote, urlsplit

PILOT = ('GAZP', 'ROSN', 'LKOH', 'TATN', 'NORN', 'RUAL', 'CHMF', 'SIBR', 'PHOR')
CALIBRATION = {
    'GAZP-2023-009', 'LKOH-2025-005', 'PLZL-2023-001', 'PLZL-2023-008',
    'PLZL-2023-010', 'PLZL-2025-003',
}
REPLACE_ID = 'PLZL-2023-012'
KEEP_ID = 'PLZL-2023-011'
NEW_ID = 'PLZL-2025-006'
PDF_OVERRIDES = {
    'PLZL-2025-ОУР': 'https://sustainability.polyus.com/upload/files/esg-data-and-reports/2025/sustainable_development_report_2025.pdf',
}
BASE = '0742900ce2e7997d5593ea35ad66ade70fad7d02'
SUBMISSION = 'c1c8ca1af9948c1f0e6f93986c688118c6ecc8cb'
PLAN = '8f8d89c7b5207c1ef0f4a794bcb65605c7a3be5e'
SAMPLE_ID = 'sber-iteration3-classes-150-v1-2026-12-14'
ROOT = 'https://github.com/da9mos/greenwashing/blob'
FIELDS = (
    'claim_id', 'company_id', 'company', 'report_id', 'report_year', 'pdf_page',
    'pdf_url', 'pdf_url_alternate', 'report_text_url', 'quote', 'comparison_urls',
)
ANNOTATION_FIELDS = (
    'checked_pdf_page', 'pdf_check', 'pdf_locator', 'proposition', 'assessment_object', 'status',
    'open_reason', 'evidence_url', 'evidence_locator', 'evidence_excerpt_or_value',
    'search_note', 'rationale', 'annotator', 'reviewed_at',
)


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream, delimiter=';'))


def write_csv(path, fields, rows):
    with path.open('x', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter=';')
        writer.writeheader()
        writer.writerows(rows)


def github(revision, path):
    return f'{ROOT}/{revision}/{quote(path, safe="/")}'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalized_quote(row):
    return ' '.join(unicodedata.normalize('NFKC', row['текст заявления']).casefold().split())


def report_text_url(report):
    return github(BASE, 'Основной_проект/' + report['repository_path'])


def url_list(*fields):
    links = {}
    for value in fields:
        for link in value.splitlines():
            link = link.strip()
            if urlsplit(link).scheme in ('https', 'http'):
                links[link] = None
    return '\n'.join(links)


def make_packet(rows, registry):
    packet = []
    for row in rows:
        report = registry[row['отчёт']]
        page = int(row['страница отчёта'])
        if (report['company_id'] != row['код компании'] or report['year'] != row['год']
                or not 1 <= page <= int(report['physical_pages'])):
            raise ValueError(f'Некорректная ссылка на отчёт или страницу: {row["claim_id"]}')
        archive_pdf = row['источник заявления']
        primary_pdf = PDF_OVERRIDES.get(row['отчёт'], archive_pdf)
        alternate_pdf = archive_pdf if primary_pdf != archive_pdf else report['pdf_source_url']
        packet.append({
            'claim_id': row['claim_id'],
            'company_id': row['код компании'],
            'company': row['компания'],
            'report_id': row['отчёт'],
            'report_year': row['год'],
            'pdf_page': page,
            'pdf_url': primary_pdf,
            'pdf_url_alternate': alternate_pdf if primary_pdf != alternate_pdf else '',
            'report_text_url': f'{report_text_url(report)}#pdf-page-{page}',
            'quote': row['текст заявления'],
            'comparison_urls': url_list(row['источники сравнения'], row['источник факта']),
        })
    return packet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('template', type=Path)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('registry', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    template = read_csv(args.template)
    dataset = {row['claim_id']: row for row in read_csv(args.dataset)}
    registry = {row['report_id']: row for row in read_csv(args.registry)}
    template_ids = [row['claim_id'] for row in template]
    original_ids = set(template_ids)
    if len(template_ids) != 150 or len(original_ids) != 150:
        raise ValueError('Исходный список должен содержать 150 уникальных ID')
    source_fields = ('компания', 'код компании', 'год', 'текст заявления', 'отчёт',
                     'страница отчёта', 'источник заявления')
    for row in template:
        archived = dataset[row['claim_id']]
        if any(row[field] != archived[field] for field in source_fields):
            raise ValueError(f'Шаблон и датасет расходятся: {row["claim_id"]}')
    for field in ('отчёт', 'страница отчёта', 'текст заявления'):
        if dataset[KEEP_ID][field] != dataset[REPLACE_ID][field]:
            raise ValueError('Две архивные строки перестали быть точным дублем')
    for field in ('код компании', 'тип заявления', 'блок ESG'):
        if dataset[NEW_ID][field] != dataset[REPLACE_ID][field]:
            raise ValueError('Замена перестала соответствовать компании, типу и блоку ESG')
    if NEW_ID in original_ids or CALIBRATION & (original_ids | {NEW_ID}):
        raise ValueError('Повтор ID между исходным списком, заменой и калибровкой')
    control = [dataset[NEW_ID if claim == REPLACE_ID else claim] for claim in template_ids]
    calibration = [dataset[claim] for claim in sorted(CALIBRATION)]
    all_quotes = {normalized_quote(row) for row in control + calibration}
    if len(all_quotes) != len(control) + len(calibration) or '' in all_quotes:
        raise ValueError('Есть пустые или повторяющиеся цитаты')
    reports = {row['отчёт'] for row in control}
    if sum(row['код компании'] in PILOT for row in control) != 46:
        raise ValueError('Изменилось пересечение с девятью компаниями пилота')
    packet = make_packet(control, registry)
    for name in ('annotator-a.csv', 'annotator-b.csv'):
        write_csv(args.output / name, FIELDS + ANNOTATION_FIELDS, packet)
    write_csv(args.output / 'calibration.csv', FIELDS + ANNOTATION_FIELDS,
              make_packet(calibration, registry))
    source_rows = []
    for report_id in sorted(reports | {row['отчёт'] for row in calibration}):
        row = registry[report_id]
        source_rows.append({
            'report_id': report_id,
            'company_id': row['company_id'],
            'report_year': row['year'],
            'physical_pages': row['physical_pages'],
            'pdf_url': PDF_OVERRIDES.get(report_id, row['pdf_source_url']),
            'markdown_url': report_text_url(row),
            'packaged_md_sha256': row['packaged_md_sha256'],
        })
    write_csv(args.output / 'report-sources.csv', tuple(source_rows[0]), source_rows)
    manifest = {
        'sample_id': SAMPLE_ID,
        'plan': github(PLAN, 'Основной_проект/06_Прогон_корпуса/Итерация_3/README.md'),
        'inputs': {
            'template': {'url': github(SUBMISSION, 'Итерация_2/Ручная_разметка_150.csv'), 'sha256': sha(args.template)},
            'dataset': {'url': github(SUBMISSION, 'Итерация_2/Датасет_500.csv'), 'sha256': sha(args.dataset)},
            'reports': {'url': github(BASE, 'Основной_проект/00_Отчёты/Реестр_отчётов.csv'), 'sha256': sha(args.registry)},
        },
        'design': 'Готовый список второй итерации с одной документированной заменой полного дубля',
        'replacement': {
            'kept_duplicate_id': KEEP_ID,
            'removed_duplicate_id': REPLACE_ID,
            'replacement_id': NEW_ID,
            'reason': 'Одинаковые цитата, отчёт и физическая страница у двух ID. Замена сохраняет компанию, тип и блок ESG.',
            'replacement_pdf_page': f'{PDF_OVERRIDES["PLZL-2025-ОУР"]}#page=111',
        },
        'order': 'Порядок исходного списка с заменой на месте удалённого дубля',
        'source_template_count': len(template),
        'control_count': len(control),
        'pilot_control_count': sum(row['код компании'] in PILOT for row in control),
        'calibration_count': len(calibration),
        'control_report_count': len(reports),
        'archival_preliminary_labels_withheld': sum(bool(row['класс'].strip()) for row in control),
        'control_by_company': dict(sorted(Counter(row['код компании'] for row in control).items())),
        'control_by_year': dict(sorted(Counter(row['год'] for row in control).items())),
        'control_by_esg': dict(sorted(Counter(row['блок ESG'] for row in control).items())),
        'control_by_input_type': dict(sorted(Counter(row['тип заявления'] for row in control).items())),
        'control_ids': [row['claim_id'] for row in control],
        'calibration_ids': [row['claim_id'] for row in calibration],
        'files_sha256': {name: sha(args.output / name) for name in
                         ('annotator-a.csv', 'annotator-b.csv', 'calibration.csv', 'report-sources.csv')},
    }
    with (args.output / 'sample-manifest.json').open('x', encoding='utf-8') as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


if __name__ == '__main__':
    main()
