"""Compare literal disclosures from the current run, never previous verdicts."""

import re
import unicodedata
from collections import defaultdict
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from urllib.parse import urldefrag

VALUE = r'\d+(?:[.,]\d+)?'
UNIT = r'(?:%|(?:тыс\. |млн |млрд )?(?:т|тонн[аы]?|м³|м3|квт|гдж|руб\.?|человек|га|кг))'
DEADLINE = re.compile(r'\b(?:к|до|в|на) (20\d\d) (?:год(?:у|а)?|г\.)')
BASE = re.compile(
    r'(?:по сравнению с |от |к (?=уровн|базов)|относительно )(?:базов\w* )?(?:уровн\w* )?((?:19|20)\d\d) год'
)
REVISED = re.compile(
    r'пересчит|пересчет|уточнен|изменен\w* (?:баз|метод|периметр)|скорректир|'
    r'изменил\w* (?:порядок|метод|границ)|приобретен\w* актив'
)
CONSTRAINT = re.compile(
    r'\b(?:около|примерно|прогноз\w*|планир\w*|ожида\w*|оценочно|почти|'
    r'прежн\w*|за исключением|без учета|предварительно|возможно|вероятно)\b'
)
# An absolute level, not a relative change. Require the whole statement, one
# reporting period, an explicitly named issuer and exactly one observation.
LEVEL = re.compile(
    r'(?:в|за|к) (?P<year>20\d\d) (?:год[ау]?|г\.) (?P<label>[^\d.,;!?%]{4,120}?) '
    r'(?P<verb>составил[оаи]?|составит|составят|достиг(?:ла|ли|ло)?|будет|долж\w+ (?:составить|быть)|—|-) '
    r'(?:(?P<op>не менее|не ниже|не более|не выше|>=|<=|≥|≤) *)?'
    rf'(?P<value>{VALUE}) *(?P<unit>{UNIT})\.?'
)
# These names are indicators, not issuer aliases. A narrower scope or another
# denominator must never be inferred from the report title.
METRICS = (
    ('Доля поставщиков с ESG-оценкой по стоимости закупок', r'esg[- ]оцен\w*.{0,52}поставщик'),
    ('Выбросы диоксида серы', r'выброс\w* диоксида серы'),
    ('Выбросы оксидов азота', r'выброс\w* оксидов азота'),
    ('Выбросы оксида углерода', r'выброс\w* оксида углерода'),
    (
        'Сверхнормативный сброс загрязняющих веществ',
        r'сбро\w*.{0,45}загрязняющих веществ.{0,55}норматив\w* допустимых сбросов',
    ),
    ('Валовые выбросы загрязняющих веществ', r'валов\w+ выброс\w+ загрязняющих веществ'),
    ('Отходы I класса опасности', r'отход\w* [i1] класса опасности'),
    ('Удельное потребление воды', r'удельн\w+ (?:водопотреблени\w+|потреблени\w+ воды)'),
    ('Текучесть кадров', r'текучест\w* (?:кадров|персонала)'),
    ('Частота травм с потерей рабочего времени', r'\bltifr\b'),
    ('Доля рециклинга отходов', r'дол\w+ рециклинга отходов'),
    ('Удельные выбросы парниковых газов', r'удельн\w+ выброс\w+ парниковых газов'),
    ('Удовлетворённость сотрудников', r'удовлетворенност\w* (?:работников|сотрудников)'),
    ('Смертельный травматизм', r'смертельного травматизма|смертельный травматизм'),
)
PATTERNS = [(key, re.compile(expr)) for key, expr in METRICS]
PCT = re.compile(rf'(?<![\d.,])({VALUE})\s*%(?!\d)')
LESS = {'не более', 'не выше', '<=', '≤'}
MORE = {'не менее', 'не ниже', '>=', '≥'}


def norm(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().replace('ё', 'е').split())


def number(value):
    return Decimal(value.replace(',', '.'))


def matches(row, other, metric, unit, boundary, first, second, op, period, *, note='', **details):
    """Only fully aligned numeric records can influence a verdict."""
    goal = row['type'] == 'обязательство'
    if note:
        relation = 'context'
    else:
        a, b = number(first), number(second)
        ok = {'=': b == a, '>=': b >= a, '<=': b <= a}[op]
        relation = 'supports' if ok else 'contradicts'
        status = (
            ('Порог достигнут' if ok else 'Значение вне порога, нужна сверка')
            if goal
            else ('Значения совпадают' if ok else 'Значения расходятся, проверьте пересчёты')
        )
        note = (
            f'{status}. {metric}, {boundary}, {period} год. '
            f'В исходном отчёте {op} {first} {unit}, во втором отчёте {second} {unit}.'
        )
    return dict(
        relation=relation,
        period=period,
        report_year=other['year'],
        metric=metric,
        unit=unit,
        boundary=boundary,
        first=first,
        second=second,
        operator=op,
        goal=goal,
        explanation=note,
        **details,
    )


def level(row, text):
    match = LEVEL.fullmatch(text)
    if not match or REVISED.search(text) or CONSTRAINT.search(text):
        return
    label = match['label']
    issuer = norm(row['company'])
    # Do not collapse a group, its subsidiaries, or different legal forms.
    entity = re.search(
        r'(?<!\w)(?:(?:пао|мкпао|оао|ао|ооо|групп[аы]) )?[«"]?' + re.escape(issuer) + r'[»"]?(?!\w)', label
    )
    if not entity or re.search(
        r'\b(?:не|ни|или|и|более|менее|изменени\w*|рост\w*|снижени\w*|'
        r'цель|план|сокращени\w*|только|проект\w*)\b',
        label,
    ):
        return
    metric = (label[: entity.start()] + label[entity.end() :]).strip()
    if not re.search('[а-яa-z]{4}', metric):
        return
    goal = row['type'] == 'обязательство'
    if goal != bool(match['op']) or goal != match['verb'].startswith(('будет', 'долж', 'составит', 'составят')):
        return
    return (int(match['year']), metric, entity[0], match['unit'], match['value'], match['op'])


def compare_levels(row, other, a, b):
    year, metric, boundary, unit, first, sign = a
    if a[1:4] != b[1:4] or year != b[0] or b[-1]:
        return
    # A later annual report paraphrasing a past observation is not a
    # comparative record. Restatements require the coordinate-checked tables.
    if not sign or not row['year'] < year == other['year'] < date.today().year:
        return
    op = '<=' if sign in LESS else '>=' if sign in MORE else '='
    return matches(row, other, metric, unit, boundary, first, b[4], op, year)


def measure(text):
    keys = [title for title, pattern in PATTERNS if pattern.search(text)]
    return keys[0] if len(keys) == 1 else None


def supplier_share(row, other, a, b, due, metric):
    """Check the purchasing-cost denominator in both reports. Headcount is different."""
    if 'поставщиков' not in metric:
        return
    issuer = r'[«"]?' + re.escape(norm(row['company'])) + r'[»"]?'
    denominator = r'по (?:доле от стоимости|стоимости|сумме) закупок'
    share = rf'esg-оценк[уи] (?:не менее |более )?({VALUE})\s*% поставщиков {denominator}'
    # A historical progress figure is explicitly separate from the target.
    goal = re.fullmatch(
        issuer + r' (?:ставит перед собой цель|планирует|намерен[ао]?) '
        rf'к {due} году провести {share}\.?'
        rf'(?: в отчетном периоде удалось достичь показателя в {VALUE}\s*%\.)?',
        a,
    )
    if not goal or 'более ' in a:
        return
    result = re.fullmatch(
        rf'в {due} году {issuer} достиг(?:ла|ло)? (?:поставленной ранее )?цели '
        rf'по проведению {share}\. по итогам отчетного года показатель составил '
        rf'({VALUE})\s*%\.?',
        b,
    )
    if not result or number(goal[1]) != number(result[1]):
        return
    if not 0 < number(goal[1]) <= number(result[2]) <= 100:
        return
    if 'более ' in b and number(goal[1]) == number(result[2]):
        return
    return matches(
        row, other, metric, '%', row['company'] + ', доля в стоимости закупок', goal[1], result[2], '>=', due
    )


# Grammatically specific forms of the same environmental quantities. Do not
# collapse gross/intensity, different gases, or reductions and final levels.
POLLUTANT = r'(?:диоксида серы|оксидов азота|оксида углерода|загрязняющих веществ)'
CUT_GOAL = re.compile(
    r'(?:(?:в рамках esg-стратегии )?в компании установлена цель [—–-] |компания планирует )'
    r'к (?P<year>20\d\d) году (?:снизить|сократить) (?P<qual>валовые )?выбросы '
    rf'(?P<substance>{POLLUTANT})(?P<chem> \(so2\))?(?: в атмосферу)? '
    rf'(?:(?P<sign>не менее чем на |на не менее )|на )(?P<value>{VALUE})\s*% '
    r'(?:по сравнению с (?:базовым )?|к уровню )(?P<base>20\d\d) год(?:ом|а)\.?'
)


def emission_cut(row, other, a, b, due, metric):
    """Require the same pollutant, scope, base year, direction and a measured result."""
    goal = CUT_GOAL.fullmatch(a)
    if not goal or int(goal['year']) != due:
        return
    base, target = int(goal['base']), goal['value']
    if base >= row['year'] or not 0 < number(target) <= 100:
        return
    if goal['chem'] and goal['substance'] != 'диоксида серы':
        return
    substance = goal['substance']
    if substance == 'диоксида серы':
        substance += r'(?: \(so2\))?'
    observed = ('валовые ' if goal['qual'] else '') + 'выбросы ' + substance
    previous = ('валовых ' if goal['qual'] else '') + 'выбросов ' + substance
    direct = re.fullmatch(
        rf'(?:по итогам {due} года|в {due} году) компания (?:снизила|сократила) {observed}'
        rf'(?: в атмосферу)? на ({VALUE})\s*% (?:к уровню |по сравнению с (?:базовым )?)'
        rf'{base} год(?:а|ом)\.?',
        b,
    )
    if direct:
        # Without an explicit bound, "снизить на X%" need not mean "не менее".
        if not goal['sign']:
            return
        actual = direct[1]
    else:
        result = re.fullmatch(
            r'компания (?:зафиксировала|подтвердила) (?:выполнение и )?перевыполнение цели '
            rf'по (?:снижению|сокращению) {previous} на ({VALUE})\s*% к уровню {base} года'
            rf'(?:, установленной в esg-стратегии)?\. по итогам (?:отчетного|{due}) года выбросы '
            rf'(?:сокращены|снижены) на ({VALUE})\s*%\.?',
            b,
        )
        if not result or number(target) != number(result[1]) or number(result[2]) <= number(target):
            return
        actual = result[2]
    if not 0 <= number(actual) <= 100:
        return
    return matches(
        row,
        other,
        'Снижение ' + ('валовых ' if goal['qual'] else '') + 'выбросов ' + goal['substance'],
        '%',
        f'{row["company"]}, к уровню {base} года',
        target,
        actual,
        '>=',
        due,
        baseline=base,
    )


def context(row, other, metric, a, b, due, page):
    """Keep non-equivalent or incomplete observations visible without credit."""
    unit = 'коэффициент' if 'ltifr' in a else '%'
    if unit == '%':
        original = PCT.findall(a)
        later = PCT.findall(b)
        if 'текучесть кадров' in b:
            later = re.findall(rf'({VALUE})\s*% текучесть кадров', b)
    else:
        original = re.findall(r'\bдо (0[.,]\d+)', a)
        later = re.findall(r'\bдо (0[.,]\d+)', b)
    if not original or not later:
        return
    base_a, base_b = BASE.search(a), BASE.search(b)
    prefix = f'{metric}. Исходный срок — {due} год.'
    if other['type'] == 'обязательство':
        # A coincident percentage from a different baseline or scope cannot
        # demonstrate that an earlier target was formally rescheduled.
        next_due = DEADLINE.findall(b)
        if len(next_due) != 1 or other['year'] > due:
            return
        if base_a and base_b and base_a[1] != base_b[1]:
            note = f'В другом плане база {base_b[1]} года вместо {base_a[1]} года. Прямое сравнение невозможно.'
        elif int(next_due[0]) != due and number(original[0]) == number(later[0]):
            note = f'В другом плане указан {next_due[0]} год. По дате нового плана нельзя судить о выполнении исходной цели.'
        else:
            return
    elif other['year'] != due:
        return
    elif base_a and base_b and base_a[1] != base_b[1]:
        note = f'Годы базы различаются ({base_a[1]} и {base_b[1]}).'
    elif REVISED.search(b) or (
        page and any(REVISED.search(norm(line)) and measure(norm(line)) == metric for line in page)
    ):
        note = 'В отчёте указана корректировка расчёта. Сопоставимость ряда не доказана.'
    elif metric == 'Текучесть кадров' and 'ежегодн' in a and 'текучесть кадров' in b and len(later) == 1:
        note = f'Указано {later[0]} %. Для проверки ежегодного снижения нужен весь ряд.'
    elif 'достиг' in b and 'цел' in b and base_a and base_b and number(original[0]) == number(later[0]):
        note = 'Компания заявляет о достижении цели. Проверьте фактическое значение, охват и год результата.'
    elif base_a and base_b and 'составил' in b:
        note = f'Результат сопоставлен с {base_b[1]} годом. Нужна проверка периметра и единиц.'
    else:
        return
    return matches(
        row,
        other,
        metric,
        unit,
        row['company'],
        original[0],
        later[-1],
        None,
        [row['year'], other['year']],
        note=f'{prefix} {note}',
    )


ANNUAL = re.compile(rf'(?<![\d,.])({VALUE}(?: \d{{3}})*)\s*({UNIT})(?!\w)')
PERIOD = re.compile(r'\b(?:в|за) (20\d\d) (?:году?\b|г\.)')


def annual(text, year):
    """Same sentence structure with a new reporting period is a series, not evidence."""
    date = PERIOD.search(text)
    if not date or int(date[1]) != year or REVISED.search(text) or CONSTRAINT.search(text):
        return
    amount = ANNUAL.search(text, date.end())
    if not amount or amount.start() - date.end() > 125 or re.search(r'\d', text[date.end() : amount.start()]):
        return
    words = text[: date.start()] + ' ' + text[date.end() : amount.start()]
    if len(re.findall('[а-яa-z]{4,}', words)) < 2 or re.search('авари|вывод|разлив|проект|план|цель', words):
        return
    # Only substitute a second year if it is the respective immediately
    # preceding year. Preserve absolute bases, units and the rest of the scope.
    pattern = text.replace(str(year), '[year]').replace(str(year - 1), '[prior]')
    key = ANNUAL.sub(lambda m: '#' + m[2], pattern)
    return key, amount[1], amount[2], ' '.join(words.split())


def pages(reports):
    """Use the checked Markdown for method notes, maintaining physical page numbers."""
    result = {}
    for report in reports or ():
        path = report.get('repository_path')
        if not path or not report.get('packaged_md_sha256') or not Path(path).is_file():
            continue
        data = Path(path).read_bytes()
        if sha256(data).hexdigest() != report.get('packaged_md_sha256'):
            continue
        text = data.decode('utf8')
        for part in text.split('<!-- pdf_page: ')[1:]:
            page, sep, content = part.partition(' -->')
            if sep and page.isdecimal():
                result[report['report_id'], int(page)] = content.splitlines()
    return result


def method_changes(reports, source_pages, relevant):
    """Supply the actual page note when a revised KPI was omitted by extraction.

    This is a contextual citation only. It never enters the numeric classifier.
    """
    for report in reports or ():
        rid = report['report_id']
        for p in range(1, int(report.get('physical_pages', 0)) + 1):
            for line in source_pages.get((rid, p), ()):
                if not (20 < len(line) < 500 and REVISED.search(norm(line))):
                    continue
                key = measure(norm(line))
                if key not in relevant or not re.search('расчет|методик|периметр|базов', norm(line)):
                    continue
                tag = sha256((rid + str(p) + line).encode()).hexdigest()[:16]
                yield (
                    key,
                    dict(
                        id='method-' + tag,
                        year=int(report['year']),
                        report_id=rid,
                        company=report['company'],
                        page=p,
                        quote=line,
                        url=urldefrag(report['pdf_source_url'])[0] + f'#page={p}',
                    ),
                )


def find(rows, all_rows, valid, reports=None):
    """Return evidence candidates keyed by current claim ID. Do not change records."""
    relevant = {measure(norm(r['quote'])) for r in rows if r['type'] == 'обязательство' and r.get('quote')} - {
        None
    }
    source_pages = pages(reports) if relevant else {}
    notes = defaultdict(list)
    for key, entry in method_changes(reports, source_pages, relevant):
        notes[key].append(entry)
    by_annual = defaultdict(list)
    digests = {r['report_id']: r.get('pdf_source_sha256') for r in reports or ()}
    by_metric = defaultdict(list)
    by_level = defaultdict(list)
    result = defaultdict(list)
    for other in all_rows:
        if other.get('table') or other['type'] not in ('результат', 'обязательство') or not valid(other):
            continue
        text = norm(other['quote']).lstrip('• ')
        if len(text) > 850 or text != norm(other['statement']).lstrip('• '):
            continue
        if other['type'] == 'результат':
            year_item = annual(text, other['year'])
            if year_item:
                by_annual[year_item[0]].append((other, year_item))
        k = measure(text)
        if k:
            by_metric[k].append((other, text))
        item = level(other, text)
        if item and not item[-1]:
            by_level[item[:4]].append((other, item))

    for row in rows:
        if row.get('table') or row['type'] not in ('результат', 'обязательство') or not valid(row):
            continue
        a = norm(row['quote']).lstrip('• ')
        if len(a) > 850 or a != norm(row['statement']).lstrip('• '):
            continue
        item = level(row, a)
        k = measure(a)
        deadlines = DEADLINE.findall(a)
        due = int(deadlines[0]) if len(deadlines) == 1 else None
        candidates = by_level[item[:4]] if item and item[-1] else []
        if k and row['type'] == 'обязательство' and due and row['year'] < due:
            candidates = [*candidates, *by_metric[k]]
            for note in notes[k]:
                if (
                    due == note['year']
                    and note['company'] == row['company']
                    and urldefrag(note['url'])[0] != urldefrag(row['url'])[0]
                ):
                    match = matches(
                        row,
                        note,
                        k,
                        '',
                        row['company'],
                        None,
                        None,
                        None,
                        [row['year'], due],
                        note=f'{k}. В отчёте за {due} год есть оговорка об изменении расчёта. Сопоставимость с исходной целью требует проверки.',
                    )
                    result[row['id']].append((note, match))
        period = annual(a, row['year']) if row['type'] == 'результат' else None
        if period:
            candidates = [*candidates, *by_annual[period[0]]]
        seen = set()
        for other, b in candidates:
            if (
                other['company'] != row['company']
                or other['block'] != row['block']
                or other['year'] <= row['year']
                or other['id'] in seen
                or urldefrag(other['url'])[0] == urldefrag(row['url'])[0]
                or (digests.get(row['report_id']) and digests[row['report_id']] == digests.get(other['report_id']))
            ):
                continue
            page = source_pages.get((other['report_id'], other['page']), ())
            match = None
            if isinstance(b, tuple) and len(b) == 4:
                if b[2] == period[2] and b[1] != period[1]:
                    metric = k or period[3]
                    note = (
                        f'Периоды различаются. В {row["year"]} году указано {period[1]} {period[2]}, '
                        f'в {other["year"]} году — {b[1]} {b[2]}. Сходство формулировки не подтверждает исходное значение.'
                    )
                    match = matches(
                        row,
                        other,
                        metric,
                        period[2],
                        row['company'],
                        period[1],
                        b[1],
                        None,
                        [row['year'], other['year']],
                        note=note,
                        different_periods=True,
                    )
            elif isinstance(b, tuple):
                match = compare_levels(row, other, item, b)
            else:
                if (
                    due == other['year'] < date.today().year
                    and other['type'] == 'результат'
                    and not REVISED.search(a + b)
                    and not any(REVISED.search(norm(line)) and measure(norm(line)) == k for line in page)
                ):
                    match = supplier_share(row, other, a, b, due, k) or emission_cut(row, other, a, b, due, k)
                if not match:
                    match = context(row, other, k, a, b, due, page)
            if (
                match
                and match['relation'] != 'context'
                and k
                and any(change['report_id'] in (row['report_id'], other['report_id']) for change in notes[k])
            ):
                match.update(
                    relation='context',
                    explanation=f'{k}. В отчёте есть замечание о методике, сверка остаётся открытой.',
                )
            if match:
                seen.add(other['id'])
                result[row['id']].append((other, match))
    return result
