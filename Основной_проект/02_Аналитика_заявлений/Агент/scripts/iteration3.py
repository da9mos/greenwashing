"""Selection contract and annual comparison for the iteration 3 ESG pilot."""
from __future__ import annotations

import argparse
import json
import math
import operator
import re
from decimal import Decimal
from pathlib import Path

from esg_agent_v3 import evidence_supports

PROFILE = 'iteration3-v3'
SUPPORTED_PROFILES = ('iteration3-v2', PROFILE)
BASES = {'indicator', 'target', 'practice', 'incident', 'assurance'}
EXCLUSIONS = {
    'X6': {'description': 'Позиция или намерение без проверяемой практики, показателя, результата или обязательства'},
    'X7': {'description': 'Разовое малозначимое мероприятие либо деталь без существенного ESG-воздействия'},
    'X8': {'description': 'Повтор того же факта без новых данных либо методический контекст без самостоятельного заявления'},
}
YEARS = (2023, 2024, 2025)
OPERATORS = {'<': operator.lt, '<=': operator.le, '>': operator.gt, '>=': operator.ge, '==': operator.eq}
ASSURANCE = {'yes': (1, '+'), 'no': (0, '-'), 'unknown': (None, 'Открыто')}
THRESHOLD = re.compile(r'[+\-−]?(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:[.,]\d+)?')


def check_target(claim, target, require):
    cid = claim['id']
    require(isinstance(target, dict), f'{cid}: у цели нет структурированных условий')
    threshold = claim['value']
    require(THRESHOLD.fullmatch(threshold), f'{cid}: порог цели должен быть одним числом')
    require(target.get('operator') in tuple(OPERATORS), f'{cid}: неизвестный оператор цели')
    require(target.get('reference') in ('absolute', 'relative'), f'{cid}: неизвестная база порога')
    periods = [item['quote'] for item in claim['evidence'] if item['role'] == 'period']
    deadline = target.get('deadline')
    require(isinstance(deadline, str) and deadline.strip()
            and any(evidence_supports('period', deadline, quote) for quote in periods),
            f'{cid}: срок цели должен подтверждаться фрагментом period')
    year = target.get('baseline_year')
    require(year is None or (
        target['reference'] == 'relative' and type(year) is int and 1900 <= year <= 9999
        and any(evidence_supports('period', str(year), quote) for quote in periods)
    ), f'{cid}: базовый год должен подтверждаться отдельным фрагментом period')


def check_assurance(claim, assurance, require):
    cid = claim['id']
    require(claim['block'] == 'G', f'{cid}: заверение отчётности относится к G')
    require(isinstance(assurance, dict), f'{cid}: нет структурированных данных о заверении')
    require(assurance.get('kind') in ('professional', 'public'),
            f'{cid}: неизвестный вид заверения')
    require(assurance.get('status') in ('yes', 'no'),
            f'{cid}: нужно явное сообщение о наличии или отсутствии заверения')
    period = assurance.get('period')
    require(period is None or (
        isinstance(period, str) and period.strip()
        and any(evidence_supports('period', period, item['quote'])
                for item in claim['evidence'] if item['role'] in ('period', 'statement'))
    ), f'{cid}: период заверения должен подтверждаться цитатой')


def check_claim(claim, require):
    cid = claim['id']
    selection = claim['decision'].get('iteration3')
    require(isinstance(selection, dict), f'{cid}: нет обоснования отбора для итерации 3')
    basis = selection.get('basis')
    require(isinstance(basis, str) and basis in BASES, f'{cid}: неизвестное основание отбора')
    reason = selection.get('reason')
    require(isinstance(reason, str) and reason.strip(), f'{cid}: нет причины отбора')
    if claim['type'] == 'декларация':
        require(basis in ('practice', 'incident', 'assurance'), f'{cid}: у декларации нет проверяемого основания')
    if basis in ('indicator', 'target'):
        require(claim['quantitative'] and claim['value'].strip(), f'{cid}: количественное основание без числовой опоры')
    if basis == 'target':
        require(claim['type'] == 'обязательство', f'{cid}: цель должна быть обязательством')
        check_target(claim, selection.get('target'), require)
    else:
        require('target' not in selection, f'{cid}: условия цели допустимы только для target')
    if basis == 'assurance':
        check_assurance(claim, selection.get('assurance'), require)
    else:
        require('assurance' not in selection, f'{cid}: детали заверения допустимы только для assurance')


def sourced_value(observation):
    if observation is None:
        return None
    value = observation['value']
    if type(value) not in (int, float) or not math.isfinite(value) or not observation['source'].strip():
        raise ValueError('Годовому значению нужны число и источник')
    return value


def metric_comparison(series):
    direction = series['better']
    if direction not in ('lower', 'higher', 'context'):
        raise ValueError('Неизвестное направление показателя')
    observations = [series['values'].get(str(year)) for year in YEARS]
    values = [sourced_value(item) for item in observations]
    changes = []
    for previous, current, left, right in zip(observations, observations[1:], values, values[1:]):
        if left is None or right is None:
            changes.append({'delta': None, 'signal': 'Нет данных'})
        elif previous['basis'] != current['basis'] or not current['basis'].strip():
            changes.append({'delta': None, 'signal': 'Несопоставимо'})
        else:
            raw_delta = right - left
            delta = round(raw_delta, 10) or raw_delta
            signal = 'Без изменений'
            if left != right:
                signal = 'Нужен контекст' if direction == 'context' else ('+' if (right > left) == (direction == 'higher') else '-')
            changes.append({'delta': delta, 'signal': signal})
    return {'values': values, 'changes': changes, 'observations': dict(zip(map(str, YEARS), observations))}


def goal_result(goal, series, as_of_year):
    deadline = goal['deadline']
    if deadline > as_of_year:
        return 'Срок не наступил'
    threshold = goal.get('threshold')
    if series is None or threshold is None:
        return 'Исполнение не установлено'
    if type(threshold) not in (int, float) or not math.isfinite(threshold):
        raise ValueError('Порог цели должен быть конечным числом')
    actual = series['values'].get(str(deadline))
    value = sourced_value(actual)
    basis = goal.get('basis')
    if value is None or not basis or actual['basis'] != basis:
        return 'Исполнение не установлено'
    reference = goal.get('reference', 'absolute')
    if reference == 'relative':
        baseline_year = goal.get('baseline_year')
        if goal.get('unit') != '%' or type(baseline_year) is not int or not 1900 <= baseline_year < deadline:
            return 'Исполнение не установлено'
        baseline = series['values'].get(str(baseline_year))
        baseline_value = sourced_value(baseline)
        if baseline_value is None or baseline_value <= 0 or baseline['basis'] != basis:
            return 'Исполнение не установлено'
        # Compare (actual - baseline) * 100 / baseline with the percent threshold without dividing.
        base = Decimal(str(baseline_value))
        value = (Decimal(str(value)) - base) * 100
        threshold = Decimal(str(threshold)) * base
    elif reference != 'absolute':
        raise ValueError('Неизвестная база порога цели')
    return 'Достигнута' if OPERATORS[goal['operator']](value, threshold) else 'Не достигнута'


def assurance_comparison(series):
    levels, signals = [], []
    for year in YEARS:
        item = series.get(str(year), {'status': 'unknown'})
        level, signal = ASSURANCE[item['status']]
        if level is not None and not item.get('source', '').strip():
            raise ValueError('Подтверждённому статусу заверения нужен источник')
        levels.append(level)
        signals.append(signal)
    changes = []
    for previous, current in zip(levels, levels[1:]):
        if previous is None or current is None:
            changes.append('Не установлено')
        else:
            changes.append({1: 'Появилось', 0: 'Без изменений', -1: 'Прекратилось'}[current - previous])
    return {'signals': signals, 'changes': changes, 'observations': series}


def compare(payload):
    series = {row['id']: row for row in payload['metrics']}
    if len(series) != len(payload['metrics']):
        raise ValueError('Повтор ID показателя')
    return {
        'metrics': {key: metric_comparison(row) for key, row in series.items()},
        'goals': {goal['id']: goal_result(goal, series[goal['metric']] if goal.get('metric') else None,
                                         payload['as_of_year']) for goal in payload['goals']},
        'assurance': {kind: assurance_comparison(row) for kind, row in payload['assurance'].items()},
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = compare(json.loads(args.input.read_text(encoding='utf-8-sig')))
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
