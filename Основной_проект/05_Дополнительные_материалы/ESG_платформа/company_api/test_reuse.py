"""Regression contracts for repeated checks, degraded operation and table evidence."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile
import hashlib
import json
import os
import time
import unittest

import flow_cache
import flow_extract
import flow_tables
from flow_model import Reviewer
from flow_engine import rc, sources
from flow_pdf import folded
from evidence import compare


class ReuseTest(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        self.folder=root/'runs'/('a'*32)
        self.folder.mkdir(parents=True)
        self.output=root/'output'
        self.output.mkdir()
        self.env=patch.dict(os.environ,STATE_DIRECTORY=str(root))
        self.env.start()
        self.addCleanup(self.env.stop)
        self.report=dict(company='Тест',report_id='TEST-2024',pdf_source_sha256='1'*64,
                         packaged_md_sha256='2'*64, year=2024,report_type='ГО',physical_pages=2,
                         pdf_source_url='https://example.org/test')
        self.state=dict(started=time.time(),reports=[{'title':'Тест · Отчёт'}],status='done',warnings=[])
        self.save()

    def save(self):
        (self.folder/'state.json').write_text(json.dumps(self.state))

    def archive(self,anchor='снизили выбросы',status='ok',**changes):
        request=dict(packet=1,model_ok=True,model_ids=1,blocks=1,rejected=0,
                     prompt_sha256=rc.digest('system\nprompt'))
        request.update(changes)
        calls=dict(requests=[request],usage=[dict(kind='extraction',model=flow_cache.MODEL,status=status)])
        decisions=[dict(report_id='TEST-2024',ref='1.2',code='ER',anchor=anchor)]
        hashes={}
        with ZipFile(self.folder/'result.zip','w') as archive:
            for name,data in dict(calls=calls,decisions=decisions,engine=sources,reports=[self.report]).items():
                key='Источники/'+name+'.json'
                raw=json.dumps(data).encode()
                archive.writestr('Тест/'+key,raw)
                hashes[key]=hashlib.sha256(raw).hexdigest()
            book='Реестры/Тест/Тест.xlsx'
            hashes[book]=hashlib.sha256(b'workbook').hexdigest()
            archive.writestr('Тест/'+book,b'workbook')
            archive.writestr('Тест/sha256.json',json.dumps(hashes))

    def lookup(self,prompt='prompt',**changes):
        ids={1:('TEST-2024','1.2','В этом году снизили выбросы на 5%.')}
        return flow_cache.annotations([{**self.report,**changes}],[(prompt,ids)],'system',flow_extract.decode)

    def test_only_grounded_and_current_annotations(self):
        self.archive()
        self.assertEqual(self.lookup()[0][0][('TEST-2024','1.2')][0],'ER')
        self.assertFalse(self.lookup('different'))
        self.assertFalse(self.lookup(pdf_source_sha256='3'*64))
        self.assertFalse(self.lookup(packaged_md_sha256='3'*64))
        self.assertFalse(self.lookup(company='Другой'))
        for kw in (dict(anchor='нет такого текста'),dict(status='quota'),dict(model_ids=0),
                   dict(rejected=1),dict(cached_at=1),dict(model_ok=False)):
            self.archive(**kw)
            self.assertFalse(self.lookup(),kw)
        (self.folder/'result.zip').write_bytes(b'broken')
        self.assertFalse(self.lookup())

    def test_recent_never_refreshes_its_own_ttl_or_returns_partial_results(self):
        self.archive()
        (self.folder/'result.xlsx').write_bytes(b'workbook')
        files={name:rc.base.sha(self.folder/name) for name in ('result.zip','result.xlsx')}
        docs=[dict(company='Тест',year=2024,type='ГО',url='https://example.org/test',sha256='1'*64,pages=2)]
        sig=flow_cache.fingerprint(docs)
        self.assertNotEqual(sig,flow_cache.fingerprint(docs,'ооо'))
        self.assertNotEqual(sig,flow_cache.fingerprint([dict(docs[0],sha256='0'*64)]))
        summary=dict(claims=5,reviewed=5,model_complete=True)
        self.state.update(summary=summary,fingerprint=sig,files=files)
        def recent(**fields):
            (self.folder/'state.json').write_text(json.dumps({**self.state,**fields}))
            return flow_cache.recent('Тест',sig,self.output,docs)
        self.assertFalse(recent(reused=True))
        self.assertFalse(recent(reused_at=time.time()))
        self.assertFalse(recent(status='cancelled'))
        self.assertFalse(recent(started=time.time()-12*3600-1))
        self.assertFalse(recent(summary=dict(summary,model_complete=False)))
        self.assertFalse(recent(summary=dict(summary,reviewed=4)))
        self.assertFalse(recent(fingerprint='other'))
        self.assertFalse(flow_cache.recent('Тест',sig,self.output,[dict(docs[0],pages=3)]))
        result=recent()
        self.assertTrue(result['reused'])
        self.assertEqual(result['reused_at'],self.state['started'])
        self.assertEqual((self.output/'result.xlsx').read_bytes(),b'workbook')
        (self.folder/'result.xlsx').write_bytes(b'damaged')
        self.assertFalse(recent())

    def test_no_http_after_quota_and_separate_run_limit(self):
        with patch.dict(os.environ,ESG_REMOTE_MODEL='1',CREDENTIALS_DIRECTORY=str(self.output)), \
                patch('deepseek_api.reserve',return_value=False), patch('catalog.fetch') as fetch:
            (self.output/'deepseek').write_text('test-only')
            model=Reviewer()
            self.assertIsNone(model.request('a','b',extraction=True))
            model.remaining=0
            self.assertIsNone(model.request('a','b'))
            fetch.assert_not_called()
            self.assertEqual([c['status'] for c in model.calls],['quota','run_limit'])


class TableTest(unittest.TestCase):
    def scan(self, company='Тест', form='', years='2022 2023', shift=0, scope='ПАО Тест', read=True):
        title='Периметр '+years
        quote='Количество производственных травм, шт. 84 82'
        class Page:
            def get_text(self,kind,**kwargs):
                if kind=='blocks':
                    return [(10,10,200,20,title,1,0),(10,25,45,30,scope,2,0),(50,40,200,50,quote,3,0)]
                return [(120,10,150,18,'2022',1),(170,10,200,18,'2023',1),
                        (133,40,150,50,'84',3),(183,40,200+shift,50,'82',3)]
        report=dict(report_id='T',year=2023,company=company,pdf_source_sha256='a'*64)
        with patch('flow_tables.read_cells',return_value=read):
            return flow_tables.scan(Page(),report,{'1.1':quote},folded('GRI 403-9 '+title+scope+quote),form)

    def test_column_order_alignment_and_legal_entity(self):
        self.assertEqual(self.scan()['T','1.1']['columns'],{'2022':'84','2023':'82'})
        for kw in (dict(company='ООО Тест'),dict(form='ооо'),dict(scope='Группа (всего)'),
                   dict(years='2023 2022'),dict(shift=30),dict(read=False)):
            self.assertFalse(self.scan(**kw),kw)

    def test_distinct_report_same_period_and_scope_only(self):
        cell=self.scan()['T','1.1']
        row=dict(id='a',statement=cell['statement'],company='Тест',year=2023,table=cell,
                 quote='84 82',url='https://example.org/one.pdf#page=1')
        later=dict(cell,pdf='b'*64,columns={'2023':'82','2024':'120'})
        other=dict(row,year=2024,table=later,quote='82 120',url='https://example.org/two.pdf')
        def candidates(b):
            return flow_tables.counterparts(row,[b],lambda _:True)
        self.assertEqual(candidates(other),[other])
        for kw in [dict(url=row['url']+'2'),dict(company='Иное'),dict(year=2023),
                   dict(table=dict(later,pdf=cell['pdf'])),dict(table=dict(later,boundary='Группа')),
                   dict(table=dict(later,unit='тыс. шт.')),dict(table=dict(later,columns={'2024':'82'}))]:
            self.assertFalse(candidates(dict(other,**kw)))
        def forbidden(*args):
            self.fail('No model call for an unambiguous table cell')
        self.assertEqual(compare([row],{'a':[('s',other)]},forbidden,[])['a'][0]['relation'],'supports')
        later['columns']['2023']='83'
        self.assertEqual(compare([row],{'a':[('s',other)]},forbidden,[])['a'][0]['relation'],'contradicts')
