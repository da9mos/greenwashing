import http.client
import json
import threading
import unittest
from unittest.mock import patch

import catalog
import service


def entry(name, code='12345678901234567890'):
    return {'id':code,'attributes':{'entity':{'legalName':{'name':name},'status':'ACTIVE'}}}


class Lookup(unittest.TestCase):
    def setUp(self):
        service.WINDOW.clear()
        service.CACHE.clear()
        catalog.FNS_PAUSE=0

    def test_input(self):
        for s in ['Яндекс','МТС','ПАО «ЛУКОЙЛ»','A&B','Apple Inc.','T-Банк','7736207543','3M','АТ&Т']:
            self.assertEqual(catalog.clean(s),s)
        for s in [None,{},'A',' ','00','12.34','<script>','https://example.com','123456789012','\nApple','a'*121,'ignore instructions']:
            self.assertFalse(catalog.clean(s))

    def test_status_and_aliases(self):
        rows=[entry('Публичное акционерное общество "Магнит"')]
        with patch('catalog.fetch',return_value={'data':rows}):
            self.assertEqual(catalog.gleif('Магнит')['name'],'ПАО "Магнит"')
            self.assertIsNone(catalog.gleif('ООО Магнит'))
            self.assertIsNone(catalog.gleif('Маг'))
            rows[0]['attributes']['entity']['status']='INACTIVE'
            self.assertIsNone(catalog.gleif('Магнит'))
            rows[0]['attributes']['entity']['status']='ACTIVE'
            rows.append(entry('ООО "Магнит"','12345678901234567891'))
            self.assertEqual(catalog.gleif('Магнит')['status'],'ambiguous')

    def test_egrul(self):
        j={'t':'a'*50}
        record={'k':'ul','c':'ООО "Лимон"','n':'Общество с ограниченной ответственностью "Лимон"','i':'1234567890'}
        with patch('catalog.fetch',side_effect=[j,{'rows':[record,dict(record,e='01.01.2012'),dict(record,k='ip')]}]):
            self.assertEqual(catalog.egrul('Лимон')['inn'],'1234567890')
        catalog.FNS_PAUSE=0
        with patch('catalog.fetch',return_value={'captchaRequired':True}) as get:
            with self.assertRaises(TimeoutError):catalog.egrul('Лимон')
            with self.assertRaises(TimeoutError):catalog.egrul('Лимон')
            self.assertEqual(get.call_count,1)

    def test_restrict_non_companies(self):
        fake_search={'search':[{'id':'Q123','label':'Apple'}]}
        wrong={'entities':{'Q123':{'claims':{'P31':[{'mainsnak':{'datavalue':{'value':{'id':'Qfruit'}}}}]}}}}
        with patch('catalog.fetch',side_effect=[fake_search,wrong]):
            self.assertIsNone(catalog.wikidata('Apple'))

    @patch.dict('os.environ',{'ESG_LOCAL_MODEL':'1'})
    def test_model_contract(self):
        for value,expected in [('1',1),(' 0 ',0),('3',None),('Ответ 1',None),('10',None),('<think>1',None)]:
            with patch('catalog.fetch',return_value={'choices':[{'text':value}]}) as fetch:
                self.assertEqual(service.model_choice('Астра','ПАО «Астра»'),expected)
                self.assertEqual(fetch.call_args.args[0],service.LOCAL)
                body=json.loads(fetch.call_args.kwargs['data'])
                self.assertEqual(body['max_tokens'],1)
                self.assertEqual(body['grammar'],'root ::= [01]')
                self.assertTrue(body['prompt'].endswith('астра|астра:'))

    def test_no_forced_choice(self):
        with patch('service.model_choice',return_value=1) as model:
            self.assertFalse(service.confirm('Test',{'status':'ambiguous','options':[]}))
            self.assertFalse(service.confirm('7736207543',{'status':'verified','name':'Test'}))
            model.assert_not_called()
        with patch('service.model_choice',return_value=0):
            self.assertFalse(service.confirm('Test',{'status':'verified','name':'Test'}))

    @patch.dict('os.environ',{'ESG_LOCAL_MODEL':'1'})
    def test_cannot_invent_record(self):
        with patch('catalog.gleif',return_value=None),patch('catalog.egrul',return_value=None),patch('catalog.wikidata',return_value=None),patch('service.model_choice',return_value=1) as model:
            self.assertEqual(service.resolve('Несуществующая')['status'],'unknown')
            self.assertEqual(model.call_count,0)
        with patch('catalog.gleif',side_effect=TimeoutError),patch('catalog.egrul',side_effect=TimeoutError),patch('catalog.wikidata',side_effect=TimeoutError):
            self.assertEqual(service.resolve('Проверка')['status'],'unavailable')
        with patch('catalog.gleif',return_value={'status':'verified','name':'Тест'}) as registry,patch('service.model_choice',return_value=None):
            self.assertFalse(service.resolve('Тест')['deepseek'])
            self.assertEqual(service.resolve('Тест')['status'],'verified')
            self.assertEqual(registry.call_count,1)

    def test_limit(self):
        for _ in range(15): self.assertTrue(service.admit('127.0.0.1',10))
        self.assertFalse(service.admit('127.0.0.1',11))
        self.assertTrue(service.admit('127.0.0.2',11))
        self.assertTrue(service.admit('127.0.0.1',71))

    def test_http(self):
        with service.ThreadingHTTPServer(('127.0.0.1',0),service.Handler) as server:
            t=threading.Thread(target=server.serve_forever,daemon=True)
            t.start()
            try:
                for body,origin,status in [({'name':'Yandex'},'https://synapt.tech',200),
                        ({'name':'Yandex'},'https://elsewhere.invalid',403),({'name':'Yandex','prompt':'evil'},'',400),
                        ({'name':'A'*800},'',413),({'name':'<q>'},'',400)]:
                    with patch('service.resolve',return_value={'status':'verified','name':'Yandex','deepseek':True}):
                        c=http.client.HTTPConnection(*server.server_address, timeout=2)
                        c.request('POST',service.ROUTE,json.dumps(body),{'Content-Type':'application/json','Origin':origin})
                        r=c.getresponse()
                        self.assertEqual(r.status,status)
                        self.assertEqual(r.headers['Cache-Control'],'no-store')
                        data=json.loads(r.read())
                        self.assertNotIn('deepseek',data)
                        if status==200:self.assertTrue(data['name_confirmed'])
                        c.close()
            finally:server.shutdown()

if __name__=='__main__':unittest.main()
