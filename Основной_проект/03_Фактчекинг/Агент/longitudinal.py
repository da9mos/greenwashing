"""Report corpus checks and reproducible screening across disclosures."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import hashlib
import html
import unicodedata
import operator
import re

PAGE = re.compile(r'(?m)^<!--\s*pdf_page:\s*(\d+)\s*-->[ \t]*$')
ANCHOR = re.compile(r'<a id="pdf-page-(\d+)"></a>')
OPS = {'>=': operator.ge, '<=': operator.le, '>': operator.gt, '<': operator.lt, '=': operator.eq}


def normalized(text):
    text = html.unescape(re.sub(r'</?[A-Za-z][^>]*>', ' ', str(text or '')))
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', ' ', text)
    text = unicodedata.normalize('NFKC', text).replace('\u00ad', '')
    text = re.sub(r'(?<=[а-яА-Я])-\s*\n\s*(?=[а-яА-Я])', '', text)
    return ' '.join(re.findall(r'\w+|[^\w\s|*_<>]', text.casefold().replace('ё', 'е')))


def page_numbers(value):
    if isinstance(value, (int, float)) and value == int(value):
        return [int(value)]
    return [int(x) for x in re.findall(r'(?<!\d)\d+(?!\d)', str(value or ''))]


def page_match(pages, page_ref, quote):
    """Match text on one cited page. Preserve the input quote in result sheets."""
    needle = normalized(quote)
    for page in page_numbers(page_ref):
        if needle and f' {needle} ' in f' {pages.get(page, "")} ':
            return page
    return None


def locate_unique_page(pages, quote):
    needle = normalized(quote)
    if not needle:
        return None
    matches = [page for page, content in pages.items() if f' {needle} ' in f' {content} ']
    return matches[0] if len(matches) == 1 else None


def locate_pdf_quote(pages, page_ref, quote):
    """Return a cited or unique physical page across PDF text orderings."""
    needle = normalized(quote)
    if not needle:
        return None, 'missing'
    phrase = f' {needle} '
    matches = {page for page, variants in pages.items()
               if any(phrase in f' {text} ' for text in variants)}
    cited = matches.intersection(page_numbers(page_ref))
    if len(cited) == 1:
        return next(iter(cited)), 'cited'
    if len(matches) == 1:
        return next(iter(matches)), 'other'
    return None, 'ambiguous' if matches else 'missing'


def truncated_pdf_quote(pages, page_ref, quote):
    """Recognise a contiguous excerpt cut inside a word on the cited page."""
    needle = normalized(quote)
    if not needle or not re.search(r'\w$', needle):
        return False
    prefix = re.compile(r'(?<!\S)' + re.escape(needle) + r'\w')
    return any(prefix.search(text) for page in page_numbers(page_ref) for text in pages.get(page, ()))


def truncated_word_suggestion(variants, quote):
    """Return the normalized completed word only if all exact hits agree."""
    needle = normalized(quote)
    last = re.search(r'\w+$', needle)
    if last is None:
        return None
    prefix = re.compile(r'(?<!\S)' + re.escape(needle) + r'(\w+)')
    words = {last.group() + match.group(1) for text in variants for match in prefix.finditer(text)}
    return next(iter(words)) if len(words) == 1 else None


def report_structure(report, path, pdf=None):
    raw = path.read_bytes()
    source = raw.decode('utf-8')
    parts = PAGE.split(source)
    numbers = [int(x) for x in parts[1::2]]
    expected = list(range(1, report['physical_pages'] + 1))
    anchors = [int(x) for x in ANCHOR.findall(source)]
    heading_ok = source.splitlines()[0].startswith(f"# {report['report_id']} — ")
    page_anchors_ok = anchors == expected and all(
        f'<a id="pdf-page-{page}"></a>' in body for page, body in zip(numbers, parts[2::2]))
    sha = hashlib.sha256(raw).hexdigest()
    pdf_pages = None
    if pdf is not None:
        import pymupdf
        with pymupdf.open(pdf) as doc:
            pdf_pages = len(doc)
    diagnostics = {
        'report_id': report['report_id'], 'pages': len(numbers), 'pdf_pages': pdf_pages,
        'id_ok': heading_ok, 'sequence_ok': numbers == expected, 'anchors_ok': page_anchors_ok,
        'checksum_ok': sha == report['packaged_md_sha256'],
        'pdf_count_ok': pdf_pages == len(expected) if pdf is not None else None,
        'headings': len(re.findall(r'(?m)^#{1,6} |<h[1-6](?=[\s>])', source, re.I)),
        'pages_with_tables': sum(bool(re.search(r'^\s*\|.+\|\s*$|<table(?=[\s>])',
                                                page, re.M | re.I)) for page in parts[2::2]),
        'visual_references': report['visual_reference_count'],
    }
    return diagnostics, {page: normalized(ANCHOR.sub('', body)) for page, body in zip(numbers, parts[2::2])}


def amount(value):
    try:
        value = str(value).replace(' ', '').replace('\xa0', '').replace(',', '.')
        result = Decimal(value)
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


def compare_disclosures(observations):
    """Compare the same period across editions only with a complete match key."""
    groups = defaultdict(list)
    for obs in observations:
        keys = ('entity', 'metric', 'period', 'unit', 'boundary', 'method', 'baseline')
        if obs['page'] and all(obs.get(key) for key in keys) and amount(obs['value']) is not None:
            groups[tuple(obs[key] for key in keys)].append(obs)
    comparisons = []
    for group in groups.values():
        group = sorted(group, key=lambda r: r['report_year'])
        for pos, first in enumerate(group):
            for second in group[pos+1:]:
                if first['report_year'] >= second['report_year']:
                    continue
                if amount(first['value']) == amount(second['value']):
                    status = 'Совпадает'
                elif second.get('restatement') and second.get('restatement_page'):
                    status = 'Пересчёт пояснён'
                else:
                    status = 'Расхождение к сверке'
                comparisons.append((first, second, status))
    return comparisons


def goal_operator(raw_rule, target):
    """Convert a literal comparison only when its explicit threshold agrees."""
    rule = str(raw_rule).strip().replace('≤', '<=').replace('≥', '>=').replace('−', '-')
    if rule in OPS:
        return rule
    match = re.fullmatch(r'x\s*(<=|>=|<|>|=)\s*([-+]?\d+(?:[.,]\d+)?)', rule)
    if match and amount(match[2]) == amount(target):
        return match[1]
    return None


def attainment(goal, observations, as_of):
    deadline = goal['deadline']
    if deadline > as_of:
        return 'Срок впереди', None, 'Факт исполнения проверяется после срока.'
    if goal.get('revised'):
        return 'Цель или база изменены', None, 'Для исходной цели требуется сопоставимый итог.'
    comparables = [r for r in observations if r.get('assessment_period', r['period']) == deadline and r['page']
                   and r['comparable'] and amount(r['value']) is not None]
    values = {amount(r['value']) for r in comparables}
    target = amount(goal['target'])
    op = goal_operator(goal['operator'], goal['target'])
    if len(values) != 1 or op is None or target is None:
        reason = ('Несколько разных значений на срок. Нужна сверка пересчёта и периметра.'
                  if len(values) > 1 else 'Нет подтверждённого сопоставимого значения на срок.'
                  if not values else 'Требуется сверка правила сравнения и числового порога.')
        return 'Требует проверки', None, reason
    actual = values.pop()
    reached = OPS[op](actual, target)
    result = 'Порог достигнут' if reached else 'Порог не достигнут — к сверке'
    evidence = comparables[-1]
    reason = f'{actual} {goal["unit"]} при условии {op} {target} {goal["unit"]}.'
    if evidence['period'] != deadline:
        reason += f' Данные за {evidence["period"]} год. {evidence["assessment_basis"]}'
    return result, evidence, reason


def screen_event(event, reports):
    """Locate distinctive anchors across the company-year. Absence stays provisional."""
    terms = tuple(dict.fromkeys(normalized(term) for term in event.get('anchors', []) if normalized(term)))
    if len(terms) < 2:
        return 'Нужны поисковые признаки', []
    if not reports:
        return 'Отчёт периода отсутствует', []
    hits = [(report, page) for report, pages in reports for page, body in pages.items()
            if all(f' {term} ' in f' {body} ' for term in terms)]
    if hits:
        return 'Найдено совпадение — сверить раскрытие', hits
    return 'Прямое упоминание по признакам не найдено — к сверке PDF и раскрытий', []


def restatement_candidates(pages, report_year):
    """Find explicit retrospective notes for analyst review."""
    signal = re.compile(r'\b(?:пересчитан\w*|пересмотрен\w*|скорректирован\w*|изменени\w* методик\w*)\b')
    years = re.compile(r'(?<!\d)20(?:2[0-9]|1[0-9])(?!\d)')
    for page, content in pages.items():
        for match in signal.finditer(content):
            start = max(0, match.start() - 110)
            end = min(len(content), match.end() + 110)
            excerpt = content[start:end].strip()
            prior = sorted({int(year) for year in years.findall(excerpt) if int(year) < report_year})
            if prior:
                yield page, prior, excerpt
                break
