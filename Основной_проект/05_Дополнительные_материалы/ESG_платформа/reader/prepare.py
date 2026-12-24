"""Pre-render catalogue covers and cited pages outside the public directory.

Usage: python3 prepare.py --list < claims-data.json > targets
       READER_PREVIEWS=/path/to/previews python3 prepare.py < targets
"""
from concurrent.futures import ThreadPoolExecutor
import json
import shutil
import subprocess
import sys
import time

import reader


def targets(dataset):
    yield from (key+'/1' for key in reader.LIBRARY)
    cases = reader.HERE.parent/'demo/catalogue/casePages.json'
    for links in json.loads(cases.read_text()).values():
        for key, page in links:
            yield f'{key}/{page}'
    for row in dataset['claims']+dataset['benchmark']:
        assert row['pdf'].startswith('./#pdf/')
        yield row['pdf'][7:]


def prepare(target):
    key, number = target.split('/')
    page = int(number)
    assert 1 <= page <= reader.LIBRARY[key]['pages']
    dest = reader.prepared_file(key, page)
    if dest.is_file() and reader.valid(dest.read_bytes()):
        return dest.stat().st_size
    if shutil.disk_usage(reader.CACHE).free < 1024**3:
        raise RuntimeError('Insufficient free space')
    data = subprocess.check_output([sys.executable, '-B', '-s', str(reader.HERE/'reader.py'),
                                    'page', key, str(page), '1536'], timeout=28)
    if not reader.valid(data):
        raise ValueError(target)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix('.tmp')
    tmp.write_bytes(data)
    tmp.replace(dest)
    return len(data)


if __name__ == '__main__':
    if sys.argv[1:] == ['--list']:
        print(*dict.fromkeys(targets(json.load(sys.stdin))), sep='\n')
    else:
        start = time.monotonic()
        rows = list(dict.fromkeys(line.strip() for line in sys.stdin if line.strip()))
        reader.CACHE.mkdir(parents=True, exist_ok=True)
        size = 0
        with ThreadPoolExecutor(max_workers=2) as pool:
            for i, n in enumerate(pool.map(prepare, rows), 1):
                size += n
                if i % 100 == 0 or i == len(rows):
                    print(i, len(rows), size, round(time.monotonic()-start, 2), flush=True)
