"""Run the pinned per-company batch export, using this job's fresh reviewed rows."""
import csv
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
import re
from types import SimpleNamespace
from urllib.parse import unquote,urlsplit
import xlsxwriter

from flow_engine import local,rc,write_json


@contextmanager
def index_during_research(job):
    """Prime this run's own page index in parallel with public HTTP searches."""
    env={k:os.environ[k] for k in ('PATH','LANG','PYTHONPATH','ESG_ENGINE','ESG_LOCAL_CHECKOUT','TMPDIR') if k in os.environ}
    process=subprocess.Popen([sys.executable,'-B',__file__,str(job)],env=env,
                             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        yield
        # run_local reopens the cache by SHA, regenerating any missing or invalid entries.
        process.wait(timeout=180)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def link(url,label):
    if len(url)>255:
        shortened=re.sub(r'(?:%[89a-f][0-9a-f])+',lambda m:unquote(m[0],errors='strict'),url,flags=re.I)
        if unquote(shortened)==unquote(url): url=shortened
    dest=urlsplit(url)
    if dest.scheme!='https' or not dest.netloc or '"' in url or '"' in label or len(url)>255:
        raise ValueError('Unsafe or unsupported HYPERLINK destination')
    return f'=HYPERLINK("{url}","{label}")'


def annual_book(data,folder,staging):
    """Portable implementation of build_company_excel.mjs for the Linux worker.
    Cached formula labels are required by the original verifier. Only controlled
    display labels and public HTTPS URLs can become formulas.
    """
    folder.mkdir()
    (folder/'CSV').mkdir()
    widths=[52,555,152,145,69,184,183,368,150]
    with xlsxwriter.Workbook(str(folder/(data['company']+'.xlsx')),
            {'strings_to_formulas':False,'strings_to_urls':False}) as wb:
        def fmt(**kwargs):
            return wb.add_format(dict(font_name='Arial',valign='vcenter',text_wrap=True,**kwargs))
        header=fmt(bg_color='#173754',font_color='#FFFFFF',align='center',bold=True,font_size=11)
        normal=fmt(font_color='#222222',font_size=10)
        middle=fmt(font_color='#222222',align='center',font_size=10)
        comment=fmt(bg_color='#F2F6FA',font_color='#536578',font_size=10)
        label=fmt(font_color='#1558AD',underline=1,align='center',font_size=10)
        for index,sheet in enumerate(data['sheets'],1):
            ws=wb.add_worksheet(sheet['title'])
            ws.hide_gridlines(2)
            ws.freeze_panes(1,0)
            for col,width in enumerate(widths):
                ws.set_column_pixels(col,col,width)
            ws.set_row_pixels(0,48)
            if sheet['rows']:
                ws.add_table(0,0,len(sheet['rows']),8,dict(name=f'Claims{index}',style='Table Style Light 1',
                    banded_rows=False,columns=[{'header':h,'header_format':header} for h in data['headers']]))
            else:
                ws.write_row(0,0,data['headers'],header)
            for n,row in enumerate(sheet['rows'],1):
                urls={2:sheet['links'][n-1],8:sheet['evidenceLinks'][n-1]}
                height=1
                for j,v in enumerate(row):
                    height=max(height,sum(1+len(s)*8//(widths[j]-14) for s in str(v).split('\n')))
                    if urls.get(j):
                        ws.write_formula(n,j,link(urls[j],v),label,v)
                    elif isinstance(v,str):
                        if len(v)>32767: raise ValueError('Excel cell limit')
                        ws.write_string(n,j,v,comment if j>=5 else normal if j==1 else middle)
                    else:
                        ws.write_number(n,j,v,middle)
                ws.set_row_pixels(n,min(536,max(40,20*height+16)))
            with (folder/'CSV'/(sheet['id']+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
                csv.writer(f,quoting=csv.QUOTE_ALL,lineterminator='\n').writerows([data['headers'],*sheet['rows']])


def export(reports, records, folder, job):
    """Delegate report audit, PDF index, comparisons, annual CSV and full readback to run_local."""
    output=folder/'Реестры'
    checked={c['id']:c for item in records.values() for c in item['claims'] if c['row_number']}
    original=local.records_for
    def with_evidence(*args):
        rows=original(*args)
        if {c['id'] for c in rows}!=set(checked):
            raise ValueError('The batch register and selected rows disagree')
        for row in rows:
            c=checked[row['id']]
            if row['quote']!=c['statement'] or row['pdf']!=c['source_url']:
                raise ValueError('Statement or source drift')
            row['cross_exact']=row['cross']
            row['cross']=row['cross']+'. '+c['cross_year']
            row['citation']='Цитата сверена с PDF' if c['review']['literal_pdfium'] else 'Сверить цитату в PDF'
            row['reason']=c['reason']
            row['status']=(local.checks.STATUSES['not_researched']
                           if c['verdict']=='Проверка не завершена' else c['verdict'])
            # Never present a legal-entity match or a topical mention as proof.
            if row['status']=='Подтверждено' and c.get('support_url'):
                url=c['support_url']
                if local.safe_source(url) and len(url)<=255 and '"' not in url:
                    row['external']=url
        return rows
    def current_run_only(*args):
        # A known report ID can also occur in the historical review_v3 sample.
        # Its statements do not belong to this job, even for an identical PDF.
        return {}, dict(research={}, linked_live_packets=0)

    saved=(rc.REGISTRY,rc.RESULTS,rc.write_book,local.records_for,local.prior_rows)
    try:
        # CLI's batch registry uses string years for cross-year joins.
        rc.REGISTRY=job/'batch-registry.json'
        write_json(rc.REGISTRY,[dict(r,year=str(r['year'])) for r in reports])
        rc.RESULTS=folder.parent
        rc.write_book=annual_book
        local.records_for=with_evidence
        local.prior_rows=current_run_only
        local.run(SimpleNamespace(company=[reports[0]['company_id']],output=output,pdf_dir=job/'pdf',
                                  cache=job/'index',research=[],library=None,data_only=False))
    finally:
        rc.REGISTRY,rc.RESULTS,rc.write_book,local.records_for,local.prior_rows=saved
    summary=json.loads((output/'Сводка.json').read_text())
    summary.update(reviewed_by_job=len(checked), model_checks='../Источники/calls.json',
                   open_verdicts=sum(c['verdict'] in ('Недостаточно данных','Требуется ручная сверка','Проверка не завершена')
                                     for c in checked.values()))
    write_json(output/'Сводка.json',summary)
    write_json(output/'Контроль.json',local.verify(output))
    name=reports[0]['company']
    return output/name/(name+'.xlsx')


if __name__=='__main__':
    job=Path(sys.argv[1])
    cache=job/'index'
    cache.mkdir(exist_ok=True)
    for report in json.loads((job/'reports.json').read_text()):
        local.pdf_index.extract((report,job/'pdf',cache))
        local.pdf_index.pymupdf.TOOLS.store_shrink(100)
