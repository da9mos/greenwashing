"""Per-statement follow-up and reproducible ingestion through the project's stage 03 agent."""
from collections import defaultdict,Counter
import argparse
import csv
import json
from pathlib import Path
import re
import tempfile
import zipfile
from urllib.parse import urldefrag
from research_register import load,save,REGISTER,PROJECT,rc,e
from flow_engine import local
from flow_local import annual_book

fc=rc.worker.factcheck
JOURNAL='Журналы'
PENDING='Внешняя проверка открыта'
PARTIAL='Внешняя проверка частичная'
LACK='Недостаточно данных'


def values(text):
    return {n.replace(' ','').replace(',','.') for n in e.NUMBER.findall(e.compact(text))
            if not e.YEAR.fullmatch(n)}


def focus(code,rows,source):
    """Use all blocks in all other available reports, including unselected tables."""
    lookup=defaultdict(list)
    index={}
    originals={}
    urls={row['report_id']:urldefrag(row['url'])[0] for row in rows}
    for report in load(PROJECT/'00_Отчёты/manifest.json'):
        rid=report['report_id']
        if report['company_id']!=code: continue
        report['repository_path']=str(PROJECT/report['repository_path'])
        for batch in rc.batches(report):
            for n,lines in batch.items():
                for k,text in lines.items():
                    originals[rid,k]=text
                    if len(text)<20: continue
                    ref=(rid,k)
                    words=e.tokens(text)
                    for word in words: lookup[word].append(ref)
                    index[ref]=(words,values(text),text,report['year'],n)
    for row in rows:
        if row['source_refs']:
            # Include very short cells and figure-only units as well.
            # Tables have adjacent values, signed deltas and inline footnotes.
            # Test literal magnitudes separately from sign, scope and denominator.
            raw=' '.join(originals[row['report_id'],k] for k in row['source_refs'])
            cells={n.replace(',','.') for n in re.findall(r'\d+(?:[.,]\d+)?',raw)}
            row['absent_numbers']=sorted(values(row['statement'])-values(raw)-cells)
            assert [e.digest(originals[row['report_id'],k]) for k in row['source_refs']]==row['blocks_sha256']
        statement=row['statement']
        words=e.tokens(statement)-e.tokens(row['company'])
        nums=values(statement)
        candidates=Counter(ref for w in sorted(words) for ref in lookup[w] if ref[0]!=row['report_id'])
        ranked=[]
        for ref,count in candidates.items():
            terms,figures,text,_,_=index[ref]
            exact=sorted(nums & figures)
            ratio=count/max(1,len(words | terms))
            if count>=3 and (ratio>=.32 or (exact and ratio>=.12)):
                ranked.append((ratio+.25*bool(exact),ref,exact))
        ids=[]
        when=e.now()
        for _,ref,exact in sorted(ranked,reverse=True)[:2]:
            rid,k=ref
            _,_,text,year,page=index[ref]
            url=urls[rid]+'#page='+str(page)
            snap=e.snapshot(url,row['company'],'Тематическое совпадение в другом отчёте эмитента.',
                year,f'{rid}, PDF с. {page}, блок {k}',text,url,when,independence='issuer',report_id=rid)
            if snap['id'] not in ids: ids.append(snap['id'])
            source[snap['id']]=snap
        yield row['id'],dict(id='F'+e.digest(row['id'])[:18],stage='disclosures',
            direction='support',query=statement,tool='Полнотекстовый поиск по другим отчётам компании',
            tool_ref=row['url'],searched_at=when,source_ids=ids,status='completed',
            outcome_note=f'Просмотрено других отчётов — {len(urls)-1}. Совпадений по словам и числам — {len(ranked)}. '
            'Совпадение формулировок само по себе не подтверждает результат.')


def review(base,path):
    code=path.stem
    out=base/'review'/code
    key=e.digest(Path(__file__).read_text()+path.read_text()+(base/'input'/path.name).read_text())
    if (out/'result.json').exists() and load(out/'result.json').get('key')==key:return
    packet=load(base/'input'/path.name)
    web=load(path)
    rows=packet['rows']
    byid={r['id']:r for r in rows}
    jobs={q['id']:q for q in web['searches']}
    sources={**packet['sources'],**web['sources']}
    follow=dict(focus(code,rows,sources))
    queries={k:sorted([packet['disclosures'][k],*(jobs[q] for q in web['claims'][k]),follow[k]],
                      key=lambda j:j['searched_at']) for k in byid}
    links={cid:[(sid,byid[other]) for sid,other in packet['links'][cid]] for cid in byid}
    reports=defaultdict(list)
    for row in rows:reports[row['report_id']].append(row)
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        folder=Path(tmp)
        for rid,items in reports.items():
            src=folder/'Вход'/(rid+'.json')
            save(src,dict(manifest={'report_id':rid},claims=items))
            fc.prepare(src,folder/'Очередь'/rid)
        exports=e.native_exports(rows,folder,folder,queries,sources,links,{cid:[] for cid in byid},lambda *_:None)
        assert set(exports)==set(byid)
        results={}
        with zipfile.ZipFile(out/'Пакеты.zip','w',zipfile.ZIP_DEFLATED,compresslevel=7) as z:
            for rid,items in reports.items():
                src=folder/'Вход'/(rid+'.json')
                z.write(src,'Вход/'+src.name)
                for i,row in enumerate(items,1):
                    cid=row['id']
                    response=folder/'Ответы'/rid/f'C{i:06}.r000001.json'
                    record=load(response)
                    assert record['quote']==row['quote'] and record['research_status']==exports[cid]['research_status']
                    z.write(response,response.relative_to(folder).as_posix())
                    results[cid]=dict(status=record['research_status'],reason=record['reason'],
                        verdict=record['verdict'],verified=record['source_review']['status'],
                        statement_sha256=e.digest(row['statement']),url=row['url'],
                        searches=web['claims'][cid],related=[sources[s]['locator'] for s in follow[cid]['source_ids']],
                        response=record['claim_id'],checked_at=record['checked_at'],absent=row.get('absent_numbers'))
        save(out/'result.json',dict(key=key,claims=results,searches=jobs))
        print(code,len(rows),Counter(x['status'] for x in results.values()),flush=True)


def run(base):
    for path in sorted((base/'web').glob('*.json')):
        review(base,path)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    run(args.out)
