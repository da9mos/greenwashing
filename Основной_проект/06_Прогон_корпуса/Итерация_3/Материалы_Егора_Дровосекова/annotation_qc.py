"""Build the annotation intake register and calculate agreement before arbitration."""
import argparse
import csv
import json
from collections import Counter
from datetime import date
from pathlib import Path

from build_sample import ANNOTATION_FIELDS, FIELDS, read_csv, write_csv

HERE = Path(__file__).resolve().parent
CLASSES = ('supported', 'declarative', 'contradicted')
STATUSES = (*CLASSES, 'open')
OPEN_REASONS = (
    'source_unavailable', 'source_mismatch', 'partial', 'insufficient_evidence',
    'conflicting_evidence', 'not_due', 'unknown_deadline', 'not_researched',
)
OBJECTS = ('reported_fact', 'promise_made', 'promise_fulfillment', 'principle')
PDF_CHECKS = ('verified', 'source_mismatch', 'source_unavailable')


def load_packet(path, expected_ids):
    rows = read_csv(path)
    if not rows or set(FIELDS + ANNOTATION_FIELDS) - rows[0].keys():
        raise ValueError(f'{path.name}: отсутствует часть столбцов кодбука')
    if any(None in row or None in row.values() for row in rows):
        raise ValueError(f'{path.name}: есть строки с неверным числом полей')
    by_id = {row['claim_id']: row for row in rows}
    if len(by_id) != len(rows) or by_id.keys() - expected_ids:
        raise ValueError(f'{path.name}: обнаружены дубли или незарегистрированные ID')
    reviewers = {row['annotator'].strip().casefold() for row in rows if row['annotator'].strip()}
    if len(reviewers) > 1:
        raise ValueError(f'{path.name}: в одном пакете указано больше одного аннотатора')
    return by_id, reviewers


def inspect(reference, received):
    if received is None:
        return 'missing', '', 'Строка не получена'
    if any(received[field] != reference[field] for field in FIELDS):
        return 'review', '', 'Изменены исходные данные строки'
    row = {field: received[field].strip() for field in ANNOTATION_FIELDS}
    status = row['status']
    if not status:
        return 'missing', '', 'Статус не заполнен'
    if status not in STATUSES:
        return 'review', status, 'Неизвестный статус'
    gaps = [name for name in ('annotator', 'reviewed_at', 'rationale') if not row[name]]
    if row['reviewed_at']:
        try:
            if date.fromisoformat(row['reviewed_at']).isoformat() != row['reviewed_at']:
                gaps.append('reviewed_at: нужен формат ГГГГ-ММ-ДД')
        except ValueError:
            gaps.append('reviewed_at: неверная дата')
    if row['pdf_check'] not in PDF_CHECKS:
        gaps.append('pdf_check')
    if row['pdf_check'] == 'verified':
        if not (row['checked_pdf_page'].isascii() and row['checked_pdf_page'].isdigit()
                and int(row['checked_pdf_page']) > 0):
            gaps.append('checked_pdf_page')
        if not row['pdf_locator']:
            gaps.append('pdf_locator')
    if status == 'open':
        if row['open_reason'] not in OPEN_REASONS:
            gaps.append('open_reason')
        if not row['search_note']:
            gaps.append('search_note')
    else:
        if row['open_reason']:
            gaps.append('open_reason: должно быть пустым')
        if row['pdf_check'] != 'verified':
            gaps.append('проверка исходной страницы')
        if row['assessment_object'] not in OBJECTS:
            gaps.append('assessment_object')
        gaps.extend(name for name in ('proposition', 'evidence_url', 'evidence_locator',
                                      'evidence_excerpt_or_value') if not row[name])
    return ('review', status, ', '.join(gaps)) if gaps else ('received', status, '')


def agreement(pairs, labels):
    matrix = Counter((a, b) for a, b in pairs if a in labels and b in labels)
    n = sum(matrix.values())
    matched = sum(matrix[label, label] for label in labels)
    expected_numerator = sum(
        sum(matrix[label, b] for b in labels) * sum(matrix[a, label] for a in labels)
        for label in labels
    )
    denominator = n * n - expected_numerator
    return {
        'pairs': n,
        'matched': matched,
        'kappa': (n * matched - expected_numerator) / denominator if denominator else None,
        'matrix': {a: {b: matrix[a, b] for b in labels} for a in labels},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('annotator_a', type=Path)
    parser.add_argument('annotator_b', type=Path)
    parser.add_argument('register', type=Path)
    args = parser.parse_args()
    manifest = json.loads((HERE / 'sample-manifest.json').read_text(encoding='utf-8'))
    template = read_csv(HERE / 'annotator-a.csv')
    ids = manifest['control_ids']
    if [row['claim_id'] for row in template] != ids or len(ids) != len(set(ids)):
        raise ValueError('Шаблон и паспорт выборки расходятся')
    a, author_a = load_packet(args.annotator_a, set(ids))
    b, author_b = load_packet(args.annotator_b, set(ids))
    if author_a & author_b:
        raise ValueError('Обе таблицы указывают одного аннотатора')

    register = []
    pairs = []
    a_counts = Counter()
    b_counts = Counter()
    for row in template:
        claim = row['claim_id']
        state_a, label_a, note_a = inspect(row, a.get(claim))
        state_b, label_b, note_b = inspect(row, b.get(claim))
        a_counts[state_a] += 1
        b_counts[state_b] += 1
        paired = state_a == state_b == 'received'
        if paired:
            pairs.append((label_a, label_b))
        register.append({
            'claim_id': claim, 'company_id': row['company_id'],
            'report_id': row['report_id'], 'pdf_page': row['pdf_page'],
            'a_state': state_a, 'a_status': label_a, 'a_note': note_a,
            'b_state': state_b, 'b_status': label_b, 'b_note': note_b,
            'pair_state': 'pending' if not paired else 'same_status' if label_a == label_b else 'divergent',
        })

    write_csv(args.register, tuple(register[0]), register)
    print(json.dumps({
        'sample_id': manifest['sample_id'],
        'expected_ids': len(ids),
        'annotator_a': dict(a_counts),
        'annotator_b': dict(b_counts),
        'closed_class_agreement': agreement(pairs, CLASSES),
        'agreement_including_open': agreement(pairs, STATUSES),
    }, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
