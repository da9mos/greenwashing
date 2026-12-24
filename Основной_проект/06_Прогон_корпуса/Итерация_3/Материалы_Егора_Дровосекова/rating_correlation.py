"""Проверка связи индекса и рейтингов по одноимённым агентствам и годам."""
import argparse
import csv
import importlib.util
import json
from pathlib import Path


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream, delimiter=';'))


def load_scorecard(path):
    spec = importlib.util.spec_from_file_location('project_scorecard', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('summary', type=Path)
    parser.add_argument('ratings', type=Path)
    parser.add_argument('scorecard_module', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    module = load_scorecard(args.scorecard_module)
    cards = []
    for row in read_csv(args.summary):
        company = row.get('company_id') or row.get('Компания')
        raw = row.get('index_score') if 'index_score' in row else row.get('Индекс')
        if not company:
            raise ValueError('Не указан company_id')
        cards.append({'company_id': company, 'index_score': float(raw) if raw else None})
    if len({r['company_id'] for r in cards}) != len(cards):
        raise ValueError('Повтор компании в индексе')
    ratings = read_csv(args.ratings)
    keys = [(r['company_id'], r['agency'], r['year']) for r in ratings]
    if len(set(keys)) != len(keys):
        raise ValueError('Неоднозначная оценка компании одного агентства за год')
    results = [module.validate_index_against_ratings(cards, ratings, agency=agency, year=year)
               for agency in ('АКРА', 'Эксперт РА', 'RAEX') for year in (2023, 2024, 2025)]
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['agency', 'year', 'n', 'spearman', 'kendall_tau_b', 'status'], delimiter=';')
        writer.writeheader()
        for result in results:
            row = {k: result[k] for k in ('agency', 'year', 'n', 'spearman', 'kendall_tau_b')}
            row['status'] = 'diagnostic' if row['spearman'] is not None else 'insufficient_or_constant'
            writer.writerow(row)
    args.output.with_suffix('.json').write_text(json.dumps(results, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(args.output)


if __name__ == '__main__':
    main()
