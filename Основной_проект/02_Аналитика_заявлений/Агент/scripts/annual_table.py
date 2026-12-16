"""Verify annual cell alignment in unambiguous tables from report Markdown."""
import re
from html import unescape

from esg_agent_v3 import evidence_supports


TABLE_TAG = re.compile(r'<(/?)table\b[^>]*>', re.I)
ROW = re.compile(r'<tr\b[^>]*>(.*?)</tr>', re.I | re.S)
CELL = re.compile(r'<(td|th)\b([^>]*)>(.*?)</\1>', re.I | re.S)
SPAN = re.compile(r'\b(?:rowspan|colspan)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))', re.I)
TAG = re.compile(r'<[^>]+>')
YEAR = re.compile(r'((?:19|20)\d{2})(?:\s*г(?:\.|од(?:а)?)?)?')


def visible(text):
    return ' '.join(unescape(TAG.sub(' ', text)).split())


def table_regions(text):
    depth = 0
    for tag in TABLE_TAG.finditer(text):
        if not tag[1]:
            if not depth:
                opening, nested = tag, False
            else:
                nested = True
            depth += 1
        elif depth:
            depth -= 1
            if not depth and not nested:
                yield (opening.start(), tag.end()), text[opening.end():tag.start()]


def annual_tables(text):
    """Return only rectangular HTML tables with a simple header of distinct years."""
    for span, body in table_regions(text):
        rows = [CELL.findall(row[1]) for row in ROW.finditer(body)]
        if len(rows) < 2:
            continue
        if any(value != '1' for row in rows for _, attrs, _ in row
               for match in SPAN.finditer(attrs) for value in match.groups() if value is not None):
            continue
        matrix = [[visible(raw) for _, _, raw in row] for row in rows]
        width = len(matrix[0])
        if any(len(row) != width for row in matrix):
            continue
        years = {i: match[1] for i, cell in enumerate(matrix[0]) if (match := YEAR.fullmatch(cell))}
        if len(years) < 2 or len(set(years.values())) != len(years):
            continue
        first_year = min(years)
        if first_year == 0 or set(years) != set(range(first_year, width)):
            continue
        yield span, matrix[1:], first_year, years


def check_annual_cells(claim, blocks, tables_by_block, require):
    """A distinct annual cell must support the claimed metric, value and year together."""
    if claim['source_kind'] != 'table' or claim['type'] != 'результат' or not claim['quantitative']:
        return
    metric, value = (visible(claim[field]) for field in ('metric', 'value'))
    year = YEAR.fullmatch(visible(claim['period']))
    if not metric or not value or not year:
        return
    metric_blocks = {ev['block_id'] for ev in claim['evidence'] if ev['role'] == 'metric'}
    anchors = []
    for ev in claim['evidence']:
        if ev['role'] != 'value' or not evidence_supports('value', claim['value'], ev['quote']):
            continue
        bid, quote = ev['block_id'], ev['quote']
        tables = tables_by_block.get(bid, [])
        if not tables or any(
            not any(start <= match.start() and match.end() <= end for (start, end), *_ in tables)
            for match in re.finditer(re.escape(quote), blocks[bid])
        ):
            # A matching anchor outside recognized tables may support a prose result.
            return
        anchors.append((bid, visible(quote)))
    candidates = []
    for bid, quote in anchors:
        if bid not in metric_blocks:
            continue
        for _, rows, first_year, years in tables_by_block[bid]:
            if year[1] not in years.values() or not any(quote in cell for row in rows for cell in row[first_year:]):
                continue
            column = next(i for i, label in years.items() if label == year[1])
            for row in rows:
                # Exact normalized label matching keeps compound/ambiguous labels open.
                if metric in row[:first_year]:
                    candidates.append(row[column])
    if candidates:
        require(any(evidence_supports('value', value, cell) for cell in candidates),
                f'{claim["id"]}: значение {value} отсутствует в ячейке «{metric}» за {year[1]} год')
