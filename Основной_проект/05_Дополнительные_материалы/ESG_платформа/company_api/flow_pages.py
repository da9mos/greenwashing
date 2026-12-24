"""Small, private cache of immutable PDF text layers. Never stores a verdict or a query."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
import zlib

import pymupdf
import pypdfium2 as pdfium

LIMIT = 80 * 1024**2
MAX_RAW = 48 * 1024**2
MAX_ENTRY = 10 * 1024**2
TTL = 7 * 86400


def identity(module, ocr, sha, rid, count):
    """Invalidate old text when either reader, OCR data, or conversion logic changes."""
    if not os.getenv('STATE_DIRECTORY'):
        return None
    try:
        h=hashlib.sha256(Path(module).read_bytes())
        for path in [Path(__file__),ocr,*[Path(os.getenv('TESSDATA_PREFIX',''))/(lang+'.traineddata')
                                         for lang in ('rus','eng')]]:
            h.update(os.fsencode(path))
            if path.is_file():
                h.update(hashlib.sha256(path.read_bytes()).digest())
        h.update(json.dumps([sha,rid,count,pymupdf.version,str(pdfium.PYPDFIUM_INFO),
                             str(pdfium.PDFIUM_INFO)]).encode())
        return h.hexdigest()
    except (AttributeError,OSError):
        return None


def database():
    return Path(os.environ['STATE_DIRECTORY'])/'pdf-layers.sqlite'


def read(key, pages):
    if not key or not database().is_file():
        return
    try:
        with closing(sqlite3.connect(database(),timeout=.3)) as db:
            row=db.execute('SELECT body,checksum FROM layers WHERE id=? AND created BETWEEN ? AND ? '
                           'AND length(body)<=?',(key,time.time()-TTL,time.time(),MAX_ENTRY)).fetchone()
        if not row or hashlib.sha256(key.encode()+row[0]).digest()!=row[1]:
            return
        decoder=zlib.decompressobj()
        raw=decoder.decompress(row[0], MAX_RAW+1)
        if len(raw)>MAX_RAW or not decoder.eof or decoder.unused_data:
            return
        markdown,ledger,proof=json.loads(raw)
        if not isinstance(markdown,str) or not isinstance(proof,list) or len(ledger)!=pages or len(proof)!=pages:
            return
        sections=markdown.split('<!-- pdf_page: ')
        if len(sections)!=pages+1 or not all(isinstance(v,str) for v in proof):
            return
        for n,entry in enumerate(ledger,1):
            marker=f'{n} -->\n<a id="pdf-page-{n}"></a>\n\n'
            if entry['page']!=n or not sections[n].startswith(marker) or not sections[n].endswith('\n\n'):
                return
            text=sections[n][len(marker):-2]
            if len(text)!=entry['chars'] or hashlib.sha256(text.encode()).hexdigest()!=entry['text_sha256']:
                return
        return markdown,ledger,dict(enumerate(proof,1))
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,zlib.error,RecursionError):
        return


def save(key, path, ledger, proof):
    if not key:
        return
    try:
        payload=[path.read_text(encoding='utf8'),ledger,[proof[i+1] for i in range(len(ledger))]]
        raw=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()
        if len(raw)>MAX_RAW:
            return
        body=zlib.compress(raw,1)
        if len(body)>MAX_ENTRY:
            return
        digest=hashlib.sha256(key.encode()+body).digest()
        with closing(sqlite3.connect(database(),timeout=.5)) as db, db:
            page_size=db.execute('PRAGMA page_size').fetchone()[0]
            db.execute('PRAGMA max_page_count='+str((LIMIT+4*1024**2)//page_size))
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS layers (id TEXT PRIMARY KEY,created REAL,body BLOB,checksum BLOB)')
            db.execute('DELETE FROM layers WHERE created<? OR id=?',(time.time()-TTL,key))
            size=len(body)
            for old,n in db.execute('SELECT id,length(body) FROM layers ORDER BY created DESC').fetchall():
                size+=n
                if size>LIMIT:
                    db.execute('DELETE FROM layers WHERE id=?',(old,))
            db.execute('INSERT INTO layers VALUES(?,?,?,?)',(key,time.time(),body,digest))
    except (sqlite3.Error,OSError):
        # Cache pressure must never interrupt a successful conversion.
        return
