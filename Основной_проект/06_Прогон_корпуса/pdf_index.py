"""Local PDF text layers shared by citation, event and annual checks."""
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import zlib

import pymupdf
from run_longitudinal import normalized


def extract(task):
    report, pdf_dir, cache = task
    rid = report['report_id']
    source = pdf_dir / f'{rid}.pdf'
    with source.open('rb') as f:
        h = sha256()
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    fingerprint = h.hexdigest()
    if report.get('pdf_source_sha256') and fingerprint != report['pdf_source_sha256']:
        raise ValueError(f'{rid}: изменился оригинал PDF')
    policy = sha256(Path(normalized.__code__.co_filename).read_bytes()).hexdigest()[:16]
    key = f'{fingerprint}-{pymupdf.VersionBind}-{policy}-v1'
    path = cache / (key + '.z')
    if path.exists():
        try:
            pages = read(path)
            if len(pages) == report['physical_pages']:
                return rid, path, True
        except (ValueError, zlib.error, IndexError):
            pass
    with pymupdf.open(source) as doc:
        if len(doc) != report['physical_pages']:
            raise ValueError(rid)
        pages = []
        for page in doc:
            layer = page.get_textpage(flags=pymupdf.TEXTFLAGS_TEXT)
            pages.append([normalized(page.get_text(sort=order, textpage=layer)) for order in (False, True)])
    payload = zlib.compress(json.dumps(pages, ensure_ascii=False).encode(), 1)
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as tmp:
        tmp.write(sha256(payload).digest() + payload)
    Path(tmp.name).replace(path)
    return rid, path, False


def read(path):
    raw = path.read_bytes()
    if sha256(raw[32:]).digest() != raw[:32]:
        raise ValueError('Повреждён индекс PDF')
    return dict(enumerate(json.loads(zlib.decompress(raw[32:])), 1))


def build(reports, pdf_dir, cache, jobs):
    cache.mkdir(parents=True, exist_ok=True)
    paths = {}
    hits = 0
    tasks = [(r, pdf_dir, cache) for r in reports]
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for rid, path, reused in pool.map(extract, tasks):
            paths[rid] = path
            hits += reused
    print(f'PDF: {len(paths)}, из кэша {hits}', flush=True)
    return paths
