from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from research_selected import next_jobs, pdf_candidates, save_attempt


class ResearchQueueTests(unittest.TestCase):
    def test_unattempted_claims_run_before_retries(self):
        names = ('retry', 'new', 'done', 'retry-once')
        jobs = [{'claim': {'id': name}, 'report': {'company_id': 'A', 'report_id': 'A-2023'}} for name in names]
        with TemporaryDirectory() as scratch:
            directory = Path(scratch)
            for name, record in {
                'retry': {'status': 'partial', 'attempt_count': 2},
                'retry-once': {'status': 'failed'},
                'done': {'status': 'complete'},
            }.items():
                (directory / f'{name}.json').write_text(json.dumps(record))
            order = [job['claim']['id'] for job, _, _ in next_jobs(jobs, directory)]
        self.assertEqual(order, ['new', 'retry-once', 'retry'])

    def test_pdf_candidate_supplies_the_original_page_text(self):
        import pymupdf
        report = {'report_id': 'R', 'physical_pages': 2}
        rows = [{'Заявление ID': 'one', 'Точная цитата': 'The enterprise measured 9 tonnes',
                 'Страница': 1}]
        with TemporaryDirectory() as directory:
            doc = pymupdf.open()
            doc.new_page().insert_text((30, 40), 'Previous period')
            doc.new_page().insert_text((30, 40), 'The enterprise measured 9 tonnes')
            doc.save(Path(directory) / 'R.pdf')
            doc.close()
            hit = pdf_candidates(report, rows, {'one': None}, Path(directory))['one']
        self.assertEqual(hit[0], 2)
        self.assertIn('measured 9 tonnes', hit[1])

    def test_same_attempt_count_rotates_companies(self):
        jobs = [{'claim': {'id': name}, 'report': {'company_id': company, 'report_id': f'{company}-2023'}}
                for name, company in [('one', 'A'), ('two', 'A'), ('three', 'B')]]
        with TemporaryDirectory() as directory:
            order = [job['claim']['id'] for job, _, _ in next_jobs(jobs, Path(directory))]
        self.assertEqual(order, ['one', 'three', 'two'])

    def test_unchecked_reports_run_before_additional_claims_from_reviewed_reports(self):
        inputs = [('done', 'A', 'A-2023'), ('one', 'A', 'A-2023'), ('two', 'A', 'A-2023'),
                  ('three', 'A', 'A-2024'), ('four', 'B', 'B-2023')]
        jobs = [{'claim': {'id': name}, 'report': {'company_id': company, 'report_id': report}}
                for name, company, report in inputs]
        with TemporaryDirectory() as scratch:
            directory = Path(scratch)
            (directory / 'done.json').write_text(json.dumps({'status': 'partial', 'attempt_count': 1}))
            order = [job['claim']['id'] for job, _, _ in next_jobs(jobs, directory)]
        self.assertEqual(order, ['three', 'four', 'one', 'two', 'done'])

    def test_failed_retry_preserves_the_last_valid_partial_result(self):
        previous = {'status': 'partial', 'research_run': 'r1', 'attempt_count': 1}
        saved = save_attempt({'status': 'failed', 'research_run': 'r2'}, previous)
        self.assertEqual(saved['status'], 'partial')
        self.assertEqual(saved['research_run'], 'r1')
        self.assertEqual(saved['last_attempt_status'], 'failed')
        self.assertEqual(saved['attempt_count'], 2)
