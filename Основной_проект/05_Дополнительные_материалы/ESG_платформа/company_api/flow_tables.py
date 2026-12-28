"""Read GRI 403-9 injury counts and aligned multi-year ESG tables.

Keep the source row intact. Only the cell for the report year is a claim.
Other columns can corroborate an earlier disclosure in a different PDF.
"""
from collections import Counter, defaultdict
from contextlib import closing
import re

from catalog import norm, exact
from flow_pdf import folded, plain, pdfium


HEADER = re.compile(r'Периметр (?:Показатель )?((?:20\d\d ){1,7}20\d\d)', re.I)
ROW = re.compile(r'(Количество (?:производственных травм|тяж[её]лых травм \(без летальных\)))'
                 r', (шт\.) ((?:[0-9]{1,6} ){1,7}[0-9]{1,6})', re.I)
ADJUSTED = re.compile(r'пересчитан|пересч[её]т|скорректирован|ретроспектив|уточнен[аы]|изменени[ея] методик', re.I)


def read_cells(page, boxes):
    """Verify each year and number separately. Flattened rows can turn 82 and 120 into 82120."""
    if page.rotation:
        return False
    # In a PDF the text layer can concatenate 11 and a superscript note 3
    # into 113. Neither a second extractor nor a numeric regex detects that.
    for block in page.get_text('dict', flags=0)['blocks']:
        for line in block.get('lines', []):
            for span in line['spans']:
                if not span['flags'] & 1:
                    continue
                x, y, right, bottom = span['bbox']
                if any(x < r and l < right and y < b and t < bottom for l,t,r,b,*_ in boxes):
                    return False
    with pdfium.PdfDocument(page.parent.name) as doc, closing(doc[page.number]) as second, \
            closing(second.get_textpage()) as text:
        height = second.get_height()
        for left,top,right,bottom,value,*_ in boxes:
            literal = text.get_text_bounded(left-.3,height-bottom-.3,right+.3,height-top+.3)
            if literal.strip() != value:
                return False
    return True


def injury_cells(page, report, lines, proof, requested_form=''):
    # The independent PDFium reading is in source column order, even for side-by-side tables.
    if 'gri4039' not in proof or 'травм' not in proof or not any(ROW.fullmatch(t) for t in lines.values()):
        return {}
    if ADJUSTED.search(' '.join(lines.values())):
        return {}
    words = defaultdict(list)
    for word in page.get_text('words', flags=0):
        words[word[5]].append(word)
    blocks = [b for b in page.get_text('blocks', flags=0) if b[6] == 0]
    year = int(report['year'])
    result = {}
    header = scope = None
    for b in blocks:
        text = plain(b[4])
        match = HEADER.fullmatch(text)
        if match:
            header = scope = None
            years = list(map(int, match[1].split()))
            labels = [w for w in words[b[5]] if re.fullmatch('20[0-9]{2}',w[4])]
            cols = [w[2] for w in labels]
            if (years == list(range(year-len(years)+1,year+1)) and len(cols)==len(years)
                    and all(y-x > 10 for x,y in zip(cols,cols[1:])) and folded(text) in proof):
                header = (text, years, cols, b[0], b[3])
            continue
        if not header:
            continue
        title, years, cols, left, top = header
        # Read the merged legal-entity cell in PDF object order. Its baseline may be
        # at the bottom of the table. A second scope (e.g. Group) ends this segment.
        if abs(b[0]-left) < 5:
            entity = plain(b[4].splitlines()[0])
            scope = None
            if (re.match(r'^(?:ПАО|АО|ОАО|ООО|МКПАО) ', entity) and exact(report['company'],entity)
                    and (not requested_form or norm(entity).split()[0]==requested_form)
                    and folded(title + entity) in proof and b[1] >= top-2):
                scope = entity
            continue
        row = ROW.fullmatch(text)
        if not row or not scope or b[1] < top or b[0] >= cols[0]:
            continue
        values = row[3].split()
        cells = [w for w in words[b[5]] if re.fullmatch('[0-9]+',w[4])]
        # Reject dropped columns, reordered values, nearby figures or footnoted counts.
        if (len(values)!=len(years) or values!=[w[4] for w in cells] or
                any(abs(w[2]-x)>4 for w,x in zip(cells,cols)) or
                max(w[1] for w in cells)-min(w[1] for w in cells)>3):
            continue
        refs = [key for key,t in lines.items() if t==text]
        if len(refs)!=1 or folded(text) not in proof:
            continue
        segment = proof.split(folded(title+scope),1)[-1]
        segment = re.split(r'группавсего|периметр',segment,maxsplit=1)[0]
        if folded(text) not in segment or not read_cells(page, labels+cells):
            continue
        metric, unit = row[1], row[2]
        result[report['report_id'],refs[0]] = dict(
            statement=f'{scope}. {metric} за {year} год — {values[-1]} {unit}',
            metric=metric, boundary=scope, unit=unit, standard='GRI 403-9',
            header=title, columns=dict(zip(map(str,years),values)), pdf=report['pdf_source_sha256'],
            cell_boxes=[list(w[:4]) for w in cells], year_boxes=[list(w[:4]) for w in labels])
    return result


# A yearly series is a claim about a published cell, not about the true
# environmental performance of every plant within the issuer's group.
SERIES = 'Годовой ряд'
YEARS = re.compile(r'(?:(?:показател[ьи]|наименование)(?: показателя)? )?(?:ед\. изм\. )?'
                   r'((?:20\d\d ){2,7}20\d\d)', re.I)
CELL = re.compile(r'\d{1,3}(?: \d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?')
MEASURE = re.compile(
    r'(?P<metric>[А-Яа-яЁёA-Za-z][^|:;*†]{6,144}?)\s*,?\s+\(?(?P<unit>'
    r'(?:(?:млрд|млн|тыс\.) )?(?:чел\.|человек|тонн|т|шт\.|ед\.|руб\.|долл\. США|'
    r'ГДж|МВт[·⋅]ч|кВт[·⋅]ч|м[³3]|куб\. м|га|кг)|%)\)?[,]?', re.I)
THEMES = (
    ('G', re.compile('независимы[ех] директор|совета директоров|коррупци|конфликтов интересов', re.I)),
    ('E', re.compile('выброс|отход|потреблени[ея] (?:воды|энергии)|водопотреб|водоотвед|забор воды|'
                     'сброс сточных|рекультив|охран[уы] окружающей среды|загрязняющих веществ', re.I)),
    ('S', re.compile('травм|смертельн|несчастн|смертел|текучесть|численность|работник|персонал|'
                     'сотрудник|доля женщин|профессиональных заболеваний|охран[ыу] труда', re.I)),
)
AMBIGUOUS = re.compile(r'из них|в том числе|^в т\.\s?ч\.|^(?:женщины|мужчины|работники|сотрудники|персонал|'
                       r'доля сотрудников|доля работников|количество работников|количество сотрудников)$|'
                       r'планов|порогов|целев|дочерн|прогноз|площадк|филиал|(?:19|20)\d\d', re.I)


def aligned_cells(labels, numbers):
    """Match on a common alignment. Never split digits by guessing the value."""
    if len(numbers) < len(labels) or any(a[2] > b[0] for a, b in zip(numbers, numbers[1:])):
        return
    for box in (lambda w: w[2], lambda w: w[0], lambda w: (w[0]+w[2])/2):
        cols = list(map(box, labels))
        if any(y-x < 20 for x, y in zip(cols, cols[1:])):
            continue
        by_column = [[] for _ in labels]
        for w in numbers:
            i = min(range(len(cols)), key=lambda n: abs(cols[n]-box(w)))
            by_column[i].append(w)
        if not all(by_column) or any(b[0]-a[2]>6 for g in by_column for a,b in zip(g,g[1:])):
            continue
        cells = [(g[0][0], min(w[1] for w in g), g[-1][2], max(w[3] for w in g),
                  ' '.join(w[4] for w in g)) for g in by_column]
        if all(abs(box(w)-x) <= 4 and CELL.fullmatch(w[4]) for x, w in zip(cols, cells)):
            return cells


def standalone(metric):
    # Indented breakdowns may depend on a parent such as complaints or injuries.
    return (metric[0].isupper() and len(metric.split()) >= 2
            and not re.fullmatch(r'(?:доля|количество|численность) (?:женщин|мужчин)', metric, re.I)
            and not re.fullmatch(r'(?:сотрудники|работники|персонал) (?:компании|группы|подрядчиков|общества)', metric, re.I))


def revision_notice(metric, year, adjustments):
    # A later restatement can supersede two matching older editions. Do not
    # select either number as current just because both earlier reports agree.
    term = folded(metric)
    for rid, published, page, body in adjustments:
        if published > year and term in body:
            return (f'В {rid}, PDF с. {page} рядом с этим показателем есть оговорка о пересчёте. '
                    'Нужно сверить методику и период корректировки.')
    return None


def unique_series(tables):
    # Same label in two sections may cover different businesses or populations.
    counts = Counter((rid, key(cell)) for (rid, _), cell in tables.items()
                     if cell.get('standard') == SERIES)
    return {(rid, ref): c for (rid, ref), c in tables.items()
            if c.get('standard') != SERIES or counts[rid, key(c)] == 1}


def annual_series(page, report, lines, proof):
    year = int(report['year'])
    if str(year-1)+str(year) not in proof or not any(
            YEARS.fullmatch(t) for t in lines.values()) or page.rotation:
        return {}
    words = defaultdict(list)
    for word in page.get_text('words', flags=0):
        words[word[5]].append(word)
    headers, rows = [], []
    for b in page.get_text('blocks', flags=0):
        if b[6] or not words[b[5]]:
            continue
        phrase = plain(b[4])
        tokens = words[b[5]]
        header = YEARS.fullmatch(phrase)
        if header:
            years = header[1].split()
            labels = tokens[-len(years):]
            if (list(map(int, years)) == list(range(year-len(years)+1, year+1))
                    and [w[4] for w in labels] == years and folded(phrase) in proof
                    and max(w[1] for w in labels)-min(w[1] for w in labels)<3):
                headers.append((b[3], phrase, years, labels))
            continue
        i = len(tokens)
        while i and CELL.fullmatch(tokens[i-1][4]):
            i -= 1
        if i < 2 or len(tokens)-i < 3:
            continue
        span = plain(' '.join(w[4] for w in tokens[:i]))
        m = MEASURE.fullmatch(span)
        if not m or AMBIGUOUS.search(m['metric']) or folded(phrase) not in proof:
            continue
        metric = m['metric'].strip(' ,')
        block = next((k for k, rx in THEMES if rx.search(metric)), None)
        if not block or not standalone(metric):
            continue
        refs = [key for key, text in lines.items() if text==phrase]
        numbers = tokens[i:]
        if len(refs)!=1 or max(w[1] for w in numbers)-min(w[1] for w in numbers)>3:
            continue
        rows.append((b, refs[0], block, metric, m['unit'], numbers))
    result = {}
    for b, ref, block, metric, unit, numbers in rows:
        above = [h for h in headers if h[0] <= b[1]+1 and
                 h[3][0][0]-45 <= numbers[0][0] <= h[3][0][2]+12]
        if not above:
            continue
        _, title, years, labels = max(above, key=lambda h:h[0])
        cells = aligned_cells(labels, numbers)
        if not cells or not read_cells(page, labels+numbers):
            continue
        boundary = f"Отчётность «{report['company']}» ({report['report_type']})"
        result[report['report_id'],ref] = dict(
            statement=f"{boundary}. {metric} за {year} год — {cells[-1][4]} {unit}",
            block=block, metric=metric, boundary=boundary, unit=unit, standard=SERIES,
            header=title, columns=dict(zip(years, [v[4] for v in cells])), pdf=report['pdf_source_sha256'],
            cell_boxes=[list(w[:4]) for w in cells], year_boxes=[list(w[:4]) for w in labels])
    return result


def scan(page, report, lines, proof, requested_form=''):
    cells = injury_cells(page, report, lines, proof, requested_form)
    if (not ADJUSTED.search(' '.join(lines.values())) and
            not re.search(r'изменени[ея] (?:периметра|границ)|уточн[её]нн|несопоставим|без уч[её]та|'
                          r'за исключением|\b(?:ЗАО|ООО|АО) [«\"]', ' '.join(lines.values()), re.I)):
        for k, cell in annual_series(page, report, lines, proof).items():
            cells.setdefault(k, cell)
    return cells


def key(cell):
    # Punctuation is meaningful for units and denominators (% vs an empty unit).
    return tuple(' '.join(cell[k].casefold().replace('ё', 'е').split())
                 for k in ('standard', 'metric', 'boundary', 'unit'))


def counterparts(row, all_rows, valid):
    """Avoid self-matching, prior-year inference and double counting multiple later editions."""
    cell = row['table']
    if not valid(row) or row['statement'] != cell['statement']:
        return []
    result = []
    # Repeated labels in separate divisions do not establish a shared perimeter.
    occurrences = Counter(r['table']['pdf'] for r in all_rows
                          if r.get('table') and key(r['table']) == key(cell))
    if occurrences[cell['pdf']] > 1:
        return []
    for other in all_rows:
        second = other.get('table')
        if (not second or key(second)!=key(cell) or other['year']<=row['year']
                or occurrences[second['pdf']] != 1
                or other['company']!=row['company'] or not valid(other)
                or cell['pdf']==second['pdf'] or other['url'].split('#')[0]==row['url'].split('#')[0]
                or other['quote']==row['quote'] or str(row['year']) not in second['columns']):
            continue
        result.append(other)
    return result


def comparison(row, other, sid):
    a, b = row['table'], other['table']
    period = str(row['year'])
    first, second = a['columns'][period], b['columns'][period]
    common = a['columns'].keys() & b['columns'].keys()
    if a['standard'] == SERIES:
        # Only the published series is checked. A lone value or unchanged zeros
        # cannot establish the identity of two reporting series.
        if (len(common)<2 or len({a['columns'][y] for y in common})<2
                or a['header'].split(str(min(a['columns'])))[0].casefold()
                != b['header'].split(str(min(b['columns'])))[0].casefold()):
            return None
    if any(a['columns'][y] != b['columns'][y] for y in common if y!=period):
        # Conflicting historical context may indicate a changed basis. Never auto-approve it.
        if first == second:
            return None
    return dict(period=row['year'], metric=a['metric'], unit=a['unit'], boundary=a['boundary'],
                first=first, second=second, operator='=', source=sid, goal=False, table=True,
                relation='supports' if first==second else 'contradicts')
