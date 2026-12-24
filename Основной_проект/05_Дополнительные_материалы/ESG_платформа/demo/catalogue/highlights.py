"""Map the published quotations onto original PDF glyphs. No OCR guesses or page-wide highlights.

Run from demo/ with ESG_ORIGINALS set: python3 claims_data.py | python3 catalogue/highlights.py
"""
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
import unicodedata

import fitz

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get('ESG_ORIGINALS', HERE.parents[1]/'originals'))
LIBRARY = json.loads((HERE/'library.json').read_text())


def normalize(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', text).lower().replace('ё', 'е') if c.isalnum())


def glyphs(page):
    text, positions = [], []
    raw = page.get_text('rawdict', flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES)
    for block in raw['blocks']:
        for line in block.get('lines', []):
            for span in line['spans']:
                for char in span['chars']:
                    if char['c'] in ('%', '‰', '°') and positions and positions[-1][0] == id(line):
                        prior = fitz.Rect(positions[-1][1])
                        if char['bbox'][0] - prior.x1 < prior.height:
                            positions[-1] = (id(line), tuple(prior.include_rect(fitz.Rect(char['bbox']))))
                    for c in normalize(char['c']):
                        text.append(c)
                        positions.append((id(line), char['bbox']))
    return ''.join(text), positions


def match(text, quote, literal=True):
    """Require unique spans for fragments. Show every occurrence of a repeated full quote."""
    if len(quote) < 12:
        return 'none', []
    start = text.find(quote)
    if start >= 0:
        if text.count(quote) == 1:
            return 'exact', [(start, len(quote))]
        if literal and len(quote) >= 45:
            return 'repeated', [(hit.start(), len(quote)) for hit in re.finditer(re.escape(quote), text)]
        return 'none', []
    parts = SequenceMatcher(None, quote, text, autojunk=False).get_matching_blocks()
    pieces = [(b, n) for a, b, n in parts if n >= 18 and text.count(quote[a:a+n]) == 1]
    if not pieces or sum(n for b,n in pieces) < min(45, max(22, len(quote)*0.4)):
        return 'none', []
    return 'partial', pieces


def rectangles(page, positions, pieces):
    result = []
    for start, length in pieces:
        groups = []
        for key, bbox in positions[start:start+length]:
            rect = fitz.Rect(bbox)
            if groups and key == groups[-1][0] and rect.x0-groups[-1][1].x1 < rect.height*1.5:
                groups[-1][1].include_rect(rect)
            else:
                groups.append((key, rect))
        for _, box in groups:
            box = (box * page.rotation_matrix) & page.rect
            if box.is_empty:
                continue
            x0, y0, x1, y1 = [round(10000*c/limit) for c,limit in zip(box, (page.rect.width,page.rect.height)*2)]
            if x1 > x0 and y1 > y0:
                result.append([x0, y0, x1-x0, y1-y0])
    return result


def references():
    # The Gazprom register paraphrases statements. Use the original block IDs, never
    # similarity of a generated paraphrase to unrelated sentences on the page.
    project = HERE.parents[3]
    sys.path[:0] = [str(project/'06_Прогон_корпуса'), str(project/'04_Итоги_проверки')]
    import run_company
    reports = {item['report_id']:item for item in json.loads((project/'00_Отчёты/manifest.json').read_text())}
    refs = {}
    for source in (project/'Результаты/Газпром/Данные').glob('*.json'):
        blocks = {k:v for batch in run_company.batches(reports[source.stem])
                  for lines in batch.values() for k,v in lines.items()}
        for item in json.loads(source.read_text())['claims']:
            if item['row_number']:
                refs[item['id']] = (source.stem, item['page'], [
                    blocks[ref] for ref in item['refs'] if int(ref.split('.')[0]) == int(item['page'])
                ])
    return refs


def table_evidence(block, statement):
    # Pick a row only from the referenced table. Use a distinct numeric value or
    # a long phrase to distinguish similar metrics. Never search a different page.
    if block.count('|') < 5:
        return [block]
    rows = [s for s in re.split(r'\|\s+\|', block) if len(normalize(s)) >= 12]
    if len(rows) < 2:
        return [block]
    def numbers(s):
        return set(re.findall(r'(?<!\d)\d+(?:[.,]\d+)?(?!\d)', s)) - {'2023','2024','2025'}
    values = numbers(statement)
    def score(s):
        a, b = normalize(statement), normalize(s)
        longest = SequenceMatcher(None, a, b, autojunk=False).find_longest_match().size
        matches = sum(16 if len(v)>2 else 4 for v in numbers(s)&values)
        return min(longest, 50) + matches
    ranked = sorted(rows, key=score, reverse=True)
    if score(ranked[0]) >= 15 and score(ranked[0]) > score(ranked[1])+2:
        return [ranked[0]]
    return [block]


def focus_source(text, positions, pieces, statement):
    # A cited table may fill a whole spread. Start on a distinctive phrase within
    # the cited glyphs and keep adjacent lines and aligned numeric columns.
    if sum(n for _, n in pieces) < 400:
        return pieces
    quote = normalize(statement)
    anchors = []
    for a,b,n in SequenceMatcher(None, quote, text, autojunk=False).get_matching_blocks():
        fragment = quote[a:a+n]
        if n < 15 or text.count(fragment) != 1:
            continue
        if not any(s <= b and b+n <= s+k for s,k in pieces):
            continue
        if fragment in ('принесчастныхслучаях', 'вотчетномпериоде'):
            continue
        score = n + (45 if any(c.isdigit() for c in fragment) else 0)
        anchors.append((score,b))
    if not anchors:
        return pieces
    _, center = max(anchors)
    _, top, _, bottom = positions[center][1]
    height = bottom-top
    nearby = []
    for start, length in pieces:
        for i in range(start, start+length):
            _, y0, _, y1 = positions[i][1]
            if abs((y0+y1-top-bottom)/2) > height*2.6:
                continue
            if nearby and nearby[-1][0]+nearby[-1][1] == i:
                nearby[-1][1] += 1
            else:
                nearby.append([i,1])
    return sorted(nearby, key=lambda p:not (p[0] <= center < p[0]+p[1])) or pieces


def generate(dataset):
    refs = references()
    jobs = defaultdict(lambda: defaultdict(dict))
    for row in dataset['claims'] + dataset['benchmark']:
        stem, num = row['pdf'][7:].split('/')
        key = sha256((row['pdf']+'\n'+row['quote']).encode()).hexdigest()[:16]
        jobs[stem][int(num)][key] = row
    results = {}
    counts = Counter()
    for stem, pages in jobs.items():
        filename, suffix = stem.rsplit('-', 1)
        filename += '-'+{'our':'ОУР', 'io':'ИО', 'go':'ГО', 'eo':'ЭО'}[suffix]+'.pdf'
        original = ROOT/filename
        assert original.stat().st_size == LIBRARY[stem]['size']
        with fitz.open(original) as doc:
            assert len(doc) == LIBRARY[stem]['pages']
            for number, rows in pages.items():
                page = doc[number-1]
                text, positions = glyphs(page)
                for key, row in rows.items():
                    if row.get('origin') == 'register':
                        report, cited, fragments = refs[row['id']]
                        assert filename == report+'.pdf' and int(cited) == number
                        pieces = []
                        for fragment in fragments:
                            plain = re.sub(r'</?(?:u|sub|sup|b|i|br)\s*/?>', '', fragment, flags=re.I)
                            spans = []
                            for part in table_evidence(plain, row['quote']):
                                spans.extend(match(text, normalize(part), literal=False)[1])
                            if not spans:
                                _, spans = match(text, normalize(plain), literal=False)
                            pieces.extend(spans)
                        pieces = focus_source(text, positions, pieces, row['quote'])
                        kind = 'source'
                    else:
                        kind, pieces = match(text, normalize(row['quote']))
                    boxes = rectangles(page, positions, pieces)
                    if not boxes:
                        kind = 'none'
                    results[key] = [{'none':0, 'partial':1, 'exact':2, 'source':3, 'repeated':4}[kind], *boxes]
                    counts[row.get('origin', 'benchmark'),kind] += 1
    print(counts, file=sys.stderr)
    return results


if __name__ == '__main__':
    results = generate(json.load(sys.stdin))
    (HERE/'highlights.json').write_text(json.dumps(results,sort_keys=True,separators=(',',':'))+'\n')
