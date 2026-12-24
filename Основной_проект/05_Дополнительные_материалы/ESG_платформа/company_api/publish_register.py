"""Assemble a new release in an empty directory. No modification of the input corpus."""
import argparse
import csv
from collections import Counter
import shutil
from pathlib import Path
import zipfile
from flow_engine import local,write_json
from flow_local import annual_book
from register_review import REGISTER,PROJECT,load,e,JOURNAL,PENDING,PARTIAL,LACK
from research_register import corrections

# Human-readable reconciliation of specific passages, kept separate from the automatic verdict.
NOTES={
    'GAZP-2023-ОУР-4f0245985e8b93':('Расхождение в архиве — к ручной сверке',
        'На с. 65 плана на 2024 год указаны 306 межпоселковых газопроводов, 3 790,7 км, более 69 тыс. домовладений и 314 котельных. '
        'В отчёте за 2024 год на с. 77 у «Газпром межрегионгаза» указаны 272 газопровода, 3,04 тыс. км, 59,8 тыс. домовладений и 288 котельных. '
        'Разница по числу газопроводов — 34. Требуется сверить охват программы и изменения плана.',
        'https://sustainability.gazpromreport.ru/2024/regional-social-and-economic-development/initial-and-further-gas-infrastructure-expansion/'),
    'GAZP-2023-ОУР-600d04a180ddcd':('Срок впереди',
        'Ориентир к 2030 году относится к технически возможной газификации. В сообщении о программе этот срок указан. Оценить выполнение за 2030 год пока нельзя.',
        'https://www.gazprommap.ru/official/news/detail/item/2765/'),
    'GAZP-2023-016':(LACK,
        'В экологическом отчёте за 2023 год на с. 51 также указано снижение удельных выбросов на 5,45 % к 2018 году. Это ещё одно раскрытие эмитента. Для независимой проверки нужны исходные величины в одинаковом периметре.',
        'https://draga.ru/wp-content/uploads/2024/06/gazprom-environmental-report-2023-ru.pdf#page=51')
}


def publish(base,out,pdf):
    if out.exists() and any(out.iterdir()):raise FileExistsError(out)
    dest=out/JOURNAL
    dest.mkdir(exist_ok=True,parents=True)
    reports=load(PROJECT/'00_Отчёты/manifest.json')
    rows=load(REGISTER/'Реестр.json')
    summary=load(REGISTER/'Сводка.json')
    originals={r['id']:dict(r) for r in rows}
    corrections(rows,pdf)
    codes=sorted({x['code'] for x in rows})
    statuses=Counter()
    operations=Counter()
    links=set()
    corrected=related=0
    for code in codes:
        folder=base/'review'/code
        results=load(folder/'result.json')
        current=[r for r in rows if r['code']==code]
        assert {x['id'] for x in current}==set(results['claims'])
        with zipfile.ZipFile(folder/'Пакеты.zip') as z:
            assert not z.testzip()
            assert sum(p.startswith('Ответы/') for p in z.namelist())==len(current)
        shutil.copyfile(folder/'Пакеты.zip',dest/(code+'.zip'))
        for j in results['searches'].values():
            operations[j['status']]+=1
            links.update(j.get('opened',[]))
        for r in current:
            cid=r['id']
            data=results['claims'][cid]
            assert data['statement_sha256']==e.digest(r['quote']) and data['url']==r['pdf'],cid
            statuses[data['status']]+=1
            if data['related']: related+=1
            if r['quote']!=originals[cid]['quote']:
                corrected+=1
                data['original']={k:originals[cid][k] for k in ('quote','citation','source','pdf')}
            if r['status']==PENDING or r.get('auto_review'):
                r['auto_review']=True
                r['status']=LACK if data['status']=='complete' else PARTIAL
                r['reason']=data['reason']
                if data['related'] and not data['absent']:
                    r['reason']+=' Похожий фрагмент — '+data['related'][0]+'.'
                if cid in NOTES:
                    r['status'],r['reason'],r['external']=NOTES[cid]
                    data['reconciliation']={'reason':r['reason'],'url':r['external']}
            r['research_status']=data['status']
            r['source_review']=data['verified']
            r['journal']=f'{JOURNAL}/{code}.json'
        write_json(dest/(code+'.json'),results)
        group=[r for r in reports if r['company_id']==code]
        data=local.workbook(group,current)
        annual_book(data,out/data['company'],None)
        for sheet in data['sheets']:
            path=out/data['company']/'CSV'/(sheet['id']+'.csv')
            with path.open('w',encoding='utf-8-sig',newline='') as f:
                wr=csv.writer(f,quoting=csv.QUOTE_ALL,lineterminator='\n')
                wr.writerow(data['headers'])
                for i,record in enumerate(sheet['rows']):
                    fields=record.copy()
                    fields[2]=sheet['links'][i]
                    fields[8]=sheet['evidenceLinks'][i] or '—'
                    wr.writerow(fields)
    if not summary.get('baseline'):
        summary['baseline']={k:summary[k] for k in ('research','linked_live_packets','claim_statuses','unresolved_quotes')}
    summary.update(research=dict(statuses),linked_live_packets=sum(statuses.values()),
        claim_statuses=dict(Counter(r['status'] for r in rows)),
        unresolved_quotes=sum(local.needs_review(r['citation']) for r in rows),
        source_review=dict(Counter(r['source_review'] for r in rows)),requests=dict(operations),
        documents_opened=len(links),related_disclosures=related,
        corrected_quotes=corrected or summary.get('corrected_quotes',0))
    write_json(out/'Реестр.json',rows)
    write_json(out/'Сводка.json',summary)
    with (REGISTER/'Сводка.csv').open(encoding='utf-8-sig',newline='') as f:
        years=list(csv.reader(f))
    with (out/'Сводка.csv').open('w',encoding='utf-8-sig',newline='') as f:
        wr=csv.writer(f,lineterminator='\n')
        wr.writerow(years[0][:9]+['Поиск завершён','Поиск неполный','Недостаточно данных','Требуется сверка формулировки'])
        for year in years[1:]:
            group=[x for x in rows if x['code']==year[0] and str(x['year'])==year[2]]
            assert len(group)==int(year[5])
            complete=sum(x['research_status']=='complete' for x in group)
            wr.writerow(year[:9]+[complete,len(group)-complete,sum(x['status']==LACK for x in group),
                                   sum(x['source_review']!='verified' for x in group)])
    print(summary['requests'],summary['research'],summary['claim_statuses'],summary['source_review'],corrected,related,len(links))
    print(local.verify(out))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('work',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--pdf',type=Path,required=True)
    args=parser.parse_args()
    publish(args.work,args.output,args.pdf)
