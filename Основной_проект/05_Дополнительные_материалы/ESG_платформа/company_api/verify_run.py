"""Compare a downloaded package against the pinned engine, including native Node XLSX/CSV export."""
from pathlib import Path
import argparse
from contextlib import closing
import csv
import hashlib
import json
import tempfile
from zipfile import ZipFile
from openpyxl import load_workbook
from flow_engine import rc,sources,local


def load(path):
    return json.loads(path.read_bytes())


def check(archive,excel,node=False,pdf=None):
    with tempfile.TemporaryDirectory() as work:
        tmp=Path(work)
        directory=tmp/'data'
        with ZipFile(archive) as z:
            assert len(z.namelist())==len(set(z.namelist()))
            assert all(not Path(f).is_absolute() and '..' not in Path(f).parts for f in z.namelist())
            assert sum(i.file_size for i in z.infolist())<400_000_000
            assert z.testzip() is None
            z.extractall(directory)
        folder,=directory.iterdir()
        audit=folder/'Проверка'
        orig=folder/'Источники'
        hashes=load(folder/'sha256.json')
        assert hashes=={str(p.relative_to(folder)):hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in folder.rglob('*') if p.is_file() and p!=folder/'sha256.json'}
        assert (folder/'Реестры'/folder.name/(folder.name+'.xlsx')).read_bytes()==excel.read_bytes()
        assert local.verify(folder/'Реестры')==load(folder/'Реестры'/'Контроль.json')
        assert load(orig/'engine.json')==sources
        registry=load(orig/'reports.json')
        ledger=load(orig/'pages.json')
        pages=reused=0
        assert set(ledger)=={r['report_id'] for r in registry}
        for r in registry:
            dep=folder/r['repository_path']
            rid=r['report_id']
            assert dep.resolve().is_relative_to(folder.resolve())
            assert rc.base.sha(dep)==r['packaged_md_sha256']
            r['repository_path']=str(dep)
            assert ledger[rid]['pdf_sha256']==r['pdf_source_sha256']
            assert [x['page'] for x in ledger[rid]['pages']]==list(range(1,r['physical_pages']+1))
            sections=dep.read_text(encoding='utf8').split('<!-- pdf_page: ')
            assert len(sections)==r['physical_pages']+1
            for n,entry in enumerate(ledger[rid]['pages'],1):
                marker=f'{n} -->\n<a id="pdf-page-{n}"></a>\n\n'
                assert sections[n].startswith(marker) and sections[n].endswith('\n\n')
                text=sections[n][len(marker):-2]
                assert len(text)==entry['chars'] and rc.digest(text)==entry['text_sha256']
            if ledger[rid].get('reused_text'):
                reused+=r['physical_pages']
            pages+=r['physical_pages']
        assert reused==load(audit/'summary.json').get('text_pages_reused',0)
        records=rc.load_results(registry,directory)
        data=rc.workbook_input(registry,records)
        rows=[c for r in records.values() for c in r['claims'] if c['row_number']]
        assert all(r==load(folder/'Данные'/(k+'.json')) for k,r in records.items())
        displayed=load(audit/'presentation.json')
        assert {c['id'] for c in rows}=={p['atom_id'] for p in displayed}
        assert len(rows)==len(displayed)==load(audit/'summary.json')['claims']
        assert load(audit/'scorecard.json')['index_score']==load(audit/'summary.json')['score']
        from iteration3_scorecard import APPROVED_INDEX_CONFIG, compute_company_scorecard
        labels={'Подтверждено':'supported','Противоречит фактам':'contradicted','Декларация':'declarative'}
        preds=[dict(id=p['atom_id'],label=labels.get(p['verdict'],'open')) for p in displayed]
        goals=[dict(claim_id=p['atom_id'],cross_year=p['cross_year'],
                    status={'Подтверждено':'achieved','Противоречит фактам':'missed'}.get(p['verdict'],'open'))
               for p in displayed if p['type']=='обязательство']
        recalculated=compute_company_scorecard(registry[0]['company_id'],predictions=preds,dynamics_rows=goals,
                    weights=APPROVED_INDEX_CONFIG['weights'], scale_mode=APPROVED_INDEX_CONFIG['scale_mode'],
                                     external_facts=None,assurance_rows=load(audit/'assurance.json') or None)
        assert json.loads(json.dumps(recalculated))==load(audit/'scorecard.json')
        if pdf:
            import pymupdf
            import pypdfium2 as pdfium
            from flow_pdf import folded
            import flow_tables
            from collections import Counter
            counters=Counter()
            for r in registry:
                rid=r['report_id']
                path=pdf/(rid+'.pdf')
                assert rc.base.sha(path)==r['pdf_source_sha256']
                with pymupdf.open(path) as a, pdfium.PdfDocument(path) as b:
                    assert len(a)==len(b)==r['physical_pages']
                    lines={n:items for batch in rc.batches(r) for n,items in batch.items()}
                    for c in records[rid]['claims']:
                        if not c['row_number']: continue
                        n=c['page']-1
                        q=folded(c['exact_quote'])
                        text=folded(a[n].get_text())
                        with closing(b[n]) as p, closing(p.get_textpage()) as layer:
                            proof=folded(layer.get_text_bounded())
                            seen=q in proof
                        if c.get('table'):
                            cells=flow_tables.scan(a[n],r,lines[n+1],proof)
                            cell=cells[rid,c['refs'][0]]
                            for key in ('metric','boundary','unit','standard','columns','statement','header','pdf'):
                                assert cell[key]==c['table'][key]
                            assert c['statement']==cell['statement']
                            counters['table_cells']+=1
                        assert seen==c['review']['literal_pdfium']
                        counters['PDFium']+=int(seen)
                        counters['MuPDF']+=int(q in text)
                        counters['checked']+=1
                        counters['numbers_missing']+=int(c['pdf_number_check']=='unresolved')
            print('Source PDFs',dict(counters))
        lookup={r['report_id']:r for r in registry}
        from flow_pdf import folded
        blocks={rid:{k:v for batch in rc.batches(r) for page in batch.values() for k,v in page.items()}
                for rid,r in lookup.items()}
        decisions=load(orig/'decisions.json')
        assert len(decisions)==len({(d['report_id'],d['ref']) for d in decisions})
        assert len(decisions)==sum(r['model_ids'] for r in load(orig/'calls.json')['requests'])
        positions={(rid,c['refs'][0]):c for rid,record in records.items() for c in record['claims']}
        for item in decisions:
            rid,ref=item['report_id'],item['ref']
            assert folded(item['anchor']) in folded(blocks[rid][ref])
            if item.get('outcome') in ('archive','review'):
                claim=positions[rid,ref]
                assert item['claim_id']==claim['id'] and item['row']==claim['row_number']
                assert item['outcome']==claim['decision']['action'] and item['basis']==claim['decision']['basis']
            elif item.get('outcome')=='duplicate':
                prior=item['same_page_ref']
                assert (rid,prior) in positions and prior.split('.')[0]==ref.split('.')[0]
            elif item.get('outcome')=='excluded':
                assert item['code']=='X'
        for info in (folder,audit/'Заключения'):
            if not info.exists():continue
            book=load_workbook(info/(folder.name+'.xlsx'))
            assert book.sheetnames==[s['title'] for s in data['sheets']]
            for sheet in data['sheets']:
                ws=book[sheet['title']]
                assert ws.max_row-1==len(sheet['rows'])
                with (info/'CSV'/(sheet['id']+'.csv')).open(encoding='utf-8-sig',newline='') as f:
                    values=list(csv.reader(f,delimiter=';' if info.name=='Заключения' else ','))
                assert [[str(v or '') for v in row] for row in ws.values]==values
                if info==folder:
                    assert values==[data['headers']]+[list(map(str,row)) for row in sheet['rows']]
                for n,url in enumerate(sheet['links'],2):
                    assert ws.cell(n,2 if info.name=='Заключения' else 3).hyperlink.target==url
            book.close()
        if node:
            staging=tmp/'runtime'
            staging.mkdir()
            native=tmp/'native'
            rc.write_book(data,native,staging)
            reference=load_workbook(native/(folder.name+'.xlsx'))
            for sheet in data['sheets']:
                ws=reference[sheet['title']]
                rel='CSV/'+sheet['id']+'.csv'
                assert (native/rel).read_bytes()==(folder/rel).read_bytes()
                for n,url in enumerate(sheet['links'],2):
                    assert url in ws.cell(n,3).value
                    assert [ws.cell(n,i).value for i in (1,2,4,5,6,7,8,9)]==[sheet['rows'][n-2][i-1] for i in (1,2,4,5,6,7,8,9)]
            reference.close()
            # Also validate the checked book against the separate GitHub batch writer.
            batch=folder/'Реестры'
            final=load(batch/'Реестр.json')
            layout=local.workbook(registry,final)
            compare=tmp/'checked-native'
            local.export((layout,compare))
            for sheet in layout['sheets']:
                rel='CSV/'+sheet['id']+'.csv'
                assert (compare/rel).read_bytes()==(batch/folder.name/rel).read_bytes()
            first=load_workbook(compare/(folder.name+'.xlsx'),data_only=False)
            actual=load_workbook(excel,data_only=False)
            assert actual.sheetnames==first.sheetnames
            for title in actual.sheetnames:
                assert list(actual[title].values)==list(first[title].values)
            actual.close()
            first.close()
        calls=load(orig/'calls.json')
        print('OK',len(hashes),'hashes',pages,'pages',len(rows),'rows',len(data['sheets']),'years')
        print('model selections',[(x['model_ok'],x['model_ids'],x['rejected']) for x in calls['requests']])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('excel',type=Path)
    parser.add_argument('--node',action='store_true')
    parser.add_argument('--pdf',type=Path)
    args=parser.parse_args()
    check(args.archive,args.excel,args.node,args.pdf)
