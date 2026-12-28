"""Native register + portable annual books, with independent readback before publication."""
import csv
import hashlib
import flow_local
import json
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.parse import quote, urlsplit
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from flow_engine import rc, final_export, REVISION, write_json, sources, PROJECT


def write_book(data, folder, staging=None):
    """Linux equivalent of build_company_excel.mjs. Use hyperlinks, never execute a cell as a formula."""
    workbook=Workbook()
    workbook.remove(workbook.active)
    (folder/'CSV').mkdir(parents=True,exist_ok=True)
    register=len(data['headers'])==9
    path=folder/(data['company']+'.xlsx')
    for sheet in data['sheets']:
        ws=workbook.create_sheet(sheet['title'])
        ws.freeze_panes='A2'
        ws.sheet_view.showGridLines=False
        widths=[58,555,155,141,80,156,142,194,154] if register else [45,520,140,60,145,530]
        if register and not staging:
            widths=[52,555,152,145,69,184,183,368,230]
        for col,width in enumerate(widths,1):
            ws.column_dimensions[get_column_letter(col)].width=width/7
        rows=[data['headers'],*sheet['rows']]
        with (folder/'CSV'/(sheet['id']+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.writer(f,delimiter=',' if register else ';',quoting=csv.QUOTE_ALL,lineterminator='\n')
            for n,row in enumerate(rows,1):
                writer.writerow(row)
                lines=1
                for col,value in enumerate(row,1):
                    cell=ws.cell(n,col,value)
                    if isinstance(value,str):
                        cell.data_type='s'
                    url=None
                    if n>1 and register:
                        if col==3: url=sheet['links'][n-2]
                        if col==9 and sheet.get('sources'): url=sheet['sources'][n-2]
                    if n>1 and not register and col==2:
                        cite=sheet['citations'][n-2]
                        url=cite['quote_url']+'#page='+str(cite['pages'][0])
                    if url and urlsplit(url).scheme=='https' and len(url)<2048:
                        cell.hyperlink=url
                    cell.font=Font(name='Arial',size=11 if n==1 else 10,color='FFFFFF' if n==1 else '1558AD' if url else '222222',
                                   bold=n==1,underline='single' if url else None)
                    color='173754' if n==1 else ('F2F6FA' if register and col>=6 and staging else
                                                 'F3FAF8' if n%2==0 and not staging else 'FFFFFF')
                    cell.fill=PatternFill('solid',fgColor=color)
                    cell.alignment=Alignment(wrap_text=True,vertical='center',horizontal='center' if
                        col==1 or (register and (n==1 or 3<=col<=7)) else 'left')
                    lines=max(lines,sum(1+len(s)*9//widths[col-1] for s in str(value).split('\n')))
                ws.row_dimensions[n].height=40 if n==1 else min(400,18*lines+20)
        if sheet['rows']:
            table=Table(displayName='Claims'+str(len(workbook.worksheets)),ref=ws.dimensions)
            table.tableStyleInfo=TableStyleInfo(name='TableStyleLight1',showRowStripes=False)
            ws.add_table(table)
    workbook.save(path)
    if not register:
        payload=folder/'workbook.json'
        write_json(payload,data)
        subprocess.run([sys.executable,'-B',str(PROJECT/'04_Итоги_проверки'/'annotate_company_workbook.py'),
                        str(path),str(payload)],check=True,timeout=60)
    check=load_workbook(path)
    try:
        assert check.sheetnames==[s['title'] for s in data['sheets']]
        for sheet in data['sheets']:
            ws=check[sheet['title']]
            rows=[data['headers'],*sheet['rows']]
            assert [[c.value if c.value is not None else '' for c in r] for r in ws.rows]==rows
            assert not any(c.data_type=='f' for r in ws.rows for c in r)
            if register:
                for n,url in enumerate(sheet['links'],2):
                    assert ws.cell(n,3).hyperlink.target==url
            with (folder/'CSV'/(sheet['id']+'.csv')).open(encoding='utf-8-sig',newline='') as f:
                assert list(csv.reader(f,delimiter=',' if register else ';'))==[list(map(str,r)) for r in rows]
    finally:
        check.close()
    return path


def publish(reports, records, job):
    out=job/'Результаты'
    folder=out/reports[0]['company']
    original=rc.write_book
    try:
        rc.write_book=write_book
        rc.publish(reports,records,out)
    finally:
        rc.write_book=original
    if rc.load_results(reports,out)!=records:
        raise ValueError('Rebuild mismatch')
    rc.prepare_queue(reports,out,folder/'Очередь')
    return folder


def checked(reports,records,folder,job,warnings):
    expected=sum(1 for rec in records.values() for c in rec['claims'] if c['row_number'])
    out=folder/'Проверка'
    path=flow_local.export(reports,records,folder,job)
    views=out/'Цитаты'
    for r in reports:
        rid=r['report_id']
        ordered=[c for c in records[rid]['claims'] if c['row_number']]
        if not ordered: continue
        queue=json.loads((folder/'Очередь'/rid/'plan.json').read_text())
        view={}
        for q,c in zip(queue['claims'],ordered,strict=True):
            if q['original']['id']!=c['id']: raise ValueError('Unexpected order')
            view[q['id']]=dict(exact_quote=c['exact_quote'],pages=[c['page']],sources=c['sources'],
                source_md_sha256=r['packaged_md_sha256'],short_reason=c['reason'],
                verified=c['review']['literal_pdfium'],
                assessed_quote_complete=(c['verdict'] in ('Подтверждено','Противоречит фактам')
                    and c['review']['literal_pdfium'] and c['pdf_number_check']!='unresolved'))
        write_json(views/(rid+'.json'),view)
    # Keep upstream's strict quotation gates, including the draft marker for partial research.
    try:
        brief=final_export.prepare(reports[0]['company_id'],out/'Экспорт',True,
                                    registry_path=job/'reports.json',presentations_dir=views)
        if sum(len(s['rows']) for s in brief['sheets'])!=expected:
            raise ValueError('Missing annual rows')
    except ValueError as exc:
        print('Annual check:',str(exc)[:155],flush=True)
        warnings.append('Для краткого экспорта нужна сверка цитат. Все строки доступны в основном Excel.')
    else:
        write_book(brief,out/'Заключения')
    return path


def write_guide(folder, book, reports, summary, warnings):
    """Lead with the verified workbook. Keep ZIP downloads usable outside Git."""
    name = quote(book.name)
    independent = summary.get('confirmed_external', 0)
    internal = summary['confirmed'] - independent
    lines = [
        f'# {folder.name}. Проверка заявлений',
        '',
        f'[Итоговый Excel по годам](Реестры/{quote(folder.name)}/{name}) · '
        '[Все строки CSV](Проверка/claims.csv) · [Открытые вопросы](Проверка/questions.json)',
        '',
        f"Проверено страниц — {sum(r['physical_pages'] for r in reports)}. В Excel — {summary['claims']} строк.",
        f"Независимых подтверждений — {independent}. Сверено по отчётам компании — {internal}.",
        f"Противоречий — {summary['conflicts']}. Деклараций — {summary['declarations']}. "
        f"Открытых вопросов по заявлениям — {summary['open']}.",
        '',
        'Сопоставление отчётов показывает, согласуются ли публикации компании между собой. '
        'Заверение отчёта распространяется только на указанную в нём область проверки.',
        '',
        '[Расчёт индекса](Проверка/scorecard.json) · [Основания выводов](Проверка/presentation.json) · '
        '[Поисковые запросы](Проверка/searches.json) · [Источники](Проверка/sources.json)',
        '',
        '## Отчёты',
        '',
        '| Документ | Страниц | Текст |',
        '| --- | ---: | --- |',
    ]
    for r in reports:
        md = quote(Path(r['repository_path']).name)
        lines.append(f"| [{r['report_id']}](Данные/{quote(r['report_id'])}.json) | "
                     f"{r['physical_pages']} | [По страницам](Источники/{md}) |")
    lines.extend(['', 'Адреса PDF и контрольные суммы сохранены в [реестре](Источники/reports.json).',
                  '[Решения отбора](Источники/decisions.json) содержат привязку к фрагментам. X означает исключение.',
                  'В корне архива лежит промежуточная таблица до фактчекинга. Итоговая книга находится в папке «Реестры».',
                  '', '[Версия и контрольные суммы обработчика](Источники/engine.json)'])
    if len(REVISION) == 40 and all(c in '0123456789abcdef' for c in REVISION):
        base = f'https://github.com/da9mos/greenwashing/blob/{REVISION}/Основной_проект/'
        lines.append(f'[Правила отбора]({base}02_Аналитика_заявлений/Агент/agent/iteration3.md) · '
                     f'[Как повторить обработку]({base}Новая_компания.md)')
    if (folder/'Проверка'/'Заключения'/book.name).is_file():
        lines.append(f'[Краткая версия для проверки](Проверка/Заключения/{name})')
    if warnings:
        lines += ['', '## Ограничения', '', *['- '+m for m in warnings]]
    (folder/'README.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')


def archive(reports,job,folder,book,summary,warnings,metrics,target):
    src=folder/'Источники'
    src.mkdir()
    portable=[]
    for r in reports:
        md=Path(r['repository_path'])
        shutil.copyfile(md,src/md.name)
        portable.append(dict(r,repository_path='Источники/'+md.name))
    write_json(src/'reports.json',portable)
    write_json(src/'engine.json',sources)
    write_json(src/'run.json',metrics)
    for name in ('pages.json','calls.json','decisions.json'):
        shutil.copyfile(job/name,src/name)
    write_json(folder/'Проверка'/'summary.json',dict(summary,warnings=warnings))
    write_guide(folder, book, reports, summary, warnings)
    files={}
    for path in sorted(folder.rglob('*')):
        if path.is_symlink(): raise ValueError('Unexpected symlink')
        if not path.is_file(): continue
        rel=path.relative_to(folder)
        if rel.parts[0]=='Очередь' and path.name not in ('input.json','plan.json'):continue
        if path.stat().st_size>45_000_000: raise ValueError('Large artifact')
        payload=path.read_bytes()
        if str(job).encode() in payload or b'/opt/sber-esg-' in payload or b'/var/lib/sber-esg-' in payload:
            raise ValueError('Workspace reference '+rel.as_posix())
        files[rel.as_posix()]=hashlib.sha256(payload).hexdigest()
    write_json(folder/'sha256.json',files)
    zipfile=target/'result.zip'
    with ZipFile(zipfile,'w',compression=ZIP_DEFLATED,compresslevel=5) as z:
        for rel in [*files,'sha256.json']:
            z.write(folder/rel,folder.name+'/'+rel)
    with ZipFile(zipfile) as z:
        for rel,sha in files.items():
            if hashlib.sha256(z.read(folder.name+'/'+rel)).hexdigest()!=sha:
                raise ValueError('Corrupt artifact')
    shutil.copyfile(book,target/'result.xlsx')
