"""Offline batch regression tests. No network, stored packets or model required."""
from pathlib import Path
import tempfile
import unittest
import pymupdf

import run_local as batch
from local_selection import classify, supplement
from pdf_index import extract, read


class OfflineBatch(unittest.TestCase):
    def setUp(self):
        self.policy, _ = batch.config()
        self.sentence = 'В 2024 году объём водопотребления предприятия снизился на 12,7% к предыдущему году.'

    def test_quality_filter(self):
        self.assertEqual(classify(self.sentence, '2024', self.policy), 'E')
        self.assertEqual(classify('В 2024 году несчастных случаев со смертельным исходом на предприятии не было.',
                                  '2024', self.policy), 'S')
        for s in ('Программа предусматривает внедрение технологий для снижения потребления газа на 10%.',
                  'Показатель 2020 2021 2022 2023 2024 Уровень травматизма снизился на 10%.',
                  'По сценарию в 2024 году на предприятии произошли три аварии со смертельным исходом.',
                  self.sentence.replace('2024', '2022')):
            self.assertIsNone(classify(s,'2024',self.policy))

    def test_source_has_to_match_same_page(self):
        with tempfile.TemporaryDirectory() as root:
            data = Path(root)/'report.md'
            data.write_text(f'<!-- pdf_page: 1 -->\n<p>{self.sentence}</p>\n<!-- pdf_page: 2 -->\n')
            report = dict(report_id='DEMO-2024-ОУР',year='2024',repository_path=str(data))
            layer = batch.checks.normalized(self.sentence)
            self.assertFalse(list(supplement(report,{1:[''],2:[layer]},self.policy)))
            result = list(supplement(report,{1:[layer],2:['']},self.policy))
            self.assertEqual([x['page'] for x in result],[1])
            self.assertEqual(result[0]['statement'],self.sentence)

    def test_cross_year_requires_same_value(self):
        a = batch.checks.normalized(self.sentence)
        self.assertEqual(batch.comparison(self.sentence,{'2025':' '+a+' '}),'Точный повтор в 2025')
        self.assertEqual(batch.comparison(self.sentence,{'2025':' '+a.replace('12','14')+' '}),'Точного повтора нет')
        self.assertEqual(batch.comparison(self.sentence,{}),'Нет других лет')

    def test_same_page_different_numbers(self):
        self.assertFalse(batch.duplicate(self.sentence,self.sentence.replace('12,7','12,8')))
        self.assertTrue(batch.duplicate(self.sentence,self.sentence.lower()))

    def test_display_glyphs_preserve_digits(self):
        self.assertEqual(batch.display_text('\uf0b7 0,3% в 2024–2025 годах'),'• 0,3% в 2024–2025 годах')

    def test_only_direct_https_sources(self):
        self.assertTrue(batch.safe_source('https://example.org/report.pdf'))
        for url in ['https://vertexaisearch.cloud.google.com/r','file:///tmp/1','https://test@host/','']:
            self.assertFalse(batch.safe_source(url))

    def test_cache_integrity_and_pdf_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = (dict(report_id='test',physical_pages=1), root, root)
            def make(text):
                with pymupdf.open() as pdf:
                    pdf.new_page().insert_text((20,40),text)
                    (root/'test.pdf').write_bytes(pdf.tobytes())
            make('v1 100')
            _, path, used = extract(args)
            self.assertFalse(used)
            self.assertIn('v1 100',read(path)[1])
            self.assertTrue(extract(args)[2])
            path.write_bytes(b'broken')
            self.assertFalse(extract(args)[2])
            make('v2 101')
            _, changed, used = extract(args)
            self.assertFalse(used)
            self.assertNotEqual(path,changed)
            self.assertIn('v2 101',read(changed)[1])

    def test_equal_source_two_different_targets(self):
        rows = [dict(id=i,source='TEST, с. 1',quote='Один абзац.') for i in ('a','b')]
        gold = {i:{'отчёт':'TEST','страница отчёта':'1','текст заявления':'Один абзац.',
                   'gold_reason':i} for i in ('a','b')}
        batch.explain_shared_quotes(rows, gold)
        self.assertEqual([x['scope'] for x in rows],['a','b'])
        gold['a']['текст заявления']='Другой абзац.'
        batch.explain_shared_quotes(rows, gold)
        self.assertIn('Уточнить',rows[0]['scope'])
