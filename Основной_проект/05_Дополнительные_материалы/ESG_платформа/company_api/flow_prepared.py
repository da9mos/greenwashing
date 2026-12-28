"""Replay a local --prepare input without a second, possibly different, catalogue lookup."""
import hashlib
import json
from pathlib import Path
import re
import shutil

from flow_engine import RunError
import discovery


def signature(job, name, registered, extra):
    """Bind the choices, including source URLs, to the exact ordered registry."""
    args = json.dumps([name, registered, list(extra)], ensure_ascii=False).encode()
    return hashlib.sha256(args + b'\0' + (job/'reports.json').read_bytes()).hexdigest()


def restore(review, job, name, registered, extra):
    source = Path(review).resolve().parent
    if (source.parent != job.resolve().parent or not re.fullmatch('[0-9a-f]{32}', source.name)
            or not (source/'state.json').is_file()):
        return None
    state = json.loads((source/'state.json').read_bytes())
    if state.get('status')!='prepared' or 'input_signature' not in state:
        return None
    if (state.get('query') != name or state['input_signature'] != signature(source, name, registered, extra)):
        raise RunError('Не совпали компания, параметры запуска или список отчётов. Повторите подготовку.')
    found = []
    folder = job/'download'
    folder.mkdir()
    for r in json.loads((source/'reports.json').read_bytes()):
        rid = r['report_id']
        if (not re.fullmatch(r'[A-Z0-9]{2,10}-202[345]-(?:ГО|ИО|ОУР|ЭО)', rid)
                or rid != f"{r['company_id']}-{r['year']}-{r['report_type']}"):
            raise RunError('Неверная ссылка на подготовленный отчёт.')
        pdf = source/'pdf'/(rid+'.pdf')
        if pdf.resolve()!=pdf or not pdf.is_file():
            raise RunError('Отсутствует оригинал PDF. Повторите подготовку.')
        dst = folder/pdf.name
        shutil.copyfile(pdf, dst)
        with dst.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if digest != r['pdf_source_sha256']:
            raise RunError('После подготовки изменился PDF. Повторите подготовку.')
        url = r['pdf_source_url']
        discovery._target(url)
        title = next((i.get('title') for i in state.get('reports', [])
                      if i.get('year') == r['year'] and i.get('type') == r['report_type']
                      and i.get('url') == url), None)
        if not title:
            raise RunError('Не совпала карточка подготовленного отчёта. Повторите подготовку.')
        found.append(dict(company=r['company'], code=r['company_id'], title=title, url=url,
                          pages=r['physical_pages'], year=r['year'], type=r['report_type'],
                          sha256=digest, path=str(dst)))
    return found, state['omissions']
