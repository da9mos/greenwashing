"""Run the stage 03 search plan over the saved public register. No API key or chat input."""
import argparse
from collections import Counter,defaultdict
from concurrent.futures import ThreadPoolExecutor,as_completed
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import threading
from urllib.parse import urlsplit

import pymupdf
import evidence as e
from flow_engine import rc
from flow_pdf import folded
from catalog import short

SITE=Path(__file__).resolve().parent.parent
PROJECT=SITE.parents[1]
REGISTER=PROJECT/'04_Итоги_проверки/Реестры'
def load(p):
    return json.loads(p.read_bytes())

def save(p,obj):
    p.parent.mkdir(exist_ok=True,parents=True)
    temp=p.with_suffix('.tmp')
    temp.write_text(json.dumps(obj,ensure_ascii=False,sort_keys=True),encoding='utf8')
    temp.replace(p)


def repair(row,pdf,queue):
    item=queue.get(row['id'])
    if not item:return
    rid=item['report_id']
    page=int(item['cited_page'])
    before=row['quote']
    with pymupdf.open(pdf/(rid+'.pdf')) as doc:
        word=item['word_for_review']
        if word:
            suffix=re.search(r'\w+$',before)[0]
            assert word.casefold().startswith(suffix.casefold())
            corrected=before+word[len(suffix):]
            assert any(folded(corrected) in folded(doc[page-1].get_text(sort=s)) for s in (False,True))
            citation='Конец слова восстановлен по PDF. Приведён фрагмент страницы.'
        else:
            assert row['id']=='MVDK-2023-003'
            left,header=before.split('систе-25 ')
            right=header.split('ИНВЕСТИЦИОННАЯ ДЕЯТЕЛЬНОСТЬ мы ')[1]
            assert folded(left+'систе') in folded(doc[28].get_text())
            assert folded('мы '+right) in folded(doc[29].get_text())
            corrected=left+'системы '+right
            page=29
            citation='Сверено по PDF, с. 29–30. Удалён колонтитул между страницами.'
    row.update(quote=corrected,source=f'{rid}, с. {page}',citation=citation,
               pdf=row['pdf'].split('#')[0]+'#page='+str(page))


def corrections(items,pdf):
    path=REGISTER.parent/'Корпус_2023–2025/Очередь_сверки_цитат.csv'
    with path.open(encoding='utf-8-sig') as f:
        queue={q['claim_id']:q for q in csv.DictReader(f,delimiter=';')}
    for row in items:
        if 'обрывается' in row['citation'] or row['citation']=='Сверить цитату в PDF':
            repair(row,pdf,queue)


def prepare_rows(out,pdf):
    items=load(REGISTER/'Реестр.json')
    corrections(items,pdf)
    assert len(items)==len({x['id'] for x in items})==load(REGISTER/'Сводка.json')['claims']
    reports={r['report_id']:r for r in load(PROJECT/'00_Отчёты/manifest.json')}
    originals={x['id']:x for p in (PROJECT/'Результаты/Газпром/Данные').glob('*.json')
               for x in load(p)['claims'] if x['row_number']}
    by_report=defaultdict(list)
    groups=defaultdict(list)
    for x in items:
        rid,num=x['source'].rsplit(', с. ',1)
        assert rid in reports and reports[rid]['company_id']==x['code']
        by_report[rid].append((int(num),x))
    for rid,values in sorted(by_report.items(),key=lambda item:-len(item[1])):
        r=reports[rid]
        md=PROJECT/r['repository_path']
        r['repository_path']=str(md)
        blocks={n:lines for group in rc.batches(r) for n,lines in group.items()}
        raw_pages={p['page']:p for p in rc.base.load_pages(md)[0]}
        with pymupdf.open(pdf/(rid+'.pdf')) as doc:
            assert len(doc)==len(blocks)==r['physical_pages']
            pdf_text={}
            for n,x in values:
                if n not in pdf_text:
                    pdf_text[n]=[folded(doc[n-1].get_text(sort=order)) for order in [False,True]]
                stated=x['quote']
                refs=originals[x['id']]['refs'] if x['origin']=='register' else []
                parts=[blocks[int(ref.split('.')[0])][ref] for ref in refs]
                wording=parts[0] if parts else stated
                md_text=folded(' '.join(blocks[n].values()))
                md_ok=folded(wording) in md_text or folded(wording) in folded(str(raw_pages[n].get('text','')))
                pdf_ok=any(folded(wording) in t for t in pdf_text[n])
                if x['id']=='MVDK-2023-003' and n==29:
                    left,right=wording.split('системы водоотведения')
                    pdf_ok=(folded(left+'систе') in folded(doc[28].get_text()) and
                            folded('мы водоотведения'+right) in folded(doc[29].get_text()))
                exact=bool(md_ok or pdf_ok) and 'обрывается' not in x['citation'] and not refs
                if refs:
                    # Source blocks are available separately. The public sentence is a paraphrase.
                    assert all(folded(text) in folded(' '.join(blocks[int(ref.split('.')[0])].values()))
                               for text,ref in zip(parts,refs))
                row=dict(id=x['id'],report_id=rid,year=x['year'],page=n,pages=len(doc),company=x['company'],
                         quote=wording,statement=stated,url=x['pdf'],block=x['theme'],type=x['kind'],
                         citation=x['citation'],verified_md=md_ok,verified_pdf=pdf_ok,source_refs=refs,
                         blocks_sha256=[sha256(p.encode()).hexdigest() for p in parts],
                         checks=[] if exact else ['Сверить полный контекст исходной страницы'])
                row['topic']=e.subject(row)
                groups[x['code']].append(row)
        pymupdf.TOOLS.store_shrink(100)
    for code,rows in groups.items():
        disclosures,sources,links=e.disclosures(rows,rows)
        save(out/'input'/(code+'.json'),dict(rows=rows,disclosures=disclosures,sources=sources,
            links={cid:[(s,r['id']) for s,r in refs] for cid,refs in links.items()}))
    print('input',len(items),len(groups),'reports',len(by_report))


def retry(out):
    # Retain prior attempts. Repeat only affected claim groups in the correct stage order.
    gate=threading.BoundedSemaphore(2)
    base=e.read_public
    def limited(url,**kwargs):
        with gate:
            return base(url,**kwargs)
    e.read_public=limited
    for path in sorted((out/'web').glob('*.json')):
        data=load(path)
        index={j['id']:j for j in data['searches']}
        def missing(cid):
            done=[index[k] for k in data['claims'][cid] if index[k]['status']=='completed']
            return (not {'identity','topic'}<={q.get('scope') for q in done}
                    or not set(rc.worker.factcheck.RISK_CATEGORIES)<={q.get('category') for q in done}
                    or not {sid for q in done if q['stage']=='media' for sid in q['source_ids']}
                    <={q.get('media_id') for q in done if q['stage']=='primary'})
        rows=[r for r in load(out/'input'/path.name)['rows'] if missing(r['id'])]
        if not rows:continue
        print('RETRY',path.stem,len(rows),flush=True)
        queries,docs,jobs=e.research(rows,short(rows[0]['company']),lambda *_:None)
        backup=out/'history'/path.stem/(e.digest(path.read_text())+'.json')
        save(backup,data)
        prefix='R'+backup.name[:8]
        for job in jobs:job['id']=prefix+job['id']
        for cid,group in queries.items():
            # Keep the whole prior search separately, including all its positive matches.
            # Only failed attempts precede a fresh ordered set in the new packet.
            data['claims'][cid]=[k for k in data['claims'][cid] if index[k]['status']=='blocked']+[q['id'] for q in group]
        data['sources'].update(docs)
        data['searches'].extend(jobs)
        save(path,data)
    e.read_public=base


def collect(out):
    # Bound simultaneous reads for each independent public catalogue across companies.
    gates={host:threading.BoundedSemaphore(4 if host=='www.cbr.ru' else 3) for host in e.NAMES}
    base=e.read_public
    def limited(url,**kwargs):
        with gates[urlsplit(url).hostname]:
            return base(url,**kwargs)
    e.read_public=limited
    def one(path):
        target=out/'web'/path.name
        payload=load(path)
        rows=payload['rows']
        if target.exists():
            assert set(load(target)['claims'])==set(r['id'] for r in rows)
            return
        company=short(rows[0]['company'])
        def progress(s):
            if 'запросы' not in s: print(path.stem,e.now(),s)
        q,docs,jobs=e.research(rows,company,progress)
        data=dict(searches=jobs,sources=docs,claims={k:[s['id'] for s in v] for k,v in q.items()})
        save(target,data)
        print('SAVED',path.stem,len(rows),Counter(j['status'] for j in jobs),len(docs))
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            todo=sorted((out/'input').glob('*.json'),key=lambda p:-p.stat().st_size)
            for future in as_completed(pool.submit(one,p) for p in todo):future.result()
    finally:
        e.read_public=base


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('out',type=Path)
    parser.add_argument('--pdf',type=Path)
    parser.add_argument('--retry', action='store_true')
    args=parser.parse_args()
    if args.retry:
        retry(args.out)
        raise SystemExit
    if args.pdf:prepare_rows(args.out,args.pdf)
    collect(args.out)
