"""Приёмка двух человеческих разметок в формате плана от 19.12.2026."""
import argparse
import csv
import json
from pathlib import Path

from annotation_qc import agreement

HERE = Path(__file__).resolve().parent
CLASSES = ('подтверждено', 'декларативно', 'противоречит фактам')


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream, delimiter=';'))


def primary(path, person, expected_ids):
    result = {}
    prefix = f'human{person}_'
    required = ('claim_id', prefix + 'label', prefix + 'reason', prefix + 'rule_code')
    for row in read_csv(path):
        if any(field not in row for field in required):
            raise ValueError(f'{path}: неполный формат')
        claim_id = row['claim_id']
        if claim_id not in expected_ids or claim_id in result:
            raise ValueError(f'{path}: неизвестный или повторный ID {claim_id}')
        label, reason, rule = (row[k].strip() for k in required[1:])
        if label and label not in CLASSES:
            raise ValueError(f'{claim_id}: неизвестный класс {label}')
        if label and not (reason and rule):
            raise ValueError(f'{claim_id}: отсутствует основание или правило')
        result[claim_id] = (label, reason, rule)
    if set(result) != expected_ids:
        raise ValueError(f'{path}: неполный набор ID')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('first', type=Path)
    parser.add_argument('second', type=Path)
    parser.add_argument('--sample', type=Path, default=HERE / 'Вход_150_слепая_разметка.csv')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    sample = read_csv(args.sample)
    ids = [row['claim_id'] for row in sample]
    if len(ids) != 150 or len(set(ids)) != 150:
        raise ValueError('Ожидается 150 уникальных ID.')
    a = primary(args.first, 1, set(ids))
    b = primary(args.second, 2, set(ids))
    complete = [(a[k][0], b[k][0]) for k in ids if a[k][0] and b[k][0]]
    stats = agreement(complete, CLASSES)
    stats.update(total=150, human1_completed=sum(bool(row[0]) for row in a.values()),
                 human2_completed=sum(bool(row[0]) for row in b.values()))
    stats['full_pair_coverage'] = stats['pairs'] == 150
    stats['kappa_threshold_passed'] = (
        stats['full_pair_coverage'] and stats['kappa'] is not None and stats['kappa'] >= 0.6
    )
    args.out.mkdir(parents=True, exist_ok=True)
    arbitration = args.out / 'human_arbitration.csv'
    if arbitration.exists():
        raise FileExistsError(f'{arbitration}: выберите отдельную папку, чтобы сохранить предыдущий арбитраж')
    file = args.out / 'human_agreement.json'
    file.write_text(json.dumps(stats, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    fields = ['claim_id', 'human1_label', 'human1_reason', 'human1_rule_code',
              'human2_label', 'human2_reason', 'human2_rule_code', 'review_status',
              'final_label', 'final_reason', 'reviewer', 'reviewed_at']
    with arbitration.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream, delimiter=';')
        writer.writerow(fields)
        for k in ids:
            status = 'waiting_for_pair' if not (a[k][0] and b[k][0]) else (
                'agree' if a[k][0] == b[k][0] else 'disagree')
            writer.writerow([k, *a[k], *b[k], status, '', '', '', ''])
    print(json.dumps({k: v for k, v in stats.items() if k != 'matrix'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
