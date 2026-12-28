"""No live credentials or requests. Exercise the native processor with a new PDF at runtime."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import pymupdf
import flow_run
from flow_pdf import paragraphs, units
from flow_engine import RunError
from flow_extract import candidate,decode,restore_category,NON_CLAIM
from verify_run import check


class PipelineTest(unittest.TestCase):
    def test_detached_notes(self):
        first='1 В 2025 году завершено расследование несчастного случая (так как согласно'
        second='законодательству РФ требуется акт). 2 ПОД/ФТ — иная сноска.'
        start=(75,975,900,990,first,1,0)
        end=(87,991,980,1022,second,2,0)
        joined=list(paragraphs([start,end]))
        self.assertEqual(list(units(joined[0])),[first+' законодательству РФ требуется акт).','2 ПОД/ФТ — иная сноска.'])
        self.assertEqual(list(paragraphs([start,(995,*end[1:])])),[first,second])
        for text in [first,'Устраняет инциденты до начала влияния на клиентов >400',
                     'инцидентов устранены проактивно в 2023 году >2 тыс. часов',
                     '21% снижение доли инцидентов','2 Нарушения устранены до окончания проверки.']:
            self.assertTrue(NON_CLAIM.search(text),text)
        self.assertFalse(NON_CLAIM.search('В 2024 году выбросы сократились на 21%.'))

    def test_quality(self):
        for text in ['4 LTIFR = количество травм с потерей трудоспособности / количество часов.',
                     'Частота травматизма 14,09 16 20,72 12,9',
                     'Численность травмированных в 2024 году составила 4,',
                     'GRI 403-9 Профессиональные травмы Доступность рабочих мест',
                     'ПАО Тест Количество смертельных случаев в результате производственных травм, шт. 0 0 2 1¹',
                     'За 2023 год мы выпустили 50% оборотных кредитов за семь минут.']:
            self.assertFalse(candidate(text,2024),text)
        self.assertTrue(candidate('В 2024 году на производстве не было несчастных случаев.',2024))
        self.assertEqual(restore_category('В отношении сотрудников не было дел о коррупции.','SR',2024),'GR')
        self.assertEqual(restore_category('Уровень текучести снизился на 15%.','ER',2024),'SR')
        self.assertEqual(restore_category('Цели сокращения выбросов на 10% достигнуты.','ET',2024),'ER')

    def test_grounding(self):
        ids={1:('r','2.1','В отчётном году энергопотребление снизилось на 3%.'),
             2:('r','4.1','В отчётном году выбросы снизились на 4%.')}
        result,rejected=decode({'items':[[1,'ER','энергопотребление снизилось'],
            [1,'ER','выбросы снизились на 4%'],[7,'ER','В отчётном году'],
            ['7','X','поддельная ссылка'],[False,'ER','выбросы снизились'],['X']]},ids)
        self.assertEqual(set(result),{('r','2.1'),('r','4.1')})
        self.assertEqual(rejected,4)
        self.assertEqual(decode({'items':[[2,'ER','выбросы снизились'],[2,'ST','выбросы снизились']]},ids)[0],{})
        self.assertEqual(decode({'items':[[1,'ER','энергопотребление снизилось на 8%']]},ids)[0],{})

    @staticmethod
    def new_report(name,folder,progress,**kwargs):
        folder.mkdir()
        pdf=folder/'discovered.pdf'
        with pymupdf.open() as doc:
            for text in ['Отчёт предприятия Тест за 2024 год. Данные об охране труда и природе.',
                         'В 2024 году выбросы предприятия уменьшились на 24%.',
                         'Охрана труда и окружающей среды. Контакты для связи с компанией.']:
                page=doc.new_page()
                page.insert_htmlbox((50,50,550,200),text)
            doc.save(pdf)
        return [dict(title=name+' Годовой отчёт',year=2024,type='ГО',pages=3,company=name,
                     url='https://example.org/report.pdf',path=str(pdf),code='TST')]

    def test_pdf_layers_are_bound_to_complete_source(self):
        import flow_pdf, flow_pages, os, shutil, sqlite3
        from contextlib import closing
        with tempfile.TemporaryDirectory() as work, patch.dict(os.environ,STATE_DIRECTORY=work):
            root=Path(work)
            row=self.new_report('Тест',root/'original',None)[0]
            def attempt(n,refresh=False):
                tmp=root/str(n)
                tmp.mkdir()
                pdf=tmp/'new.pdf'
                shutil.copyfile(row['path'],pdf)
                if n==5:
                    with pdf.open('ab') as f: f.write(b'\\n%changed\\n')
                _,proof,reviews=flow_pdf.process([dict(row,path=pdf)],'Тест',tmp,lambda *_:None,refresh)
                info=reviews['TST-2024-ГО']
                return info['reused_text'],info['pages'],proof,(tmp/'md/TST-2024-ГО.md').read_bytes()
            first=attempt(1)
            self.assertFalse(first[0])
            with patch('flow_pdf.convert',side_effect=AssertionError('Redundant conversion')):
                self.assertEqual(attempt(2),(True,*first[1:]))
            with closing(sqlite3.connect(flow_pages.database())) as db, db:
                db.execute("UPDATE layers SET body=X'00'")
            self.assertEqual(attempt(3),first)
            self.assertEqual(attempt(4,refresh=True),first)
            self.assertFalse(attempt(5)[0])
            with closing(sqlite3.connect(flow_pages.database())) as db, db:
                db.execute('UPDATE layers SET created=0')
            self.assertFalse(attempt(6)[0])
            with patch('flow_pages.TTL',0):
                self.assertFalse(attempt(7)[0])

    def test_roundtrip(self):
        stages=[]
        def update(**s):
            stages.append(s['stage'])
        model_answers=[{'items':[[999,'ER','такого текста в PDF нет']]},
                       {'items':[[1,'ER','выбросы предприятия уменьшились']]}]
        with tempfile.TemporaryDirectory() as work, patch('discovery.discover',self.new_report), \
            patch('evidence.fetch_public',side_effect=ValueError('unavailable')), \
            patch.object(flow_run.Reviewer,'request',side_effect=model_answers) as model:
            root=Path(work).resolve()
            with patch('flow_export.REVISION', 'local'):
                data=flow_run.run('Тест',root,root,update)
            self.assertEqual(sorted(set(stages)),list(range(7)))
            self.assertEqual(stages,sorted(stages))
            self.assertEqual(model.call_count,2)
            self.assertEqual(data['summary']['claims'],1)
            self.assertEqual(data['summary']['open'],1)
            self.assertIsNone(data['summary']['score'])
            check(root/'result.zip',root/'result.xlsx')
            with ZipFile(root/'result.zip') as z:
                import re
                from urllib.parse import unquote
                guide = z.read('Тест/README.md').decode()
                self.assertNotIn('/blob/local/', guide)
                self.assertIn('Независимых подтверждений', guide)
                self.assertIn('Итоговый Excel', guide)
                links = re.findall(r'\]\(([^)]+)\)', guide)
                self.assertTrue(links[0].startswith('Реестры/'))
                for link in links:
                    self.assertIn('Тест/' + unquote(link), z.namelist())
                card=json.loads(z.read('Тест/Проверка/scorecard.json'))
                self.assertEqual(card['scale_mode'],'sqrt')
                self.assertEqual(card['weights_used']['missed_goals_rate'],.30)
                self.assertEqual(card['weights_used']['declaration_rate'],.10)
                calls=json.loads(z.read('Тест/Источники/calls.json'))['requests'][0]
                self.assertTrue(calls['retried'] and calls['model_ok'])
                self.assertEqual(calls['model_ids'],1)
                self.assertEqual(calls['candidates_without_anchor'],0)
                self.assertIn('Тест/Проверка/Заключения/Тест.xlsx',z.namelist())
                self.assertEqual(len(json.loads(z.read('Тест/Источники/decisions.json'))),1)

    def test_agent_labels_require_exact_pdf_and_complete_set(self):
        from flow_extract import agent_review
        reports=[dict(report_id='A',pdf_source_sha256='abc',packaged_md_sha256='def')]
        bundles=[('prompt',{1:('A','1.1','В 2024 году объём выбросов снизился на 20 %.')})]
        with tempfile.TemporaryDirectory() as tmp:
            output=Path(tmp)/'review.json'
            agent_review(reports,bundles,'rules',output,None)
            blank=json.loads(output.read_bytes())
            for invalid in (blank, dict(blank,rows=[]),
                            dict(blank,rows=[['A','1.1','новая цитата','ER']])):
                output.write_text(json.dumps(invalid))
                with self.assertRaises(RunError):
                    agent_review(reports,bundles,'rules',output,output)
            blank['rows'][0][-1]='ER'
            output.write_text(json.dumps(blank))
            labels=agent_review(reports,bundles,'rules',output,output)
            self.assertEqual(labels['A','1.1'][0],'ER')
            reports[0]['pdf_source_sha256']='changed'
            with self.assertRaises(RunError):
                agent_review(reports,bundles,'rules',output,output)

    def test_more_than_six_packets_without_paid_access(self):
        import flow_extract
        import flow_model
        import os
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,ESG_REMOTE_MODEL='0'):
            job=Path(tmp)
            found=self.new_report('Тест',job/'download',None)
            reports,proof,reviews=flow_run.flow_pdf.process(found,'Тест',job,lambda *_:None)
            original=flow_extract.packets(reports)
            bundles=original[1]+[('empty',{})]*7
            with patch('flow_extract.packets',return_value=(original[0],bundles)):
                records,requests=flow_extract.classify(reports,proof,reviews,job,flow_model.Reviewer(),lambda *_:None)
            self.assertEqual(len(requests),len(bundles))
            self.assertEqual(len(records),1)
            self.assertFalse(any(item['model_ok'] for item in requests))

    def test_prepare_and_agent_review_preserve_explicit_label_and_missing_type(self):
        import shutil
        import os
        def documents(name,folder,progress,**kwargs):
            folder.mkdir()
            pdf=folder/'copy.pdf'
            shutil.copyfile(original['path'],pdf)
            kwargs['omissions'].append(dict(year=2024,type='ОУР',reason='Нет доступа'))
            return [dict(original,path=str(pdf))]
        with tempfile.TemporaryDirectory() as work, patch.dict(os.environ, ESG_LOCAL_CHECKOUT='1'), \
                patch('discovery.discover',documents), patch('evidence.fetch_public',side_effect=ValueError()), \
                patch.object(flow_run.Reviewer,'request',side_effect=AssertionError('No paid model')):
            root=Path(work).resolve()
            original=self.new_report('Тест',root/'original',None)[0]
            first,second=root/'first',root/'second'
            first.mkdir()
            second.mkdir()
            args=flow_run.run('Тест',first,first,lambda **_:None,prepare=True)
            self.assertEqual(args['candidates'],1)
            self.assertFalse((first/'result.xlsx').exists())
            source=first/'review.json'
            review=json.loads(source.read_bytes())
            review['rows'][0][-1]='SR'
            source.write_text(json.dumps(review))
            with patch.object(flow_run.flow_local.local,'prior_rows',
                              side_effect=AssertionError('Historical rows mixed into current job')) as archive:
                result=flow_run.run('Тест',second,second,lambda **_:None,review=source)
                self.assertIs(flow_run.flow_local.local.prior_rows,archive)
                archive.assert_not_called()
            self.assertEqual(result['summary']['omissions'][0]['type'],'ОУР')
            self.assertTrue(result['summary']['needs_review'])
            with ZipFile(second/'result.zip') as z:
                records=json.loads(z.read('Тест/Данные/TST-2024-ГО.json'))
                self.assertEqual(records['claims'][0]['review']['accepted'],'SR')
            check(second/'result.zip',second/'result.xlsx',pdf=second/'pdf')

    def test_missing(self):
        with tempfile.TemporaryDirectory() as work, patch('discovery.discover',return_value=[]), \
            patch.object(flow_run.Reviewer,'request') as model:
            with self.assertRaises(RunError):
                flow_run.run('Нет компании',Path(work),Path(work),lambda **_:None)
            model.assert_not_called()
            self.assertFalse(list(Path(work).iterdir()))


if __name__=='__main__':
    unittest.main()
