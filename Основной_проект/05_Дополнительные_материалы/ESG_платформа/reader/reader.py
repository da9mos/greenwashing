"""Read-only rendering of individual pages of the 92 published reports."""
from contextlib import closing
from concurrent.futures import Future
import functools
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = Path(__file__).resolve().parent
LIBRARY = json.loads((HERE/'library.json' if (HERE/'library.json').is_file()
                      else HERE.parent/'demo/catalogue/library.json').read_text())
assert len(LIBRARY) == 92 and sum(r['pages'] for r in LIBRARY.values()) == 14731
PREFIX = '/esg/pages/'
URL = re.compile(r'/esg/pages/([A-Z]{4}-20[0-9]{2}-(?:our|go|io|eo))/([1-9][0-9]{0,2})(-hd)?\.webp')
MAX = threading.BoundedSemaphore(2)
PENDING = {}
LOCK = threading.Lock()
CACHE = Path(os.environ.get('READER_PREVIEWS', HERE/'previews'))


def prepared_file(key, page):
    # Files are generated offline only, never written from a visitor's request.
    item = LIBRARY[key]
    return CACHE/f"{key}-{item['cover']}-{item['size']}"/f"{page}.webp"


def valid(data):
    return len(data) >= 64 and data[:4] == b'RIFF' and data[8:12] == b'WEBP' and int.from_bytes(data[4:8], 'little')+8 == len(data)



def pdf_file(key):
    assert key in LIBRARY
    directory = Path(os.environ.get('REPORT_DIR', '/var/www/synapt-landing/esg/reports'))
    if os.environ.get('ORIGINAL_NAMES') == '1':
        stem, suffix = key.rsplit('-', 1)
        key = stem + '-' + {'our':'ОУР','go':'ГО','io':'ИО','eo':'ЭО'}[suffix]
    return directory/(key+'.pdf')


def render(key, page, edge):
    # Each render runs in its own process. PDFium must not be shared by threads.
    import pypdfium2 as pdfium
    path = pdf_file(key)
    if path.is_symlink() or path.stat().st_size != LIBRARY[key]['size']:
        raise ValueError('Incorrect report file')
    with pdfium.PdfDocument(path) as pdf:
        if len(pdf)!=LIBRARY[key]['pages'] or not 1<=page<=len(pdf):
            raise ValueError('Invalid page')
        with closing(pdf[page-1]) as sheet:
            width,height=sheet.get_size()
            scale=edge/max(width,height)
            bitmap=sheet.render(scale=scale, draw_annots=False, rev_byteorder=True)
            image=bitmap.to_pil()
            buffer=io.BytesIO()
            image.save(buffer,format='WEBP',quality=87 if edge>1536 else 81,method=3)
            return buffer.getvalue()


@functools.lru_cache(maxsize=56)
def _load(key, page, hd):
    if not hd:
        try:
            data = prepared_file(key, page).read_bytes()
            if valid(data):
                return data
        except OSError:
            pass
    if not MAX.acquire(timeout=2.5):
        raise TimeoutError
    try:
        out=subprocess.run([sys.executable,'-B','-s',str(Path(__file__).resolve()),
                            'page',key,str(page),'2880' if hd else '1536'],
                           stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                           check=True,timeout=14).stdout
        if not valid(out):
            raise ValueError('Blank render')
        return out
    finally:
        MAX.release()


def load(key, page, hd):
    # A concurrent cache miss should start a single isolated PDFium process.
    request = (key, page, hd)
    with LOCK:
        job = PENDING.get(request)
        owner = job is None
        if owner:
            job = PENDING[request] = Future()
    if not owner:
        return job.result(timeout=17)
    try:
        data = _load(*request)
        job.set_result(data)
        return data
    except Exception as error:
        job.set_exception(error)
        raise
    finally:
        with LOCK:
            PENDING.pop(request, None)


class Handler(BaseHTTPRequestHandler):
    server_version='ReportPages'
    sys_version=''
    def log_message(self, *_):
        pass

    def do_GET(self):
        match=URL.fullmatch(self.path)
        if not match or match[1] not in LIBRARY or int(match[2])>LIBRARY[match[1]]['pages']:
            self.send_error(404)
            return
        try:
            data=load(match[1],int(match[2]),bool(match[3]))
        except (TimeoutError, OSError, subprocess.SubprocessError, ValueError):
            self.send_response(503)
            self.send_header('Cache-Control','no-store')
            self.send_header('Retry-After','3')
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('Content-Type','image/webp')
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','public, max-age=86400')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.end_headers()
        if self.command=='GET':
            try:
                self.wfile.write(data)
            except (BrokenPipeError,ConnectionResetError):
                pass
    do_HEAD=do_GET


if __name__=='__main__':
    if sys.argv[1:2]==['page']:
        sys.stdout.buffer.write(render(sys.argv[2],int(sys.argv[3]),int(sys.argv[4])))
    else:
        httpd=ThreadingHTTPServer(('127.0.0.1',int(os.environ.get('READER_PORT','19876'))),Handler)
        httpd.serve_forever()
