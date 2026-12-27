"""Offline integration of public evidence, native report queues and the index."""
import copy
import csv
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import evidence

if os.getenv('ESG_LOCAL_CHECKOUT') == '1' or os.getenv('ESG_ENGINE') or (Path(__file__).parent / 'engine/sources.json').is_file():
    from flow_engine import rc
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'greenwashing/Основной_проект/06_Прогон_корпуса'))
    import run_company as rc


def fetch(url, **opts):
    """Deterministic responses, no requests and no model API."""
    parts = urlsplit(url)
    if parts.hostname == 'api.gleif.org':
        if parts.query:
            data = [{'id':'A'*20,'attributes':{'entity':{'status':'ACTIVE','legalName':{'name':'ПАО Сбербанк России'}}}}]
        else:
            data = {'id':'A'*20,'attributes':{'entity':{'legalName':{'name':'ПАО Сбербанк России'}}}}
        return json.dumps({'data': data}).encode(), 'application/json', url
    if parts.path.startswith('/statistics/'):
        body = 'Официальная статистика. В 2024 году выбросы ПАО Сбербанк составили 12 тонн.'
    elif parts.hostname == 'www.cbr.ru':
        text = parse_qs(parts.query)['text'][0]
        body = 'Результаты поиска'
        if 'выбросы' in text:
            body += '<a href="/statistics/esg/">ПАО Сбербанк выбросы</a>'
        body += '<a href="https://invalid.local/statistics/fake">Сбербанк</a>'
    elif parts.hostname == 'rpn.gov.ru':
        body = 'Поиск по сайту. Ничего не найдено.'
    elif parts.hostname == 'legalacts.ru':
        body = 'Найдено всего 0 документов.'
    elif parts.hostname == 'www.interfax.ru':
        if parts.path.startswith('/search'):
            body = 'Поиск по новостям. Ничего не найдено.'
        else:
            body = 'Сбербанк в 2024 году сообщил про выбросы и штраф.'
    else:
        raise RuntimeError('Unexpected URL ' + url)
    return ('<html>' + body + '</html>').encode(), 'text/html', url


def report(year):
    return dict(company_id='SBER',company='Сбербанк',year=year,report_id=f'SBER-{year}-ИО',
                pdf_source_url=f'https://reports.example/{year}.pdf',physical_pages=12,report_type='ИО')


def claim(cid, text, *, kind='результат', row=1, **fields):
    return dict(id=cid,statement=text,exact_quote=text,quote=text,page=2,block='E',type=kind,row_number=row,
                pdf_number_check='found',checks=[],**fields)


def prepare(folder, years):
    reports, records = [], {}
    for year, claims in years.items():
        doc = report(year)
        rid = doc['report_id']
        record = dict(manifest=dict(report_id=rid,source_sha256='0'*64),claims=claims)
        for c in claims:
            c['source_url'] = doc['pdf_source_url'] + '#page=2'
        reports.append(doc)
        records[rid] = record
        evidence.dump(folder/'Сбербанк'/'Данные'/(rid+'.json'),record)
    rc.prepare_queue(reports,folder,folder/'Очередь')
    return reports,records


class EvidenceTest(unittest.TestCase):
    def test_one_retry_for_temporary_network_errors_only(self):
        url='https://www.cbr.ru/search/?text=test'
        page=('<p>Результаты поиска по реестру</p>'.encode(),'text/html',url)
        for error in [ValueError('Источник недоступен'),TimeoutError(),ValueError('Истекло время загрузки')]:
            with patch.object(evidence,'fetch_public',side_effect=[error,page]) as get:
                self.assertIsNone(evidence.read_public(url)[2])
                self.assertEqual(get.call_count,2)
        for reason,count in [('Истекло время загрузки',2),('HTTP 403',1),('HTTP 429',1),
                             ('Источник не в публичной сети',1)]:
            with patch.object(evidence,'fetch_public',side_effect=ValueError(reason)) as get:
                self.assertIsNotNone(evidence.read_public(url)[2])
                self.assertEqual(get.call_count,count)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.out = self.folder/'Проверка'

    def read(self,key):
        return json.loads((self.out/key).read_text(encoding='utf-8'))

    def run_check(self, years, model=None, source=fetch):
        reports, records = prepare(self.folder, years)
        with patch.object(evidence,'fetch_public',side_effect=source) as http:
            result = evidence.verify(reports,records,self.folder,lambda *_:None,model)
        self.assertEqual(len(result['factors']),5)
        self.assertEqual(sum(result[k] for k in ['confirmed','open','conflicts','declarations']),result['claims'])
        self.assertEqual(self.read('summary.json'),result)
        self.assertEqual(len(self.read('presentation.json')),result['claims'])
        return result,http.call_args_list

    def test_primary_record_and_missing_data(self):
        row = claim('a','В 2024 году выбросы ПАО Сбербанк составили 12 тонн.')
        unselected = claim('x','В 2024 году выбросы ПАО Сбербанк составили 19 тонн.',row=None)
        before = copy.deepcopy(row)
        s, requests = self.run_check({2024:[row,unselected]})
        self.assertEqual((s['confirmed'],s['reviewed'],s['score']),(1,1,None))
        self.assertEqual(row['verdict'],'Подтверждено')
        self.assertTrue(any('/statistics/' in src['url'] for src in row['sources']))
        self.assertEqual({k:row[k] for k in before},before)
        self.assertNotIn('verdict',unselected)
        self.assertFalse(any('invalid.local' in r.args[0] for r in requests))
        packet=self.read('Экспорт/SBER-2024-ИО/claims.json')['claims'][0]['assessment']
        self.assertEqual(packet['verdict'],'true')
        self.assertEqual({s['id'] for s in packet['sources']},
                         {sid for q in packet['searches'] for sid in q['source_ids']})

    def test_retry_only_interrupted_queries_keep_original_count(self):
        for failures, reviewed in [(['Источник недоступен','Истекло время загрузки'],1),
                                    (['Источник недоступен']*3,0),
                                    (['Источник недоступен','Источник ответил HTTP 429'],0),
                                    (['Источник ответил HTTP 403'],0)]:
            calls=[]
            def intermittent(url, **opts):
                if 'выбросы' in parse_qs(urlsplit(url).query).get('text',[''])[0]:
                    calls.append(url)
                    if len(calls)<=len(failures):
                        raise ValueError(failures[len(calls)-1])
                return fetch(url, **opts)
            row=claim('retry','В 2024 году выбросы ПАО Сбербанк составили 12 тонн.')
            with patch.object(evidence.time,'sleep') as pause:
                result,_=self.run_check({2024:[row]},source=intermittent)
            self.assertEqual(result['reviewed'],reviewed)
            self.assertEqual(len(calls),len(failures)+reviewed)
            self.assertEqual(pause.call_count,len(calls)-1)
            job,=[q for q in self.read('searches.json')['searches'] if q['tool_ref']==calls[0]]
            self.assertEqual(job.get('transport_retries',0),len(calls)-1)

    def test_dispute_needs_review(self):
        row = claim('b','В 2024 году выбросы ПАО Сбербанк составили 11 тонн.')
        s,_=self.run_check({2024:[row]})
        self.assertEqual((s['open'],s['conflicts'],s['reviewed']),(1,0,0))
        draft=self.read('Экспорт/SBER-2024-ИО_draft/claims.json')['claims'][0]
        self.assertEqual(draft['research_status'],'pending_review')
        self.assertIsNone(draft['verdict'])
        self.assertIn('ручная',row['verdict'].lower())

    def test_all_blocked_is_unfinished_and_escaped(self):
        row = claim('b','=формула из PDF')
        def unavailable(*a,**kw):
            raise ValueError('Источник ответил HTTP 403')
        s,_=self.run_check({2024:[row]},source=unavailable)
        self.assertEqual((s['open'],s['reviewed'],s['documents']),(1,0,0))
        self.assertEqual(self.read('presentation.json')[0]['research_status'],'blocked')
        self.assertTrue(self.read('questions.json')[0]['blocked_queries'])
        with (self.out/'claims.csv').open(encoding='utf-8-sig',newline='') as stream:
            self.assertTrue(list(csv.reader(stream,delimiter=';'))[1][5].startswith("'="))
        self.assertEqual(self.read('presentation.json')[0]['exact_quote'],row['quote'])

    def test_context_is_not_proof_and_reuse(self):
        prior=claim('1','В 2023 году выбросы ПАО Сбербанк составили 12 тонн.')
        other=claim('2','В 2023 году выбросы ПАО Сбербанк составили 78 тонн.',row=2)
        s, req=self.run_check({2023:[prior,other]})
        self.assertEqual((s['open'],s['confirmed'],s['reviewed']),(2,0,2))
        self.assertEqual(len(req),len({r.args[0] for r in req}))
        self.assertTrue(all('Реестр' in x['name'] for x in prior['sources']))

    def test_doc_download_overlaps_search_but_stages_stay_chronological(self):
        from threading import Event
        registry_doc,courts=Event(),Event()
        def simultaneous(url,**opts):
            if url.startswith('https://www.cbr.ru/statistics/'):
                registry_doc.set()
                self.assertTrue(courts.wait(3))
            if url.startswith('https://legalacts.ru/search/'):
                courts.set()
                self.assertTrue(registry_doc.wait(3))
            return fetch(url, **opts)
        row=claim('3','В 2024 году выбросы ПАО Сбербанк составили 12 тонн.')
        result,_=self.run_check({2024:[row]},source=simultaneous)
        self.assertTrue(registry_doc.is_set() and courts.is_set())
        self.assertEqual(result['reviewed'],1)
        jobs=self.read('searches.json')['searches']
        self.assertEqual(list(dict.fromkeys(j['stage'] for j in jobs)),
                         ['disclosures','registry','courts','regulators','media'])
        stamps=[j['searched_at'] for j in jobs]
        self.assertEqual(stamps,sorted(stamps))

    def test_media_requires_primary_followup(self):
        def media(url,**opts):
            if url.startswith('https://www.interfax.ru/search'):
                return 'Поиск по новостям <a href="/russia/111">Сбербанк штраф</a>'.encode(),'text/html',url
            return fetch(url,**opts)
        row=claim('3','В 2024 году выбросы ПАО Сбербанк составили 12 тонн.')
        s,_=self.run_check({2024:[row]},source=media)
        jobs=self.read('searches.json')['searches']
        news=next(j for j in jobs if j['stage']=='media')
        follow=next(j for j in jobs if j['stage']=='primary')
        self.assertIn(follow['media_id'],news['source_ids'])
        self.assertEqual(s['open'],1)
        self.assertEqual(s['conflicts'],0)

    def test_score_uses_only_conclusive_and_available_components(self):
        base=['Энергопотребление','Водопотребление','Производство энергии']
        source=[claim('s'+str(i),f'{term} ПАО Сбербанк составило 44 кВт.',row=i+1) for i,term in enumerate(base)]
        later=[claim('l'+str(i),f'За 2023 год {term} ПАО Сбербанк составило 44 кВт.',row=None) for i,term in enumerate(base)]
        source.append(claim('declaration','Стремимся к устойчивому развитию.',kind='декларация',row=4))
        (self.folder/'md').mkdir()
        (self.folder/'md/SBER-2023-ИО.md').write_text('<!-- pdf_page: 2 -->\nЗаключение независимого аудитора '
            'об отчёте ПАО Сбербанк в области устойчивого развития за 2023 год. Ограниченная уверенность. Мы не выявили нарушений.')
        def model(system,body):
            self.assertLessEqual(len(body)+len(system),30_000)
            return {'pairs':[dict(i=i,metric=line.split(' ПАО')[0],unit='кВт',boundary='ПАО Сбербанк',
                                  period=2023,first='44',second='44',operator='=')
                              for i,_,_,line,_,other in json.loads(body) if line.split(' ПАО')[0] in other]}
        s,_=self.run_check({2023:source,2024:later},model)
        self.assertEqual((s['confirmed'],s['declarations'],s['open']),(3,1,0))
        self.assertAlmostEqual(s['score'],(.10/4)/(.30+.10+.15))
        self.assertEqual([f['value'] for f in s['factors']],[0,.25,None,None,0])

    def test_agent_pairs_require_same_literal_measurement(self):
        left = 'Водопотребление ПАО Сбербанк составило 44 м³.'
        right = 'За 2023 год Водопотребление ПАО Сбербанк составило 44 м³.'
        years={2023:[claim('s',left,refs=['2.1'])],2024:[claim('l',right,row=None,refs=['2.1'])]}
        review=self.folder/'review.json'
        evidence.dump(review,dict(rows=[['SBER-2023-ИО','2.1',left,'ER'],['SBER-2024-ИО','2.1',right,'ER']],
            pairs=[dict(left=1,right=2,metric='Водопотребление',unit='м³',boundary='ПАО Сбербанк',
                        period=2023,first='44',second='44',operator='=')]))
        summary,_=self.run_check(years,evidence.agent_pairs(review))
        self.assertEqual(summary['confirmed'],1)
        self.assertFalse(summary['cross_year_incomplete'])

    def test_unresolved_agent_pair_is_visible(self):
        left = 'Водопотребление ПАО Сбербанк составило 44 м³.'
        right = 'За 2023 год Водопотребление ПАО Сбербанк составило 44 м³.'
        years={2023:[claim('s',left,refs=['2.1'])],2024:[claim('l',right,row=None,refs=['2.1'])]}
        summary,_=self.run_check(years,{})
        self.assertEqual(summary['confirmed'],0)
        self.assertTrue(summary['cross_year_incomplete'])
        self.assertTrue(self.read('comparisons.json')['s'][0]['needs_review'])

    def test_fabricated_measurement_rejected(self):
        a=claim('a','Объём отходов ПАО Сбербанк достиг 44 тонн.')
        b=claim('b','В 2023 году объём отходов ПАО Сбербанк составил 45 тонн.',row=None)
        invalid=dict(i=0,metric='объём отходов',unit='тонн',boundary='ПАО Сбербанк',
                     period=2023,first='44',second='44',operator='=')
        s,_=self.run_check({2023:[a],2024:[b]},lambda *_:dict(pairs=[invalid,{'i':0,'operator':[]},'nonsense']))
        self.assertEqual(s['open'],1)
        self.assertFalse(self.read('comparisons.json')['a'])

    def test_goal_threshold(self):
        a=claim('a','В 2024 году энергопотребление ПАО Сбербанк будет не более 50 кВт.',kind='обязательство')
        b=claim('b','В 2024 году энергопотребление ПАО Сбербанк составило 45 кВт.',row=None)
        goal=dict(i=0,metric='энергопотребление',unit='кВт',boundary='ПАО Сбербанк',
                  period=2024,first='50',second='45',operator='<=')
        s,_=self.run_check({2023:[a],2024:[b]},lambda *_:dict(pairs=[goal]))
        self.assertEqual(s['confirmed'],1)
        self.assertEqual(s['factors'][2]['value'],0)
        self.assertIn('Порог достигнут',a['cross_year'])

    def test_different_years_only_context(self):
        a=claim('a','В 2023 году энергопотребление ПАО Сбербанк сократилось на 6% относительно 2022 года.')
        b=claim('b','Энергопотребление ПАО Сбербанк в 2024 году сократилось на 4%.',row=None)
        item=dict(i=0,metric='энергопотребление',unit='%',boundary='ПАО Сбербанк',
                  series=True,period=None,first='6',second='4',operator='=')
        s,_=self.run_check({2023:[a],2024:[b]},lambda *_:dict(pairs=[item]))
        self.assertEqual((s['open'],s['confirmed'],s['conflicts']),(1,0,0))
        self.assertIn('Периоды различаются',a['cross_year'])

    def test_no_selection(self):
        s,req=self.run_check({2024:[claim('x','Нет выбора.',row=None)]})
        self.assertFalse(req)
        self.assertIsNone(s['score'])
        self.assertEqual(s['claims'],0)

    def test_partial_rerun_preserves_revisions(self):
        row=claim('a','В 2024 году выбросы ПАО Сбербанк составили 12 тонн.')
        reports,records=prepare(self.folder,{2024:[row]})
        def partial(url,**opts):
            if urlsplit(url).hostname=='legalacts.ru':
                raise ValueError('Источник ответил HTTP 403')
            return fetch(url,**opts)
        with patch.object(evidence,'fetch_public',side_effect=partial):
            first=evidence.verify(reports,records,self.folder,lambda *_:None,None)
        self.assertEqual((first['open'],first['reviewed']),(1,0))
        self.assertEqual(self.read('presentation.json')[0]['research_status'],'partial')
        with patch.object(evidence,'fetch_public',side_effect=fetch):
            second=evidence.verify(reports,records,self.folder,lambda *_:None,None)
        self.assertEqual(second['confirmed'],1)
        self.assertTrue((self.out/'Экспорт/SBER-2024-ИО_draft/summary.json').is_file())
        self.assertEqual(self.read('Ответы/SBER-2024-ИО/C000001.r000001.json')['verdict'],None)
        self.assertEqual(self.read('Ответы/SBER-2024-ИО/C000001.r000002.json')['verdict'],'true')

    def test_headline_alone_does_not_confirm_assurance(self):
        (self.folder/'md').mkdir()
        (self.folder/'md/SBER-2024-ИО.md').write_text('<!-- pdf_page: 2 -->\nЗаключение независимого '
            'практикующего специалиста. ПАО Сбербанк, ESG-отчёт 2024.')
        s,_=self.run_check({2024:[claim('z','Декларация принципов.',kind='декларация')]})
        self.assertEqual(self.read('assurance.json')[0]['status'],'unknown')
        self.assertIsNone(s['factors'][-1]['value'])

    def test_sensitive_or_unverified_data_do_not_go_to_model(self):
        a=claim('a','В 2023 году энергопотребление ПАО Сбербанк сократилось на 6%. team@example.com')
        b=claim('b','Энергопотребление ПАО Сбербанк в 2024 году сократилось на 4%.',row=None)
        def forbidden(*_):
            self.fail('unexpected model call')
        s,requests=self.run_check({2023:[a],2024:[b]},forbidden)
        self.assertFalse(any('example.com' in call.args[0] for call in requests))
        self.assertIsNone(s['score'])

    def test_comparison_requires_matching_boundary(self):
        a=claim('a','В 2023 году энергопотребление ПАО Сбербанк составило 44 кВт.')
        b=claim('b','За 2023 год энергопотребление ПАО Сбербанк составило 44 кВт.',row=None)
        bad=dict(i=0,metric='энергопотребление',boundary='ПАО',unit='кВт',period=2023,
                 first='44',second='44',operator='=')
        s,_=self.run_check({2023:[a],2024:[b]},lambda *_:dict(pairs=[bad]))
        self.assertEqual((s['open'],s['confirmed']),(1,0))


if __name__ == '__main__':
    unittest.main()

