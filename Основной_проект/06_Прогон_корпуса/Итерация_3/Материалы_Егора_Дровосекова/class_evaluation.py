"""Prepare arbitration and evaluate one version of the classifier on the fixed sample."""
import argparse
import csv
import json
from collections import Counter
from datetime import date
from pathlib import Path

from annotation_qc import CLASSES, HERE, OBJECTS, OPEN_REASONS, STATUSES, agreement, inspect, load_packet
from build_sample import read_csv, sha, write_csv

GOLD_FIELDS = (
    'final_status', 'final_proposition', 'final_assessment_object',
    'final_open_reason', 'final_evidence_url', 'final_evidence_locator',
    'decision_reason', 'reviewer', 'resolved_at',
)
PREDICTION_FIELDS = (
    'claim_id', 'status', 'raw_status', 'result_ref', 'alignment_status',
)
OUTCOMES = (*STATUSES, 'unaligned', 'missing')


def load_inputs(args):
    template = HERE / 'annotator-a.csv'
    manifest = json.loads((HERE / 'sample-manifest.json').read_text(encoding='utf-8'))
    references = read_csv(template)
    ids = manifest['control_ids']
    if ([row['claim_id'] for row in references] != ids or len(ids) != len(set(ids))
            or sha(template) != manifest['files_sha256'][template.name]):
        raise ValueError('Шаблон и паспорт выборки расходятся')
    a_rows, a_authors = load_packet(args.annotator_a, set(ids))
    b_rows, b_authors = load_packet(args.annotator_b, set(ids))
    if a_authors & b_authors:
        raise ValueError('Обе таблицы указывают одного аннотатора')
    return manifest, references, a_rows, b_rows


def primary_fields(source, row, prefix):
    state, status, note = inspect(source, row)
    row = row or {}
    return {
        f'{prefix}_intake': state,
        f'{prefix}_status': status,
        f'{prefix}_intake_note': note,
        f'{prefix}_open_reason': row.get('open_reason', ''),
        f'{prefix}_proposition': row.get('proposition', ''),
        f'{prefix}_assessment_object': row.get('assessment_object', ''),
        f'{prefix}_evidence_url': row.get('evidence_url', ''),
        f'{prefix}_evidence_locator': row.get('evidence_locator', ''),
        f'{prefix}_evidence_excerpt': row.get('evidence_excerpt_or_value', ''),
        f'{prefix}_rationale': row.get('rationale', ''),
    }


def prepare_arbitration(references, a_rows, b_rows):
    result = []
    for source in references:
        claim = source['claim_id']
        a = primary_fields(source, a_rows.get(claim), 'a')
        b = primary_fields(source, b_rows.get(claim), 'b')
        review_state = 'waiting_for_pair'
        if a['a_intake'] == b['b_intake'] == 'received':
            both_match = all(
                a[f'a_{field}'].strip() == b[f'b_{field}'].strip()
                for field in ('status', 'open_reason', 'proposition', 'assessment_object',
                              'evidence_url', 'evidence_locator', 'evidence_excerpt')
            )
            review_state = 'review_matching' if both_match else 'review_difference'
        result.append({
            'claim_id': claim, 'company_id': source['company_id'],
            'report_id': source['report_id'], 'pdf_page': source['pdf_page'],
            'pdf_url': source['pdf_url'], 'quote': source['quote'],
            **a, **b, 'review_state': review_state,
            **dict.fromkeys(GOLD_FIELDS, ''),
        })
    return result


def indexed_csv(path, required_fields, expected_ids):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream, delimiter=';')
        header = reader.fieldnames or []
        if not set(required_fields) <= set(header) or len(header) != len(set(header)):
            raise ValueError(f'{path.name}: проверьте названия столбцов')
        by_id = {}
        for raw in reader:
            if None in raw or None in raw.values():
                raise ValueError(f'{path.name}, строка {reader.line_num}: неверное число полей')
            row = {field: raw[field].strip() for field in required_fields}
            claim = row['claim_id']
            if claim in by_id or claim not in expected_ids:
                raise ValueError(f'{path.name}: повторяющийся или незарегистрированный ID {claim}')
            by_id[claim] = row
        return by_id


def finalized_gold(gold, ready_ids):
    status_by_id = {}
    for claim, row in gold.items():
        status = row['final_status']
        if not status:
            continue
        if claim not in ready_ids:
            raise ValueError(f'{claim}: итоговая метка требует двух пригодных первичных оценок')
        if status not in STATUSES or not all(row[key] for key in ('decision_reason', 'reviewer')):
            raise ValueError(f'{claim}: проверьте итоговый статус, обоснование и рецензента')
        try:
            valid_date = date.fromisoformat(row['resolved_at']).isoformat() == row['resolved_at']
        except ValueError:
            valid_date = False
        if not valid_date:
            raise ValueError(f'{claim}: нужна дата арбитража в формате ГГГГ-ММ-ДД')
        if status == 'open':
            if row['final_open_reason'] not in OPEN_REASONS:
                raise ValueError(f'{claim}: укажите причину открытого исхода')
        else:
            fields = ('final_proposition', 'final_evidence_url', 'final_evidence_locator')
            if (not all(row[field] for field in fields)
                    or row['final_assessment_object'] not in OBJECTS
                    or row['final_open_reason']):
                raise ValueError(f'{claim}: нужны тезис, предмет оценки, ссылка и локатор')
        status_by_id[claim] = status
    return status_by_id


def prediction_outcomes(predictions):
    outcomes = {}
    for claim, row in predictions.items():
        status = row['status']
        if not status:
            continue
        alignment = row['alignment_status']
        if (status not in STATUSES or alignment not in {'same', 'different', 'uncertain'}
                or not row['raw_status'] or not row['result_ref']):
            raise ValueError(f'{claim}: проверьте класс, сопоставимость и ссылку на ответ агента')
        outcomes[claim] = status if alignment == 'same' else 'unaligned'
    return outcomes


def divide(numerator, denominator):
    return numerator / denominator if denominator else None


def classification(gold, predictions, ids):
    counts = Counter((gold.get(claim, 'pending'), predictions.get(claim, 'missing')) for claim in ids)
    matrix = {g: {p: counts[g, p] for p in OUTCOMES} for g in (*STATUSES, 'pending')}
    by_class = {}
    for label in CLASSES:
        true_positive = counts[label, label]
        support = sum(counts[label, p] for p in OUTCOMES)
        predicted = sum(counts[g, label] for g in CLASSES)
        by_class[label] = {
            'support': support,
            'predicted_on_closed_gold': predicted,
            'tp': true_positive,
            'fp': predicted - true_positive,
            'fn': support - true_positive,
            'precision': divide(true_positive, predicted),
            'recall': divide(true_positive, support),
            'f1': divide(2 * true_positive, support + predicted),
        }
    macro = (sum(row['f1'] for row in by_class.values()) / len(CLASSES)
             if all(row['support'] for row in by_class.values()) else None)
    closed = sum(row['support'] for row in by_class.values())
    return {
        'sample_size': len(ids),
        'gold_closed': closed,
        'gold_open': sum(matrix['open'].values()),
        'gold_pending': sum(matrix['pending'].values()),
        'aligned_coverage': divide(sum(p in STATUSES for p in predictions.values()), len(ids)),
        'aligned_decisive_coverage': divide(sum(p in CLASSES for p in predictions.values()), len(ids)),
        'model_open_on_closed_gold': sum(counts[g, 'open'] for g in CLASSES),
        'model_unaligned_on_closed_gold': sum(counts[g, 'unaligned'] for g in CLASSES),
        'model_missing_on_closed_gold': sum(counts[g, 'missing'] for g in CLASSES),
        'model_decisive_on_open_gold': sum(counts['open', p] for p in CLASSES),
        'matrix': matrix,
        'by_class': by_class,
        'macro_f1': macro,
    }


def evaluate(args, manifest, arbitration):
    ids = manifest['control_ids']
    expected_ids = set(ids)
    gold_rows = indexed_csv(args.gold, ('claim_id', *GOLD_FIELDS), expected_ids)
    predictions = indexed_csv(args.predictions, PREDICTION_FIELDS, expected_ids)
    ready = [row for row in arbitration if row['review_state'] != 'waiting_for_pair']
    gold = finalized_gold(gold_rows, {row['claim_id'] for row in ready})
    outcomes = prediction_outcomes(predictions)
    pairs = [(row['a_status'], row['b_status']) for row in ready]
    metrics = {
        'sample_id': manifest['sample_id'],
        'agent_version': args.agent_version,
        'input_sha256': {name: sha(getattr(args, name)) for name in
                         ('annotator_a', 'annotator_b', 'gold', 'predictions')},
        'agreement_before_arbitration': agreement(pairs, CLASSES),
        'agreement_including_open': agreement(pairs, STATUSES),
        **classification(gold, outcomes, ids),
    }
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(metrics, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('prepare', 'evaluate'):
        command = commands.add_parser(name)
        command.add_argument('annotator_a', type=Path)
        command.add_argument('annotator_b', type=Path)
        if name == 'evaluate':
            command.add_argument('gold', type=Path)
            command.add_argument('predictions', type=Path)
            command.add_argument('--agent-version', required=True)
        command.add_argument('output', type=Path)
    args = parser.parse_args()
    try:
        manifest, references, a_rows, b_rows = load_inputs(args)
        arbitration = prepare_arbitration(references, a_rows, b_rows)
        if args.command == 'prepare':
            write_csv(args.output, tuple(arbitration[0]), arbitration)
        else:
            evaluate(args, manifest, arbitration)
    except (ValueError, OSError) as exc:
        parser.exit(2, f'{exc}\n')


if __name__ == '__main__':
    main()
