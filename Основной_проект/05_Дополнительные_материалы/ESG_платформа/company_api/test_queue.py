import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import flow_reuse as cache


class QueueTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.dict(os.environ,STATE_DIRECTORY=tmp.name):
            spec=importlib.util.spec_from_file_location('test_service',Path(__file__).with_name('run_service.py'))
            self.s=s=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(s)
        s.ROOT.mkdir()
        s.MIN_FREE=s.RESERVE=0
        self.found=[dict(year=2024,type='ГО',url='https://example.org/a.pdf',pages=4,sha256='a'*64)]

    def ticket(self,name='Сбербанк',refresh=False):
        status,data=self.s.start(name,'a',refresh)
        self.assertEqual(status,202)
        return self.s.ROOT/data['id']

    def begin(self):
        s=self.s
        group=s.WAIT.popleft()
        group['running']=True
        return group

    def test_legacy_run_warnings(self):
        from unittest.mock import Mock
        handler=Mock()
        state={'message':'Проверено пакетов DeepSeek','warnings':['Дневной лимит DeepSeek исчерпан.']}
        self.s.Handler.reply(handler,200,state)
        public=json.loads(handler.wfile.write.call_args.args[0])
        self.assertNotIn('DeepSeek',str(public))
        self.assertIn('DeepSeek',state['warnings'][0])

    def test_multiple_users(self):
        s=self.s
        first=self.ticket()
        second=self.ticket('Яндекс')
        other=self.ticket('сбер')
        self.assertNotEqual(first,other)
        self.assertEqual(len(s.WAIT),2)
        a,b=self.begin(),self.begin()
        self.assertEqual(s.status(second)['status'],'running')
        s.store(first/'progress.json',{'progress':35})
        self.assertEqual(s.status(other)['progress'],35)
        s.finish(first,'cancelled')
        self.assertEqual(a['members'],{other})
        for filename,_ in s.FILES.values():
            (first/filename).write_bytes(b'data')
        s.deliver(a,'done',progress=100)
        self.assertEqual((other/'result.zip').read_bytes(),b'data')
        self.assertEqual(s.status(first)['status'],'cancelled')
        self.assertEqual(s.status(other)['status'],'done')
        s.finish(second,'cancelled')
        self.assertFalse(b['members'] or s.MEMBER or s.GROUPS)

    def test_distinct_legal_forms(self):
        self.ticket('ООО Пример')
        self.ticket('ПАО Пример')
        self.ticket('Пример')
        self.assertEqual(len(self.s.WAIT),3)

    def test_queue_slots(self):
        s=self.s
        a=self.ticket()
        b=self.ticket(refresh=True)
        self.assertEqual(s.status(b)['position'],2)
        s.finish(a,'cancelled')
        self.assertEqual(s.status(b)['position'],1)
        s.LIMIT=1
        self.assertEqual(s.start('Яндекс','b')[0],429)
        c=self.ticket(refresh=True)
        s.finish(b,'cancelled')
        self.assertEqual(s.status(c)['position'],1)
        s.deliver(self.begin(),'error',message='error')
        self.assertFalse(s.WAIT or s.MEMBER or s.GROUPS)

    def test_verified_reuse(self):
        a=self.ticket()
        self.s.deliver(self.begin(),'done',summary={'claims':2},reports=self.found)
        b=self.ticket()
        (a/'result.xlsx').write_bytes(b'book')
        data={'Источники/engine.json':json.dumps(cache.sources).encode(),
              'Источники/calls.json':b'{"requests":[{"model_ok":true}]}',
              'Источники/reports.json':json.dumps([dict(company='A',year=2024,report_type='ГО',
                physical_pages=4,pdf_source_url=self.found[0]['url'],pdf_source_sha256='a'*64)]).encode(),
              'Реестры/A/A.xlsx':b'book'}
        with zipfile.ZipFile(a/'result.zip','w') as z:
            for filename,content in data.items():z.writestr('A/'+filename,content)
            z.writestr('A/sha256.json',json.dumps({k:cache.digest(v) for k,v in data.items()}))
        self.assertIsNone(cache.recent(b,'A',[dict(self.found[0],sha256='b'*64)]))
        self.assertIsNone(cache.recent(b,'B',self.found))
        with patch.object(cache,'MAX_AGE',0):
            self.assertIsNone(cache.recent(b,'A',self.found))
        (a/'result.xlsx').write_bytes(b'other')
        self.assertIsNone(cache.recent(b,'A',self.found))
        (a/'result.xlsx').write_bytes(b'book')
        result=cache.recent(b,'A',self.found)
        self.assertTrue(result['reused'])
        self.assertNotIn('id',result)
        self.assertEqual((b/'result.xlsx').read_bytes(),b'book')
