import importlib.util
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from run_longitudinal import event_rows, normalized

spec = importlib.util.spec_from_file_location('corpus_controller', (Path(__file__).resolve().parents[3] / '06_Прогон_корпуса/run_corpus.py'))
controller = importlib.util.module_from_spec(spec)
spec.loader.exec_module(controller)


class IntegrityTests(unittest.TestCase):
    def test_event_screen_returns_late_disclosure_for_review(self):
        reports = {
            'R2024': {'report_id': 'R2024', 'company_id': 'R', 'year': '2024'},
            'R2025': {'report_id': 'R2025', 'company_id': 'R', 'year': '2025'},
        }
        event = {'date': '2024-01-02', 'company': 'R', 'event': 'Муниципальная авария',
                 'materiality': 'Авария указана ведомством', 'anchors': ['посёлок', 'трубопровод'],
                 'url': 'https://example.org/event'}
        pages = {'R2024': {1: normalized('отчёт без подробностей')},
                 'R2025': {5: normalized('посёлок и трубопровод упомянуты')}}
        with patch('run_longitudinal.read_json', return_value={}):
            result = event_rows([event], {'Внешние факты': []}, reports, pages, None)
        self.assertEqual(result['R'][0][3:5], ('Найдено позднее упоминание — сверить раскрытие',
                                             'R2025, с. 5'))

    def test_unfinished_batches_cannot_be_complete(self):
        self.assertEqual(controller.extraction_status(10, 9, 0, []), 'Частичное извлечение')

    def test_pending_pdf_is_visible_after_all_batches(self):
        self.assertIn('открытые блоки/PDF', controller.extraction_status(10, 10, 1, []))

    def test_fully_covered_md_does_not_claim_external_verification(self):
        self.assertIn('фактчекинг открыты', controller.extraction_status(10, 10, 0, []))

    def test_invalid_response_blocks_ready_status(self):
        self.assertEqual(controller.extraction_status(10, 10, 0, [{}]), 'Требуется разбор отклонённых ответов')

    def test_same_local_ids_in_different_batches_preserve_both_claims(self):
        def sample(batch):
            return {'batch_id': batch, 'claims': [{'id': 'c001', 'statement': 'exact quote'}],
                    'coverage': [{'claim_ids': ['c001']}]}
        first, second = sample('report_b1'), sample('report_b2')
        a, trace = controller.canonical_batch(first)
        b, _ = controller.canonical_batch(second)
        self.assertNotEqual(a['claims'][0]['id'], b['claims'][0]['id'])
        self.assertEqual(a['coverage'][0]['claim_ids'], [a['claims'][0]['id']])
        self.assertEqual(first['claims'][0]['id'], 'c001')
        self.assertEqual(a['claims'][0]['statement'], first['claims'][0]['statement'])
        self.assertEqual(trace[0]['original_id'], 'c001')

    def test_md_only_pending_classification_prevents_ready_status(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            accepted = root / 'cache/accepted'
            accepted.mkdir(parents=True)
            (accepted / 'report_b1.json').write_text('{}')
            (root / 'cache/prepared').mkdir()
            report = {'report_id': 'report', 'repository_path': 'source.md',
                      'packaged_md_sha256': 'hash', 'company': 'Company',
                      'company_id': 'company', 'physical_pages': 1}
            manifest = {'source_sha256': 'hash', 'prompt_sha256': 'prompt',
                        'batches': [{'id': 'report_b1'}]}
            data = {'batch_id': 'report_b1', 'claims': [
                {'id': 'c1', 'statement': 'Точная цитата', 'block': 'E', 'type': 'результат', 'source_status': 'md_only',
                 'decision': {'classification_status': 'pending'}}],
                'coverage': [{'block_id': 'b1', 'status': 'extracted', 'claim_ids': ['c1']}]}
            stats = {'pending_claims': 0, 'pending_blocks': 0, 'pending_classifications': 1}
            with patch.object(controller, 'cache_for', return_value=root / 'cache'), \
                    patch.object(controller, 'OUTPUT', root / 'output'), \
                    patch.object(controller.worker.base, 'sha', return_value='hash'), \
                    patch.object(controller.worker.base, 'workspace', return_value=(manifest, set())), \
                    patch.object(controller.worker.profile, 'policy_for'), \
                    patch.object(controller.worker.profile, 'check', return_value=(data, stats)):
                summary, _ = controller.inspect_report(report)
            self.assertEqual(summary['accepted_batches'], summary['total_batches'])
            self.assertEqual(summary['pending_claims'] + summary['pending_blocks'], 0)
            self.assertEqual(summary['pending_classifications'], 1)
            self.assertIn('неоднозначные классификации', summary['status'])
            self.assertNotIn('Охват MD заявлен', summary['status'])

    def test_pending_classifications_reach_totals_csv_and_company_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = {'report_id': 'report', 'company_id': 'company', 'company': 'Company'}
            summary = {**report, 'pages': 1, 'total_batches': 1, 'accepted_batches': 1,
                       'candidate_claims': 1, 'pending_blocks': 0, 'pending_claims': 0,
                       'pending_classifications': 2, 'status': 'Требуется классификация',
                       'pdf_review': 'Открыта', 'factcheck': 'Открыт'}
            with patch.object(controller, 'HERE', root), \
                    patch.object(controller, 'OUTPUT', root / 'output'), \
                    patch.object(controller, 'registry', return_value=[report]), \
                    patch.object(controller, 'inspect_report', return_value=(summary, {})):
                result = controller.snapshot()
            self.assertEqual(result['totals']['pending_classifications'], 2)
            with (root / 'Сводка_прогона.csv').open(encoding='utf-8-sig', newline='') as stream:
                row = next(csv.DictReader(stream, delimiter=';'))
            self.assertEqual(row['pending_classifications'], '2')
            markdown = (root / 'output/Company/Сводка_компании.md').read_text(encoding='utf-8')
            self.assertIn('Неоднозначных классификаций', markdown)
            self.assertIn('| 0 | 0 | 2 |', markdown)

    def test_old_complete_result_without_mandatory_risk_checks_is_not_current(self):
        packet = controller.worker.base.read(controller.PROJECT / 'Системное/03_Фактчекинг/Агент/examples/synthetic_response.json')
        review = {'report_id': 'report', 'claim_id': 'claim', 'packaged_md_sha256': 'hash',
                  'quote': packet['quote'], 'review_sha256': 'review-v1'}
        case = {'result': {'status': 'complete', 'packet': packet}, 'report_id': 'report',
                'claim_id': 'claim', 'source_sha256': 'hash', 'source_review_sha256': 'review-v1',
                'verification_policy_sha256': controller.verification_policy_sha256()}
        self.assertTrue(controller.current_research_complete(case, review))
        self.assertFalse(controller.current_research_complete(case))
        self.assertFalse(controller.current_research_complete(case, {**review, 'review_sha256': 'review-v2'}))
        packet.pop('risk_checks')
        self.assertFalse(controller.current_research_complete(case, review))

    def test_external_research_can_start_from_partial_extraction(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = {'report_id': 'report', 'company': 'Company', 'packaged_md_sha256': 'hash'}
            claim = {'id': 'batch::c1', 'statement': 'Точная цитата'}
            summary = {'accepted_batches': 1, 'total_batches': 100}
            packet = controller.worker.base.read(controller.PROJECT / 'Системное/03_Фактчекинг/Агент/examples/synthetic_response.json')
            result = {'status': 'complete', 'packet': packet}
            review = {'report_id': 'report', 'claim_id': claim['id'], 'packaged_md_sha256': 'hash',
                      'quote': packet['quote'], 'review_sha256': 'review-v1'}
            with patch.object(controller, 'OUTPUT', root / 'output'), \
                    patch.object(controller, 'CONTROL', root / 'control'), \
                    patch.object(controller, 'registry', return_value=[report]), \
                    patch.object(controller, 'inspect_report', return_value=(summary, {'claims': [claim]})), \
                    patch.object(controller, 'source_review_for', return_value=review), \
                    patch.object(controller, 'snapshot'), \
                    patch.object(controller.worker, 'search_claim', return_value=result) as search:
                self.assertTrue(controller.research_step())
                search.assert_called_once()
                self.assertEqual(search.call_args.args[0]['source_review'], review)
                case = controller.worker.base.read(controller.research_path(report, claim))
                self.assertEqual(case['source_review_sha256'], review['review_sha256'])
                self.assertFalse(controller.research_step())
                self.assertEqual(search.call_count, 1)

    def test_controller_lock_excludes_a_second_owner_until_release(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(controller, 'CONTROL', Path(directory)):
                with controller.exclusive():
                    with self.assertRaises(OSError), controller.exclusive():
                        self.fail('unexpected concurrent lock acquisition')
                with controller.exclusive():
                    self.assertTrue((Path(directory) / 'runner.lock').exists())


class SourceReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'source_reviews.json'
        self.report = {'report_id': 'reviewed-report', 'packaged_md_sha256': 'a' * 64, 'physical_pages': 10}
        self.claim = {'id': 'batch::claim', 'statement': 'Точная цитата', 'evidence': [
            {'role': 'statement', 'block_id': 'reviewed-report:p7:b1', 'quote': 'Точная цитата'},
            {'role': 'context', 'block_id': 'reviewed-report:p8:b2', 'quote': 'Контекст'},
        ]}
        self.record = {
            'report_id': self.report['report_id'], 'packaged_md_sha256': self.report['packaged_md_sha256'],
            'claim_id': self.claim['id'], 'quote': self.claim['statement'], 'status': 'verified',
            'pdf_sha256': 'b' * 64, 'method': 'Визуальная сверка',
            'reviewed_by': 'reviewer', 'reviewed_at': '2026-12-14T10:00:00+05:00',
            'source_locator': {'pdf_page': 7, 'section': 'Технологические показатели'},
        }

    def write_registry(self, *records):
        self.path.write_text(json.dumps({'schema_version': 1, 'reviews': records}, ensure_ascii=False),
                             encoding='utf-8')

    def lookup(self):
        return controller.source_review_for(self.report, self.claim, self.path)

    def test_handoff_carries_exact_identity_locator_and_provenance(self):
        self.write_registry(self.record)
        handoff = self.lookup()
        self.assertEqual(handoff['status'], 'verified')
        self.assertEqual(handoff['quote'], self.claim['statement'])
        self.assertEqual(handoff['source_locator'], self.record['source_locator'])
        self.assertEqual(json.loads(handoff['locator']), self.record['source_locator'])
        self.assertEqual(handoff['pdf_sha256'], self.record['pdf_sha256'])
        self.assertEqual(handoff['proof_sha256'], controller.worker.base.sha(self.path))
        self.assertEqual(handoff['reviewed_by'], self.record['reviewed_by'])
        self.write_registry(self.record, {**self.record, 'claim_id': 'unrelated'})
        self.assertEqual(self.lookup()['review_sha256'], handoff['review_sha256'])
        self.assertNotEqual(self.lookup()['proof_sha256'], handoff['proof_sha256'])

    def test_stale_cross_report_unverified_or_incomplete_rows_fail_closed(self):
        invalid_values = (
            {'report_id': 'another-report'}, {'claim_id': 'another-claim'}, {'packaged_md_sha256': '1' * 64},
            {'quote': self.record['quote'] + ' '}, {'status': 'pending'}, {'reviewed_by': ' '},
            {'method': ''}, {'reviewed_at': '2026-12-14'}, {'pdf_sha256': 'missing'},
            {'source_locator': {'pdf_page': 8, 'section': 'точный заголовок'}},
            {'source_locator': {'pdf_page': 7}},
            {'source_locator': {'pdf_page': 7, 'bbox': [30, 20, 10, 40], 'coordinate_system': 'points'}},
        )
        for values in invalid_values:
            with self.subTest(values=values):
                self.write_registry({**self.record, **values})
                self.assertIsNone(self.lookup())
        self.write_registry(self.record, self.record)
        self.assertIsNone(self.lookup())

    def test_pdf_version_mismatch_and_unanchored_quote_fail_closed(self):
        self.write_registry(self.record)
        self.report['pdf_sha256'] = 'c' * 64
        self.assertIsNone(self.lookup())
        self.report.pop('pdf_sha256')
        self.claim['evidence'][0]['block_id'] = 'another-report:p7:b1'
        self.assertIsNone(self.lookup())
        self.claim['evidence'] = [
            {'role': 'statement', 'block_id': 'reviewed-report:p7:b1', 'quote': 'Точная'},
            {'role': 'statement', 'block_id': 'reviewed-report:p8:b2', 'quote': 'цитата'},
        ]
        self.assertIsNone(self.lookup())
        self.claim['evidence'][1]['block_id'] = 'reviewed-report:p7:b2'
        self.assertIsNotNone(self.lookup())
        self.claim['evidence'].clear()
        self.assertIsNone(self.lookup())

    def test_legacy_proof_restricted_to_report_version_exact_page_and_quote(self):
        proof = controller.worker.base.read(controller.PROJECT / controller.LEGACY_REVIEW)
        record = proof['claims'][0]
        quote, page = record['output_locator']['excerpt'], record['pdf_page']
        self.report.update(report_id='GAZP-2023-ЭО', physical_pages=84,
                           packaged_md_sha256=proof['patched_output']['sha256'])
        self.claim.update(statement=quote, evidence=[
            {'role': 'statement', 'block_id': f'GAZP-2023-ЭО:p{page}:b1', 'quote': quote}])
        self.assertIsNone(self.lookup())
        self.path.write_text('{', encoding='utf-8')
        self.assertIsNone(self.lookup())
        self.write_registry()
        self.assertEqual(self.lookup()['proof_file'], str(Path(controller.LEGACY_REVIEW)))
        self.write_registry({**self.record, **self.report, 'claim_id': self.claim['id'], 'status': 'pending'})
        self.assertIsNone(self.lookup())
        self.write_registry()
        self.claim['evidence'][0]['block_id'] = f'GAZP-2023-ЭО:p{page + 1}:b1'
        self.assertIsNone(self.lookup())


if __name__ == '__main__':
    unittest.main()
