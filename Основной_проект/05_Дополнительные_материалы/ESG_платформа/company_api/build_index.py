"""Build the private search database from exactly the documents served by the reader."""
import os
import json
import re
import sqlite3
import sys
from pathlib import Path

import pymupdf

ORIGINALS = Path(os.environ.get('ESG_ORIGINALS', Path(__file__).resolve().parents[1]/'originals'))
TYPES = {'go':'ГО','eo':'ЭО','io':'ИО','our':'ОУР'}


def chunks(text):
    # Words wrapping across lines are frequent in the source PDF.
    text = re.sub(r'([а-яё])-\s*\n\s*([а-яё])', r'\1\2', text)
    text = ' '.join(text.replace('\u00ad', '').split())
    while len(text) > 780:
        end = text.rfind(' ', 575, 780)
        if end == -1:
            end = 780
        yield text[:end]
        text = text[end-100:]
    if len(text) >= 30:
        yield text


def build(path, data):
    if path.exists() or path.is_symlink():
        raise FileExistsError('Use a new staging path')
    db = sqlite3.connect(path)
    db.execute('CREATE TABLE companies(code TEXT PRIMARY KEY, payload TEXT NOT NULL)')
    db.execute('CREATE VIRTUAL TABLE excerpts USING fts5(body, code UNINDEXED, doc UNINDEXED, page UNINDEXED, claim UNINDEXED)')
    rows, library = data['rows'], data['library']
    codes = {r['code'] for r in rows}
    assert len(codes) == 9
    for rank, row in enumerate(rows, 1):
        for case in row['cases']:
            for key, n in case['links']:
                assert key.startswith(row['code']+'-') and 1 <= n <= library[key]['pages']
        db.execute('INSERT INTO companies VALUES(?,?)', (row['code'], json.dumps({**row,'rank':rank},ensure_ascii=False)))
    for c in data['claims']:
        code = c['id'].split('-')[0]
        assert c['pdf'].startswith('./#pdf/')
        key, n = c['pdf'].split('/')[-2:]
        assert code in codes and key.startswith(code+'-') and 1 <= int(n) <= library[key]['pages']
        body = ' '.join(c['quote'].split())[:770]
        db.execute('INSERT INTO excerpts VALUES(?,?,?,?,?)',(body,code,key,int(n),c['id']))
    pages = covered = docs = 0
    for key, info in library.items():
        code, year, suffix = key.split('-')
        if code not in codes:
            continue
        path_pdf = ORIGINALS / f'{code}-{year}-{TYPES[suffix]}.pdf'
        assert path_pdf.stat().st_size == info['size'], key
        with pymupdf.open(path_pdf) as pdf:
            assert len(pdf) == info['pages']
            docs += 1
            for n, page in enumerate(pdf,1):
                fragments = list(chunks(page.get_text()))
                pages += 1
                covered += bool(fragments)
                db.executemany('INSERT INTO excerpts VALUES(?,?,?,?,?)',
                               [(part,code,key,n,'') for part in fragments])
    assert (docs,pages) == (28,4990) and covered > 3500
    db.execute("INSERT INTO excerpts(excerpts) VALUES('optimize')")
    db.commit()
    assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    print(f'{docs} reports, {covered}/{pages} pages with searchable text, {len(data["claims"])} claims',flush=True)
    db.close()


if __name__ == '__main__':
    build(Path(sys.argv[1]), json.load(sys.stdin))
