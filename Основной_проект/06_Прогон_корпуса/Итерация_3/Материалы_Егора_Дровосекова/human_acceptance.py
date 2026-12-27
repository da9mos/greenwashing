"""Приёмка двух человеческих разметок в формате плана от 19.12.2026."""
import argparse
import csv
import json
from datetime import date
from pathlib import Path
from class_evaluation import (CLASSES as LABELS, PREDICTION_FIELDS, classification,
                              indexed_csv, prediction_outcomes)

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
        if None in row or any(row.get(field) is None for field in required):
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


def resolve(ids, a, b, decisions):
    """До арбитража каппа считается по исходным ответам. Менять их в сводке нельзя."""
    gold = {}
    for key in ids:
        left, right = a[key], b[key]
        item = decisions.get(key, {})
        if item and tuple(item[f'human{n}_{field}'] for n in (1, 2)
                          for field in ('label', 'reason', 'rule_code')) != (*left, *right):
            raise ValueError(f'{key}: после выдачи арбитража изменились первичные ответы')
        final = item.get('final_label')
        if not left[0] or not right[0]:
            if final:
                raise ValueError(f'{key}: нет двух исходных оценок')
            continue
        if left[0] == right[0]:
            if final and final != left[0]:
                raise ValueError(f'{key}: изменена согласованная метка')
            final = left[0]
        elif final:
            if final not in CLASSES or not all(item[k] for k in ('final_reason', 'reviewer', 'reviewed_at')):
                raise ValueError(f'{key}: нужен класс, обоснование, арбитр и дата')
            date.fromisoformat(item['reviewed_at'])
        else:
            continue
        gold[key] = LABELS[CLASSES.index(final)]
    return gold


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('first', type=Path)
    parser.add_argument('second', type=Path)
    parser.add_argument('--sample', type=Path, default=HERE / 'Вход_150_слепая_разметка.csv')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--arbitration', type=Path, help='Заполненный human_arbitration.csv')
    parser.add_argument('--predictions', type=Path, help='Зафиксированные ответы в формате agent-predictions-template.csv')
    args = parser.parse_args()
    if args.first.samefile(args.second):
        parser.error('Нужны разные файлы двух аннотаторов.')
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
    fields = ['claim_id', 'human1_label', 'human1_reason', 'human1_rule_code',
              'human2_label', 'human2_reason', 'human2_rule_code', 'review_status',
              'final_label', 'final_reason', 'reviewer', 'reviewed_at']
    decisions = indexed_csv(args.arbitration, fields, set(ids)) if args.arbitration else {}
    if args.arbitration and len(decisions) != len(ids):
        raise ValueError('В файле арбитража нужны все исходные строки.')
    gold = resolve(ids, a, b, decisions)
    stats.update(resolved=len(gold), pending_disputes=stats['pairs']-len(gold),
                 ready_for_scoring=stats['kappa_threshold_passed'] and len(gold)==len(ids))
    if args.predictions:
        if not stats['ready_for_scoring']:
            raise ValueError('Для оценки нужны 150 пар, каппа ≥ 0,60 и закрытые расхождения.')
        rows = indexed_csv(args.predictions, PREDICTION_FIELDS, set(ids))
        outcomes = prediction_outcomes(rows)
        if len(outcomes) != len(ids):
            raise ValueError('Не хватает предсказаний. Для воздержаний используйте open с основанием.')
        report = classification(gold, outcomes, ids)
        report['threshold_passed'] = report['macro_f1'] is not None and report['macro_f1'] >= .70
        stats['classification'] = report
    args.out.mkdir(parents=True, exist_ok=True)
    arbitration = args.out / 'human_arbitration.csv'
    file = args.out / 'human_agreement.json'
    if arbitration.exists() or file.exists():
        raise FileExistsError('Выберите новую папку для сохранения предыдущего расчёта.')
    file.write_text(json.dumps(stats, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    with arbitration.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream, delimiter=';')
        writer.writerow(fields)
        for k in ids:
            status = 'waiting_for_pair' if not (a[k][0] and b[k][0]) else (
                'agree' if a[k][0] == b[k][0] else 'disagree')
            writer.writerow([k, *a[k], *b[k], status,
                             *(decisions.get(k, {}).get(f, '') for f in fields[-4:])])
    print(json.dumps({k: v for k, v in stats.items() if k != 'matrix'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
