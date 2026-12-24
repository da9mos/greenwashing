"""Read explicit yearly counts in GRI 403-9 employee injury tables.

Keep the source row intact. Only the cell for the report year is a claim.
Other columns can corroborate an earlier disclosure in a different PDF.
"""
from collections import defaultdict
from contextlib import closing
import re

from catalog import norm, exact
from flow_pdf import folded, plain, pdfium


HEADER = re.compile(r'Периметр (?:Показатель )?((?:20\d\d ){1,7}20\d\d)', re.I)
ROW = re.compile(r'(Количество (?:производственных травм|тяж[её]лых травм \(без летальных\)))'
                 r', (шт\.) ((?:[0-9]{1,6} ){1,7}[0-9]{1,6})', re.I)
ADJUSTED = re.compile(r'пересчитан|пересч[её]т|ретроспектив|уточнен[аы]|изменени[ея] методик', re.I)


def read_cells(page, boxes):
    """Verify each year and number separately. Flattened rows can turn 82 and 120 into 82120."""
    if page.rotation:
        return False
    with pdfium.PdfDocument(page.parent.name) as doc, closing(doc[page.number]) as second, \
            closing(second.get_textpage()) as text:
        height = second.get_height()
        for left,top,right,bottom,value,*_ in boxes:
            literal = text.get_text_bounded(left-.3,height-bottom-.3,right+.3,height-top+.3)
            if literal.strip() != value:
                return False
    return True


def scan(page, report, lines, proof, requested_form=''):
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


def key(cell):
    return tuple(norm(cell[k]) for k in ('standard','metric','boundary','unit'))


def counterparts(row, all_rows, valid):
    """Avoid self-matching, prior-year inference and double counting multiple later editions."""
    cell = row['table']
    if not valid(row) or row['statement'] != cell['statement']:
        return []
    result = []
    for other in all_rows:
        second = other.get('table')
        if (not second or key(second)!=key(cell) or other['year']<=row['year']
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
    if any(a['columns'][y] != b['columns'][y] for y in common if y!=period):
        # Conflicting historical context may indicate a changed basis. Never auto-approve it.
        if first == second:
            return None
    return dict(period=row['year'], metric=a['metric'], unit=a['unit'], boundary=a['boundary'],
                first=first, second=second, operator='=', source=sid, goal=False, table=True,
                relation='supports' if first==second else 'contradicts')
