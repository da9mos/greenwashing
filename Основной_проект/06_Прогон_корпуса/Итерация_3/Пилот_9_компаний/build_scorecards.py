"""Сборка карточек 9 компаний из таблиц пакета. Без вызовов моделей и сети.

Запуск из корня клона репозитория:
python -X utf8 "Основной_проект/06_Прогон_корпуса/Итерация_3/Пилот_9_компаний/build_scorecards.py"
"""
import csv
import json
import pathlib
import sys
from collections import Counter

HERE = pathlib.Path(__file__).resolve().parent
PROJECT = HERE.parents[2]
CORPUS = PROJECT / '06_Прогон_корпуса'
sys.path.insert(0, str(CORPUS))

import iteration3_bridge as bridge
import iteration3_scorecard as sc
from iteration3_scope import PILOT_COMPANIES

NIKITA = (PROJECT / '05_Дополнительные_материалы' / 'Работы_Никиты_2026-11-15' / '03_итерация_3_пайплайн'
          / 'outputs' / 'review_v3' / 'workbook_input.json')
ARCHIVE = HERE / 'Архивные_заявления_9_компаний.csv'
WEB_FACTCHECKS = HERE / 'web_factchecks_48.csv'

WEB_VERDICT_TO_RAW = {
    'supported': 'true',
    'contradicted': 'false',
    'partial': 'partial',
    'insufficient_evidence': 'insufficient_evidence',
    'not_verifiable': 'insufficient_evidence',
    'not_due': 'not_due',
}


def load_web_factchecks():
    if not WEB_FACTCHECKS.exists():
        return {}
    result = {}
    for r in read_csv(WEB_FACTCHECKS):
        cid = (r.get('claim_id') or '').strip()
        raw_status = WEB_VERDICT_TO_RAW.get((r.get('verdict') or '').strip().lower())
        if not cid or not raw_status:
            continue
        url = (r.get('evidence_url') or '').strip() or (r.get('report_id') or '').strip()
        locator = (r.get('locator') or '').strip() or f"p{(r.get('page') or '').strip()}"
        result[cid] = {
            'verdict': raw_status,
            'reason': (r.get('reason') or '').strip(),
            'evidence': [{'source': url, 'locator': locator}],
            'review_level': (r.get('checker') or 'web_priority_check').strip(),
        }
    return result


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f, delimiter=';'))


def write_csv(path, rows, fields):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, delimiter=';')
        w.writeheader()
        w.writerows(rows)


def load_claims():
    claims, seen = [], set()
    for r in read_csv(ARCHIVE):
        seen.add(r['claim_id'])
        claims.append({'id': r['claim_id'], 'company_id': r['company_id'], 'report_id': r['report_id'],
                       'page': int(float(r['page'] or 1)), 'statement': r['text'], 'type': r['type'],
                       'block': r['esg_block'],
                       'quantitative': str(r.get('has_number', '')).strip().lower() in ('true', '1', 'да', 'yes')})
    wb = json.loads(NIKITA.read_text(encoding='utf-8'))
    sheet = next(s for s in wb['sheets'] if s['name'] == 'Заявления')
    for raw in sheet['rows']:
        r = dict(zip(sheet['headers'], raw))
        cid, comp = str(r.get('Заявление ID', '')).strip(), str(r.get('Компания', '')).strip()
        if comp in PILOT_COMPANIES and cid and cid not in seen:
            seen.add(cid)
            page = str(r.get('Страница', '1') or '1').split(',')[0].strip()
            claims.append({'id': cid, 'company_id': comp, 'report_id': str(r.get('Отчёт', '')).strip(),
                           'page': int(float(page)) if page.replace('.', '', 1).isdigit() else 1,
                           'statement': str(r.get('Точная цитата', '')).strip(),
                           'type': str(r.get('Тип', 'обязательство')).strip().lower(),
                           'block': str(r.get('Блок', 'E')).strip(), 'quantitative': True})
    return claims


def main():
    facts_path, links_path, dyn_path = HERE / 'external_facts.csv', HERE / 'claim_fact_links.csv', HERE / 'dynamics.csv'
    claims = load_claims()
    facts = bridge.load_external_facts(facts_path)
    links = bridge.load_claim_fact_links(links_path)
    dynamics = bridge.load_dynamics_verdicts(dyn_path)
    web_factchecks = load_web_factchecks()
    preds, stats = bridge.evaluate_claims_batch(
        claims, external_facts=facts, claim_links=links, dynamics=dynamics, web_factchecks=web_factchecks
    )
    company_of = {c['id']: c['company_id'] for c in claims}
    for p in preds:
        p['company_id'] = company_of[p['claim_id']]
    (HERE / 'predictions.json').write_text(json.dumps({'summary': stats, 'predictions': preds},
                                                      ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    fact_rows, dyn_rows = read_csv(facts_path), read_csv(dyn_path)
    assurance, ratings = sc.load_assurance(HERE / 'assurance.csv'), sc.load_ratings(HERE / 'ratings.csv')

    cards, table = {}, []
    for comp in PILOT_COMPANIES:
        card = sc.compute_company_scorecard(comp, predictions=preds, dynamics_rows=dyn_rows,
                                            external_facts=fact_rows, assurance_rows=assurance,
                                            rating_rows=ratings)
        cards[comp] = card
        c, cmp_ = card['coverage'], card['components']
        at = card['assurance_trend']
        ev = card['external_validation']
        fmt = lambda k: '' if cmp_[k]['value'] is None else f"{cmp_[k]['numerator']}/{cmp_[k]['denominator']}"
        table.append({
            'Компания': comp,
            'Заявлений в пилоте': c['total_claims'],
            'Подтверждено': c['supported'], 'Противоречит': c['contradicted'], 'Декларации': c['declarative'],
            'Открыто': c['open_claims'],
            'Цели: выполнено': sum(1 for r in dyn_rows if r['company_id'] == comp and r['status'] == 'achieved'),
            'Цели: не выполнено': sum(1 for r in dyn_rows if r['company_id'] == comp and r['status'] == 'missed'),
            'Цели: открыто': sum(1 for r in dyn_rows if r['company_id'] == comp and r['status'] in ('open', 'not_due')),
            'Доля противоречий': fmt('contradiction_rate'), 'Доля деклараций': fmt('declaration_rate'),
            'Доля невыполненных целей': fmt('missed_goals_rate'),
            'Внешние факты (число из 5)': fmt('external_facts_pressure'),
            'Флаг заверения (0-1)': '' if cmp_['disclosure_and_assurance_flag']['value'] is None
            else cmp_['disclosure_and_assurance_flag']['value'],
            'Заверение профессиональное': at['professional']['signal'] + (' регресс' if at['professional']['regress'] else ''),
            'Заверение общественное': at['public']['signal'] + (' регресс' if at['public']['regress'] else ''),
            'Тренд внешних рейтингов (вне индекса)': ev['external_rating_signal'] + (' (агентства расходятся)' if ev['conflicting_agencies'] else ''),
            'Индекс': '' if card['index_score'] is None else round(card['index_score'], 3),
            'Статус индекса': 'рассчитан' if card['index_score'] is not None else 'не хватает проверенных заявлений',
        })
    write_csv(HERE / 'Сводка_9_компаний.csv', table, list(table[0].keys()))
    (HERE / 'scorecards.json').write_text(json.dumps(cards, ensure_ascii=False, indent=2, default=str) + '\n',
                                          encoding='utf-8')

    # Спирмен и Кендалл: только справочно, внутри одного агентства, на срезе 2023 (RAEX есть у всех девяти)
    corr = {}
    for agency, year in (('RAEX', 2023),):
        try:
            corr[f'{agency}-{year}'] = sc.validate_index_against_ratings(
                list(cards.values()), ratings, agency=agency, year=year)
        except Exception as exc:
            corr[f'{agency}-{year}'] = f'{type(exc).__name__}: {exc}'
    (HERE / 'rating_validation.json').write_text(json.dumps(corr, ensure_ascii=False, indent=2, default=str) + '\n',
                                                 encoding='utf-8')
    print(json.dumps(stats, ensure_ascii=False))
    for row in table:
        print(row['Компания'], row['Заявлений в пилоте'], row['Подтверждено'], row['Противоречит'], row['Декларации'],
              '| цели', row['Цели: выполнено'], row['Цели: не выполнено'], '| индекс:', row['Индекс'] or '-')
    print('rating validation:', json.dumps(corr, ensure_ascii=False, default=str))


if __name__ == '__main__':
    main()
