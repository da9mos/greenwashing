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

# Applied to the presentation only. Never remove an extracted record or infer a verdict.
REGISTER_VERSION = 'company-register-v4'
REGISTER_SECTION = '\n## Стандарт записи в реестр компании'
YEAR_REFERENCE = re.compile(
    r'\b(?:в|за|на|к|до|с|от)\s+((?:19|20)\d{2})\b|'
    r'\b((?:19|20)\d{2})(?=\s*(?:г\.|год\w*\b|[–—-]\d{4}))', re.I)
EVENT = re.compile(
    r'\b(?:авари(?:и|й|ю|я|ей|ях|ям|ями|йность|йности)\b(?![-–])|порыв|разлив|разлит|разлил|утечк|пожар(?:а|ов|ы|е|у|ом|ах)?\b|'
    r'инцидент|несчастн\w* случа|травм|пострада|погиб|гибел|смертельн|летальн|'
    r'штраф|санкци|предписан|нарушени|нарушен[оы]\b|ущерб|возмещени\w* вреда|'
    r'вред\w* окружающ|потер\w* (?:природного )?(?:газа|нефти|воды)|судебн\w* (?:дел|иск)|'
    r'надзорн\w* орган\w* .{0,45}провер|загрязнен\w* (?:зем|почв|вод))', re.I)
IMPACT = re.compile(r'выброс|сброс|загрязн|отход|водопотреб|водозабор|энергопотреб|'
                    r'рекультив|утилизац|переработк\w* отход|текучест|травматизм|LTIFR|TRIR', re.I)
CHANGE = re.compile(r'сниз|сниж|увелич|возрос|вырос|сокра|уменьш|превыс|рост\b|'
                    r'больше|меньше|достиг|не выполн|не достиг|[↑↓]', re.I)
EVENT_RESULT = re.compile(
    r'\b(?:не было|отсутств|не выяв|не зафикс|не произош|не зарегистр|не допущ|никто|ни одн|'
    r'произош|погиб(?:ли|ло|ла)?\b|пострада(?:л|ла|ли|ло)\b|выявлено|наложено|'
    r'выплачен|разлил|зафиксирова(?:н|но|ны|на)\b|зарегистрирова(?:н|но|ны|на)\b)', re.I)
DRILL = re.compile(r'\b(?:учени[яйеи]|тренировк|соревнован|страхован|учебн\w* тревог)', re.I)
SCENARIO = re.compile(
    r'\b(?:по сценарию|мо(?:жет|гут) (?:сократ|сниз|уменьш|предотврат)|позвол(?:ит|ят|я[ею]т|яющ)|'
    r'в случае реализации|могло бы|потенциал снижени)', re.I)
ACTIVITY = re.compile(
    r'\b(?:мероприяти\w* по (?:сокращени|снижени)|для (?:снижения|уменьшения) риска|'
    r'риск(?:ах|ов|и) (?:производственной безопасности|нарушения прав)|'
    r'заверени\w* с ограниченной уверенностью|инвестиц\w* на .{0,80}(?:сокращение|снижение))', re.I)


MEASURE = re.compile(
    r'(?:\d(?:[.,]\d+)?\s*(?:%|п\.\s*п\.|тыс\b|млрд\b|млн\b|тонн|[кмг]?т\b|'
    r'[кмг]?вт|[км]?м[³²32]?\b|га\b|руб|ед\.|чел|работник|сем[ьье]|объект|'
    r'установ|предприяти|станци|скважин|регион|населенн|населённ|раз[а]?\b)|'
    r'нулев\w* (?:уров|выброс|травматизм|смертност)|углеродн\w* нейтральност)', re.I)


# Outcomes other than incidents and percentage changes: governance controls,
# implemented social/environmental programmes and levels with explicit units.
GOVERNANCE = re.compile(
    r'антикоррупцион|противодействи\w* коррупци|делов\w* этик|кор\s?пора\s?тивн\w* этик|'
    r'информационн\w* политик|комплаенс|персональн\w* данн|информационн\w* безопасност|'
    r'кодекс\w* (?:поведения|поставщик)|политик\w* (?:в области|по качеств)|'
    r'комитет\w* по (?:аудиту|назначениям|вознаграждениям)|комитет\w* (?:при )?совет\w* директор|'
    r'независим\w* директор|совет\w* директор.{0,80}(?:комитет|устойчив\w* развити|цел[иья]м?)|'
    r'(?:прошло|проведено) \d+ заседан|общ\w* собрани\w* акционеров.{0,70}утвержден|'
    r'стратеги\w* (?:социально.)?устойчивого развити|стратегические ориентиры в области устойчивого развития')
SOCIAL = re.compile(
    r'охран\w* труда|безопасност\w* труда|текучест|ltifr|трудоустро|прошли обучение|производственн\w* травм|'
    r'(?:работник|сотрудник)\w* с инвалидност|социальн\w* (?:инфраструктур|стратеги|программ|поддержк)|'
    r'поддержк\w* (?:персонала|сотрудник|работник)|программ\w* (?:анонимной |добровольн\w* )?(?:медицин|социально)|'
    r'созда\w* (?:[\d ]+ )?рабоч\w* мест|привлекательн\w*.{0,30}работодател|молодежн\w* совет')
ENVIRONMENTAL = re.compile(
    r'\b(?:выброс|сброс|охват\w* 1 и 2\b|энергопотреб|водопотреб|водозабор|отход(?:ов|ы|ами)\b|'
    r'рекультив|утилизац|обезврежив|экологич\w* (?:производств|менеджмент|проект|программ)|'
    r'очистн\w* сооружен|сохран\w* биоразнообраз|возобновляем\w* источник|сточн\w* вод)')
PRACTICE = re.compile(
    r'\b(?:действу(?:ет|ют)|действовал|введен[аоы]? в действие|определя(?:ет|ют)|определены|созда(?:н|на|но|ны|ют|ет|л[аои]?)\b|'
    r'образован[ыоа]?\b|утвер(?:дил[аио]?|жден[аоы]?)\b|одобрил[аио]?\b|внедр(?:ил[аио]?|ен[аоы]?)\b|'
    r'сформирова(?:л[аио]?|н[аоы]?)\b|ввел[аио]? в эксплуатацию|введен[ыао]? в эксплуатацию|прошли обучение|'
    r'функционирует|проведено|прошло|задачей комитета|рассматривает и дает рекомендации|'
    r'осуществляется|осуществляют|базируется|продолж\w* реализац|реализу(?:ет|ется|ются)|'
    r'могут воспользоваться|трудятся|получил[аи]? статус|запустил|открыл|завершил|'
    r'продолж\w* трансформац|направлена на поддержку|систем\w* количественной оценки|выявлено)')
ISSUER = re.compile(r'\b(?:групп\w*|компани\w*|обществ\w*|пао|ао|ооо|предприяти\w*|мы|филиал\w*)\b')
CONTROL = re.compile(r'определен[ыа]|определя[ею]т|задачей комитета|рассматривает и дает|осуществляется|базируется|'
                     r'работодател|получил\w* статус|утвердил|одобрил|создан|проведено|прошло')
ACTUAL = re.compile(r'\b(?:составил[аои]?|достиг(?:ла|ли|ло)?|зафиксировано|произведено|образовано|'
                    r'утилизировано|переработано|направлено|израсходовано|прошли обучение|снизил[аи]?(?:сь|ся)?)\b')
TARGET = re.compile(r'не (?:более|менее|выше|ниже|превысит)|снизить|сократить|сокращение|снижение|'
                    r'довести до|увеличить|достичь|обязуется|поддерживать|обеспечить|целев\w* значени')
PERIOD = re.compile(r'\b(?:отчетн\w* (?:году|год|период)|действу(?:ет|ют)\b|сравнен\w* с|к уровню|базов\w* год|ежегодно)')


def current_disclosure(quote, year):
    """Extra extraction for the live workflow. These are candidates, not verdicts."""
    if len(quote) < 32:
        return None
    text = quote.lower().replace('ё', 'е')
    years = re.findall(r'\b(?:19|20)\d\d\b', text)
    if re.search(r'\b(?:о|об|для|по|при|из|на|в|к|с|и|или|включая|включая в себя)$', text):
        return None
    if years and max(map(int, years)) < int(year) and not PERIOD.search(text):
        return None
    target = (TARGET.search(text) and MEASURE.search(text)
              and ('ежегодно' in text or any(int(y) >= int(year) for y in years))
              and not re.search(r'\b(?:факт|достигнут|выполнен|составил|произошл)', text))
    practice = PRACTICE.search(text)
    measured = ACTUAL.search(text) and MEASURE.search(text)
    if not (target or practice or measured):
        return None
    if SOCIAL.search(text):
        if not (target or measured or ISSUER.search(text) or str(year) in text or CONTROL.search(text)):
            return None
        topic = 'S'
    elif GOVERNANCE.search(text):
        topic = 'G'
        if not (target or (practice and (ISSUER.search(text) or CONTROL.search(text)))):
            return None
    elif ENVIRONMENTAL.search(text):
        topic = 'E'
        if not (target or measured or (practice and (ISSUER.search(text) or str(year) in text) and
                re.search('запустил|открыл|завершил|очистн|внедр|количественной оценки|трансформац', text))):
            return None
    else:
        return None
    if (SCENARIO.search(text) or DRILL.search(text) or ACTIVITY.search(text)
            or re.search(r'\b(?:сценари|прогнозир|предполагаетс|составил[иао]? бы\b)', text)):
        return None
    return topic + ('T' if target else 'R')


def register_decision(claim, report_year):
    """Reproducible priority, separate from fact-check status and source coverage."""
    statement = claim['statement']
    event_text = re.sub(r'(?:без(?: уч[её]та)?|за исключением|исключая)\s+штраф\w*', '', statement, flags=re.I)
    years = sorted({int(a or b) for a,b in YEAR_REFERENCE.findall(statement)}
                   | {int(y) for y in re.findall(r'\b(?:19|20)\d{2}\s*[–—-]\s*((?:19|20)\d{2})\b', statement)})
    measured = re.search(r'\d', re.sub(r'\b(?:19|20)\d{2}\b|[мm][23]\b', '', statement))
    action, reason = 'review', None
    if claim.get('repeat_of'):
        action, reason = 'archive', 'exact_repeat'
    elif claim['type'] == 'обязательство':
        if years and measured and MEASURE.search(statement) and not SCENARIO.search(statement):
            reason = 'commitment'
        else:
            action, reason = 'archive', 'no_measurable_target'
    elif years and max(years) < int(report_year):
        action, reason = 'archive', 'prior_period'
    elif SCENARIO.search(statement) or ACTIVITY.search(statement):
        action, reason = 'archive', 'activity_or_scenario'
    elif EVENT.search(event_text) and (EVENT_RESULT.search(statement) or
                                      (measured and not DRILL.search(statement))):
        reason = 'incident_or_consequence'
    elif IMPACT.search(statement) and CHANGE.search(statement) and measured and MEASURE.search(statement):
        reason = 'impact_change'
    else:
        action, reason = 'archive', 'other_disclosure'
    # Legacy exports keep their exact selection. A new run opts in on the
    # claim itself, so rebuilding the workbook from disk makes the same choice.
    if action == 'archive' and not claim.get('repeat_of') and (claim.get('review') or {}).get('extended'):
        table = claim.get('table')
        if (table and table.get('statement') == statement and table.get('metric') and table.get('unit')
                and table.get('columns', {}).get(str(report_year)) is not None):
            action, reason = 'review', 'verified_table'
        elif reason in ('other_disclosure', 'prior_period', 'no_measurable_target'):
            tag = current_disclosure(statement, report_year)
            if tag and (claim['type'] == 'результат' or (claim['type'] == 'обязательство' and tag[1] == 'T')):
                action, reason = 'review', 'reported_disclosure' if tag[1] == 'R' else 'recurring_target'
    return {'version': REGISTER_VERSION, 'action': action, 'basis': reason, 'years': years}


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
