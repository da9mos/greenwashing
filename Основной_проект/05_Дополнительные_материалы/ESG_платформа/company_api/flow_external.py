"""Read the public RSPP register as data. Never interpret scripts or PDF instructions."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import quote, urlsplit

from catalog import short
from discovery import _RSPP, _company

REGISTER = _RSPP
PUBLISHER = 'РСПП'
CERTIFICATE = re.compile(
    r'Свидетельство об общественном заверении отч[её]та (?:[Кк]омпании )?'
    r'(?P<entity>[^|]{2,140}?) за (?P<year>20\d\d) год', re.I)


def register(data, company, years):
    """Use JSON fields in the official catalogue. A catalogue hit never proves an ESG figure."""
    js = data.decode('utf-8')
    def field(expr):
        pos = re.search(expr, js)
        if not pos:
            raise ValueError('Реестр изменил формат')
        return json.JSONDecoder().raw_decode(js, pos.end())[0]

    names = field(r'\bvar\s+REG\s*=\s*\{[^}]*?\bC\s*:\s*')
    if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
        raise ValueError('Нет перечня компаний в реестре')
    wanted = short(_company(company))
    hits = [(i, n) for i, n in enumerate(names) if short(_company(n)) == wanted]
    exact = [n for n in hits if short(n[1]) == short(company)]
    if exact:
        hits = exact
    certs = []
    if not hits or len({short(n) for _, n in hits}) > 1:
        return [], certs
    # Links to the certificates may be unavailable in older snapshots of the register.
    if 'RSPP_SD_DATA.FILES' in js:
        records = field(r'\bRSPP_SD_DATA\.FILES\s*=\s*')
        if not isinstance(records, dict):
            raise ValueError('Не распознан список документов РСПП')
        for title, path in records.items():
            if not title.startswith('t:') or not isinstance(path, str):
                continue
            match = CERTIFICATE.fullmatch(title[2:])
            if not match or int(match['year']) not in years or short(_company(match['entity'])) != wanted:
                continue
            if (not re.fullmatch(r'/files/(?:media\.)?rspp\.ru/[\w./%()+, «»—–-]+\.pdf', path, re.I)
                    or '..' in path.split('/')):
                continue
            certs.append((int(match['year']), title[2:], 'https://rspp.ru'+quote(path, safe='/%,+()')))
    return hits[:1], certs


def certificate_text(body):
    """Only inspect a bounded single-page certificate. Scans require readable OCR."""
    import pymupdf
    with pymupdf.open(stream=body, filetype='pdf') as doc:
        if len(doc) != 1 or doc.needs_pass:
            raise ValueError('Неоднозначное свидетельство')
        page = doc[0]
        text = page.get_text('text')
        if not text.strip():
            if max(page.rect.width, page.rect.height) > 1500:
                raise ValueError('Слишком крупная страница')
            local = os.getenv('ESG_LOCAL_CHECKOUT') == '1'
            engine = (shutil.which('tesseract') if local else
                      str(Path(__file__).resolve().parent/'ocr'/'tesseract'))
            if engine and Path(engine).is_file():
                image = page.get_pixmap(dpi=145, colorspace=pymupdf.csGRAY).tobytes('png')
                env = {'OMP_THREAD_LIMIT': '1'}
                if not local:
                    env['LD_LIBRARY_PATH'] = str(Path(engine).parent)
                if os.getenv('TESSDATA_PREFIX'):
                    env['TESSDATA_PREFIX'] = os.environ['TESSDATA_PREFIX']
                text = subprocess.run([engine, 'stdin', 'stdout', '-l', 'rus'], input=image,
                                      env=env, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      timeout=16).stdout.decode('utf-8')
            else:
                layer = page.get_textpage_ocr(language='rus', dpi=145, full=True,
                                              tessdata=os.getenv('TESSDATA_PREFIX'))
                text = layer.extractText()
        return ' '.join(text.replace('\xad', '').split())


def certificate(body, mime, final, title, year):
    if (mime != 'application/pdf' or not body.startswith(b'%PDF-') or
            urlsplit(final).hostname not in {'rspp.ru', 'media.rspp.ru'}):
        raise ValueError('Не получено свидетельство РСПП')
    text = certificate_text(body)
    # Match the subject on the certificate itself, never just the linked title.
    names = CERTIFICATE.fullmatch(title)
    entity = short(names['entity']) if names else ''
    pattern = (r'(?P<kind>интегрированный(?: годовой)? отч[её]т|единый отч[её]т|'
               r'отч[её]т об устойчивом развитии|экологический отч[её]т|годовой отч[её]т) '
               r'(?P<entity>.{2,125}?) за '+str(year)+r' год прош[её]л процедуру общественного заверения'
               r' в Совете РСПП\b')
    match = re.search(pattern, text, re.I)
    if not match or not entity or not names or int(names['year']) != year:
        return None
    name = re.sub(r'^(?:группы(?: компаний)?|компании)\s+', '', match['entity'], flags=re.I)
    if short(_company(name)) != short(_company(entity)):
        return None
    expected = match['kind'].casefold().replace('ё', 'е')
    kind = {'отчет об устойчивом развитии':'ОУР', 'годовой отчет':'ГО',
            'экологический отчет':'ЭО'}.get(expected,'ИО')
    return dict(quote=match[0], report_type=kind, sha256=hashlib.sha256(body).hexdigest())


def public_assurance(reports, docs):
    """Certificates cover public assurance of a specific report, not its individual claims."""
    result = []
    for sid, src in docs.items():
        if not src.get('rspp_certificate'):
            continue
        year = int(src['event_period'])
        matches = [r for r in reports if int(r['year']) == year and
                   short(_company(r['company'])) == src['issuer'] and
                   r.get('report_type') == src.get('report_type')]
        verified = len(matches) == 1 and src.get('pdf_sha256')
        result.append(dict(year=year, assurance_type='public', status='yes' if verified else 'unknown',
                           report_id=matches[0]['report_id'] if verified else '', page=None,
                           url=src['url'], title=src['certificate_title'], scope='Общественное заверение отчёта',
                           conclusion='Заверение отчёта подтверждено свидетельством РСПП.' if verified else None,
                           pages_to_review=[], quote=src['content'], source_id=sid))
    return result


def same_issuer(registered, page, hit):
    """A reporting group and a subsidiary in the state register are not interchangeable."""
    from catalog import norm
    for record in page['content']:
        if str(record.get('id')) == hit.rsplit('/', 1)[1]:
            return norm(registered) == norm(re.sub(r'</?strong>', '', record.get('shortName') or ''))
    return False
