"""Read physical pages, preserve source offsets in Markdown and cross-check an independent text layer."""
import os
from concurrent.futures import ThreadPoolExecutor
import subprocess
from pathlib import Path
import re
import unicodedata
from urllib.parse import urldefrag

import flow_pages
import pymupdf
import pypdfium2 as pdfium

from flow_engine import rc, register, RunError, write_json

MARK = re.compile(r'<!--\s*pdf_page\s*:', re.I)
BANNED = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]')
BREAK = re.compile(r'(?<=[.!?])\s+(?=[А-ЯЁA-Z][а-яёa-z]{2,}\b|\d{1,2}\s+[А-ЯЁA-Z]{2,}\b)')
TINY = re.compile(r'(?<=[а-яёА-ЯЁ])-\s*\n\s*(?=[а-яё])')


def plain(s):
    s = TINY.sub('', s.replace('\xad',''))
    return ' '.join(MARK.sub('pdf_page:', BANNED.sub('', s)).split())


def paragraphs(blocks):
    """Reunite a numbered note and its hanging indent on the next baseline only."""
    previous=None
    for block in blocks:
        if block[6]!=0:
            continue
        x,y,_,_,text=block[:5]
        if previous:
            left,top,_,bottom,head=previous[:5]
            height=bottom-top
            if (0<height<=25 and 0<=y-bottom<=height*.5 and 0<=x-left<=height*2
                    and re.match(r'^\s*\d{1,2}\s+[А-ЯЁA-Z]',head) and len(head)>65
                    and re.search(r'[а-яё]\s*$',head) and re.match(r'^\s*[а-яё]',text)):
                yield head.rstrip()+' '+text.lstrip()
                previous=None
                continue
            yield head
        previous=block
    if previous:
        yield previous[4]


def units(text):
    # Stable paragraph references allow the model to point to a sentence without retyping a number.
    for part in BREAK.split(plain(text)):
        while len(part)>1400:
            end = part.rfind(' ', 400,1400)
            end = 1400 if end<0 else end
            yield part[:end]
            part = part[end:].strip()
        if part:
            yield part


def folded(text):
    return re.sub(r'\W+', '', unicodedata.normalize('NFKC',text).casefold().replace('ё','е'))


OCR=Path(__file__).resolve().parent/'ocr'/'tesseract'


def recognise(image,language):
    """Only a raster is passed to the optional native recognizer, with a restricted environment."""
    try:
        result=subprocess.run([str(OCR),'stdin','stdout','-l',language],input=image,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=22,check=True,
            env={'LD_LIBRARY_PATH':str(OCR.parent),'OMP_THREAD_LIMIT':'1',
                 'TESSDATA_PREFIX':os.environ['TESSDATA_PREFIX']})
        return result.stdout.decode('utf-8').strip().split('\n\n')
    except (OSError,ValueError,subprocess.SubprocessError,KeyError):
        return None


def page_blocks(doc,notify,pool):
    # Keep MuPDF objects confined to the main thread. Queue only a bounded number of rasters.
    waiting=[]
    def resolve(item):
        n,blocks,method,future=item
        if future:
            found=future.result()
            if found is None:
                return n,blocks,'ocr_failed'
            if len(''.join(found))>len(''.join(blocks)):
                # Preserve native headings, particularly where a signed scan omits a page header.
                return n,blocks+found,'ocr'
            method='weak'
        return n,blocks,method
    for n,page in enumerate(doc,1):
        if n%25 == 1: notify(n)
        blocks = list(paragraphs(page.get_text('blocks', flags=0, sort=True)))
        method='text'
        future=None
        size=sum(len(x.strip()) for x in blocks)
        conclusion=size<500 and re.search(r'заключение\s+(?:независимого|совета|рспп)',plain(' '.join(blocks)),re.I)
        if size<24 or conclusion:
            try:
                dpi=max(35,min(165,int(2150*72/max(page.rect.width,page.rect.height,1))))
                if page.rect.width*page.rect.height*(dpi/72)**2 > 8_000_000: raise ValueError()
                if OCR.is_file():
                    pix=page.get_pixmap(dpi=dpi,colorspace=pymupdf.csGRAY)
                    future=pool.submit(recognise,pix.tobytes('pnm'),'rus' if conclusion else 'rus+eng')
                    del pix
                else:
                    ocr=page.get_textpage_ocr(language='rus+eng',dpi=dpi,full=True,tessdata=os.getenv('TESSDATA_PREFIX'))
                    detected=[b[4] for b in ocr.extractBLOCKS() if b[6]==0]
                    if len(''.join(detected))>len(''.join(blocks)):
                        blocks=blocks+detected
                        method='ocr'
            except (ValueError,RuntimeError,FileNotFoundError):
                method='ocr_failed'
        waiting.append((n,blocks,method,future))
        while waiting and (not waiting[0][-1] or waiting[0][-1].done() or len(waiting)>=6):
            yield resolve(waiting.pop(0))
    for item in waiting: yield resolve(item)


def convert(doc, source, md, notify):
    ledger, source_text = [], {}
    total = 0
    check = pdfium.PdfDocument(source)
    try:
        if len(doc) != len(check) or not 1 <= len(doc) <= 1500:
            raise RunError('Не удалось подтвердить число страниц отчёта.')
        with md.open('x',encoding='utf-8') as out, ThreadPoolExecutor(max_workers=2) as pool:
            out.write(f'# {md.stem} — Текст отчёта\n\n> Служебная информация о переносе. Нумерация по физическим страницам PDF.\n\n')
            for n,blocks,method in page_blocks(doc,notify,pool):
                paras=[v for b in blocks for v in units(b)]
                text='\n\n'.join(paras)
                total+=len(text)
                if len(text)>140000 or total>9000000:
                    raise RunError('Объём текста в отчёте превышает возможности обработки.')
                out.write(f'<!-- pdf_page: {n} -->\n<a id="pdf-page-{n}"></a>\n\n{text}\n\n')
                other=check[n-1]  # PDFium offsets start at zero; all stored references start at one.
                try:
                    tp=other.get_textpage()
                    try: independent=tp.get_text_bounded()
                    finally: tp.close()
                finally: other.close()
                source_text[n]=folded(independent)
                ledger.append({'page':n,'blocks':len(paras),'chars':len(text),'method':method,
                               'pdfium_chars':len(independent),'text_sha256':rc.digest(text),
                               'review':len(text)<24 or method!='text' or len(independent.strip())<24})
        if total < 80:
            raise RunError('Не удалось распознать текст в найденном PDF.')
        return ledger,source_text
    finally:
        check.close()


def process(found, name, job, progress, refresh=False):
    pdfdir=job/'pdf'
    pdfdir.mkdir(exist_ok=True)
    texts=job/'md'
    texts.mkdir()
    code=next((str(d.get('code')) for d in found if re.fullmatch('[A-Z0-9]{2,10}',str(d.get('code','')))),None)
    code=code or 'C'+rc.digest(name.casefold())[:7].upper()
    seen=set()
    proof, reviews = {}, {}
    total_pages=sum(d['pages'] for d in found)
    if total_pages > 4500:
        raise RunError('Найдено более 4 500 страниц. Для такого объёма требуется отдельная обработка.')
    done=0
    for d in sorted(found,key=lambda d:(d['year'],d['type'])):
        year,kind=int(d['year']),d['type']
        if year not in (2023,2024,2025) or kind not in ('ГО','ОУР','ЭО','ИО'):
            raise RunError('Нужно уточнить год или тип одного из отчётов.')
        pdf=Path(d['path'])
        if pdf.is_symlink() or not pdf.resolve().is_relative_to(job.resolve()):
            raise RunError('Не удалось проверить источник PDF.')
        sha=rc.base.sha(pdf)
        if sha in seen: continue
        seen.add(sha)
        rid=f'{code}-{year}-{kind}'
        if rid in reviews:
            raise RunError('За один год найдены разные редакции отчёта одного типа. Нужна сверка.')
        canonical=pdfdir/(rid+'.pdf')
        if pdf!=canonical: pdf.rename(canonical)
        path=texts/(rid+'.md')
        def update(n):
            progress(f'{year} год · страница {n} из {d["pages"]}',(done+n)/total_pages)
        with pymupdf.open(canonical) as doc:
            if len(doc)!=d['pages'] or doc.needs_pass or not doc.is_pdf:
                raise RunError('Не удалось открыть оригинал отчёта.')
            key=flow_pages.identity(__file__,OCR,sha,rid,len(doc))
            hit=None if refresh else flow_pages.read(key,len(doc))
            if hit:
                markdown,ledger,proof[rid]=hit
                path.write_text(markdown,encoding='utf8')
                progress(f'{year} год · PDF не изменился, сверены все страницы ({len(doc)})',
                         (done+len(doc))/total_pages)
            else:
                ledger,proof[rid]=convert(doc,canonical,path,update)
                if not any(p['method']=='ocr_failed' for p in ledger):
                    flow_pages.save(key,path,ledger,proof[rid])
        pymupdf.TOOLS.store_shrink(100)
        if register(job/'reports.json',path,code,name,year,kind,urldefrag(d['url'])[0])!=rid:
            raise RunError('Идентификаторы отчёта не совпали.')
        reviews[rid]={'pdf_sha256':sha,'pages':ledger,'source':d['url'],'reused_text':bool(hit)}
        done+=len(ledger)
    reports=rc.select(job/'reports.json',code)
    for r in reports:
        r['pdf_source_sha256']=reviews[r['report_id']]['pdf_sha256']
        r['visual_reference_count']=0
    write_json(job/'reports.json',reports)
    write_json(job/'pages.json',reviews)
    return reports,proof, reviews
