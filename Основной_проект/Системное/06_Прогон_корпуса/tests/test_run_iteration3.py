import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[3] / '06_Прогон_корпуса'
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import run_corpus
import run_iteration3


class AutoTextReviewTests(unittest.TestCase):
    def setUp(self):
        self.report = {
            'report_id': 'SHLZ-2024-ОУР',
            'company_id': 'SHLZ',
            'year': '2024',
            'packaged_md_sha256': 'a' * 64,
            'physical_pages': 56,
            'repository_path': '00_Отчёты/Щербинский лифтостроительный завод/SHLZ-2024-ОУР.md',
        }
        self.single_page_claim = {
            'id': 'SHLZ-2024-ОУР_b0004::c1',
            'statement': 'Первая часть цитаты. Вторая часть цитаты.',
            'evidence': [
                {'role': 'statement', 'block_id': 'SHLZ-2024-ОУР:p4:b10', 'quote': 'Первая часть цитаты.'},
                {'role': 'statement', 'block_id': 'SHLZ-2024-ОУР:p4:b12', 'quote': 'Вторая часть цитаты.'},
                {'role': 'context', 'block_id': 'SHLZ-2024-ОУР:p5:b1', 'quote': 'Контекст'},
            ],
        }
        self.multi_page_claim = {
            'id': 'SHLZ-2024-ОУР_b0004::c2',
            'statement': 'Начало на странице 4. Продолжение на странице 5.',
            'evidence': [
                {'role': 'statement', 'block_id': 'SHLZ-2024-ОУР:p4:b20', 'quote': 'Начало на странице 4.'},
                {'role': 'statement', 'block_id': 'SHLZ-2024-ОУР:p5:b2', 'quote': 'Продолжение на странице 5.'},
            ],
        }
        self.unanchored_claim = {
            'id': 'SHLZ-2024-ОУР_b0004::c3',
            'statement': 'Цитата без точной опоры.',
            'evidence': [
                {'role': 'statement', 'block_id': 'SHLZ-2024-ОУР:p4:b30', 'quote': 'Другой текст.'},
            ],
        }

    def test_auto_text_handoff_is_deterministic_and_fail_closed(self):
        with patch.object(run_corpus, 'now', side_effect=[
            '2026-12-14T23:00:00+05:00',
            '2026-12-14T23:05:00+05:00',
        ]):
            first = run_corpus.auto_text_source_review_for(self.report, self.single_page_claim)
            second = run_corpus.auto_text_source_review_for(self.report, self.single_page_claim)

        self.assertIsNotNone(first)
        self.assertEqual(first['status'], 'verified')
        self.assertEqual(first['method'], 'auto_text_layer')
        self.assertEqual(first['review_level'], 'text_layer')
        self.assertTrue(first['requires_pdf_raster_for_contradicted'])
        self.assertEqual(first['reviewed_by'], 'auto_text_layer')
        self.assertEqual(first['proof_file'], self.report['repository_path'])
        self.assertEqual(first['proof_sha256'], self.report['packaged_md_sha256'])
        self.assertIsNone(first['pdf_sha256'])
        self.assertEqual(first['source_locator'], {
            'pdf_page': 4,
            'section': 'auto_text_layer_evidence_match',
            'block_ids': ['SHLZ-2024-ОУР:p4:b10', 'SHLZ-2024-ОУР:p4:b12'],
        })
        self.assertEqual(json.loads(first['locator']), first['source_locator'])
        self.assertTrue(run_corpus.valid_source_locator(first['source_locator'], 4))
        self.assertNotEqual(first['reviewed_at'], second['reviewed_at'])
        self.assertEqual(first['review_sha256'], second['review_sha256'])

        with_pdf_sha = {**self.report, 'pdf_sha256': 'b' * 64}
        self.assertEqual(
            run_corpus.auto_text_source_review_for(with_pdf_sha, self.single_page_claim)['pdf_sha256'],
            'b' * 64,
        )

        # Manual gate remains strict and unaffected by auto_text_source_review_for.
        self.assertIsNone(run_corpus.source_review_for(self.report, self.single_page_claim))

        # Fail-closed cases.
        self.assertIsNone(run_corpus.auto_text_source_review_for(self.report, self.multi_page_claim))
        self.assertIsNone(run_corpus.auto_text_source_review_for(self.report, self.unanchored_claim))
        self.assertIsNone(run_corpus.auto_text_source_review_for(
            self.report, {**self.single_page_claim, 'quote': 'Другая цитата'},
        ))
        self.assertIsNone(run_corpus.auto_text_source_review_for(
            self.report, {**self.single_page_claim, 'evidence': []},
        ))
        self.assertIsNone(run_corpus.auto_text_source_review_for(
            {**self.report, 'physical_pages': 3}, self.single_page_claim,
        ))
        self.assertIsNone(run_corpus.auto_text_source_review_for(
            {**self.report, 'packaged_md_sha256': 'bad-sha'}, self.single_page_claim,
        ))
        self.assertIsNone(run_corpus.auto_text_source_review_for(
            self.report, {**self.single_page_claim, 'id': '   '},
        ))

    def _complete_result(self, claim, verdict):
        packet = run_corpus.worker.base.read(
            run_corpus.PROJECT / 'Системное/03_Фактчекинг/Агент/examples/synthetic_response.json',
        )
        base_evidence = packet['evidence'][0]
        if verdict == 'false':
            evidence = [{**base_evidence, 'id': 'e1', 'relation': 'contradicts'}]
            aspects = [{**packet['aspects'][0], 'status': 'contradicted', 'evidence_ids': ['e1']}]
        elif verdict == 'partial':
            evidence = [
                {**base_evidence, 'id': 'e1', 'relation': 'supports'},
                {**base_evidence, 'id': 'e2', 'relation': 'contradicts'},
            ]
            aspects = [
                {**packet['aspects'][0], 'status': 'supported', 'evidence_ids': ['e1']},
                {**packet['aspects'][0], 'id': 'a2', 'proposition': 'second part',
                 'status': 'contradicted', 'evidence_ids': ['e2']},
            ]
        else:
            evidence = packet['evidence']
            aspects = packet['aspects']
        packet = {
            **packet,
            'claim_id': claim['id'],
            'source_sha256': self.report['packaged_md_sha256'],
            'quote': claim['statement'],
            'verdict': verdict,
            'evidence': evidence,
            'aspects': aspects,
            'research_status': 'complete',
        }
        result = {'status': 'complete', 'packet': packet}
        if verdict in {'partial', 'false'}:
            contract = run_corpus.worker.factcheck
            result['human_review'] = {
                'claim_id': packet['claim_id'], 'revision': packet['revision'],
                'packet_sha256': contract.packet_digest(packet),
                'reviewer': 'synthetic second reviewer', 'reason': 'fixture comparison',
                'checked_originals': True, 'decision': 'approve', 'reviewed_at': packet['checked_at']}
        return result

    def test_review_claims_preserves_manual_gate_by_default(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'report'
            state = Path(directory) / 'state'
            summary = {'claims': [self.single_page_claim, self.multi_page_claim]}
            with patch.object(run_iteration3.worker, 'search_claim') as search:
                started, counts = run_iteration3.review_claims(
                    self.report, summary, root, state, None, set(), 10,
                )
            search.assert_not_called()
            self.assertEqual(started, 0)
            self.assertEqual(counts, {
                'source_review_pending': 2,
                'auto_text_reviewed': 0,
                'research_complete': 0,
                'research_open': 0,
                'pdf_raster_required': 0,
            })

    def test_review_claims_auto_text_unlocks_caches_and_flags_contradicted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'report'
            state = Path(directory) / 'state'
            summary = {'claims': [self.single_page_claim, self.multi_page_claim]}
            result = self._complete_result(self.single_page_claim, 'false')

            with patch.object(run_iteration3.worker, 'search_claim', return_value=result) as search:
                started, counts = run_iteration3.review_claims(
                    self.report, summary, root, state, None, set(), 10, auto_text_review=True,
                )
                self.assertEqual(started, 1)
                self.assertEqual(search.call_count, 1)
                self.assertEqual(counts, {
                    'source_review_pending': 1,
                    'auto_text_reviewed': 1,
                    'research_complete': 1,
                    'research_open': 0,
                    'pdf_raster_required': 1,
                })

                # Second run reuses cached research via deterministic review_sha256.
                started_again, counts_again = run_iteration3.review_claims(
                    self.report, summary, root, state, None, set(), 10, auto_text_review=True,
                )
                self.assertEqual(started_again, 0)
                self.assertEqual(search.call_count, 1)
                self.assertEqual(counts_again, counts)

    def test_review_claims_partial_flags_raster_but_true_and_manual_do_not(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'report'
            state = Path(directory) / 'state'
            second_single = {
                'id': 'SHLZ-2024-ОУР_b0004::c4',
                'statement': 'Подтверждаемое заявление.',
                'evidence': [
                    {'role': 'statement', 'block_id': 'SHLZ-2024-ОУР:p6:b1', 'quote': 'Подтверждаемое заявление.'},
                ],
            }
            manual_claim = {
                'id': 'SHLZ-2024-ОУР_b0004::c5',
                'statement': 'Ручная сверка PDF.',
                'evidence': [
                    {'role': 'statement', 'block_id': 'SHLZ-2024-ОУР:p7:b1', 'quote': 'Ручная сверка PDF.'},
                ],
            }
            reviews_path = Path(directory) / 'source_reviews.json'
            reviews_path.write_text(json.dumps({
                'schema_version': 1,
                'reviews': [{
                    'report_id': self.report['report_id'],
                    'packaged_md_sha256': self.report['packaged_md_sha256'],
                    'claim_id': manual_claim['id'],
                    'quote': manual_claim['statement'],
                    'status': 'verified',
                    'pdf_sha256': 'c' * 64,
                    'method': 'Визуальная сверка',
                    'reviewed_by': 'reviewer',
                    'reviewed_at': '2026-12-14T10:00:00+05:00',
                    'source_locator': {'pdf_page': 7, 'section': 'Раздел'},
                }],
            }, ensure_ascii=False), encoding='utf-8')

            summary = {'claims': [self.single_page_claim, second_single, manual_claim]}
            results = [
                self._complete_result(self.single_page_claim, 'partial'),
                self._complete_result(second_single, 'true'),
                self._complete_result(manual_claim, 'false'),
            ]
            with patch.object(run_iteration3.worker, 'search_claim', side_effect=results):
                started, counts = run_iteration3.review_claims(
                    self.report, summary, root, state, reviews_path, set(), 10, auto_text_review=True,
                )
            self.assertEqual(started, 3)
            self.assertEqual(counts, {
                'source_review_pending': 0,
                'auto_text_reviewed': 2,
                'research_complete': 3,
                'research_open': 0,
                'pdf_raster_required': 1,
            })

    def test_cli_flag_defaults_false_and_forwards_true(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / 'ws'
            with patch.object(run_iteration3, 'select_reports', return_value=[self.report]), \
                    patch.object(run_iteration3, 'run', return_value={'reports': []}) as mocked_run:
                with patch.object(sys, 'argv', [
                    'run_iteration3.py', '--report-id', 'SHLZ-2024-ОУР', '--workspace', str(workspace),
                ]), redirect_stdout(io.StringIO()):
                    run_iteration3.main()
                self.assertFalse(mocked_run.call_args.kwargs['auto_text_review'])

                with patch.object(sys, 'argv', [
                    'run_iteration3.py', '--report-id', 'SHLZ-2024-ОУР',
                    '--workspace', str(workspace), '--auto-text-review',
                ]), redirect_stdout(io.StringIO()):
                    run_iteration3.main()
                self.assertTrue(mocked_run.call_args.kwargs['auto_text_review'])

    def test_real_shlz_claims_unlock_with_auto_text_review(self):
        shlz_claims = (
            run_corpus.PROJECT.parents[1]
            / 'outputs/iteration3-delivery/shlz-live/reports/SHLZ-2024-ОУР/claims.json'
        )
        if shlz_claims.is_file():
            data = json.loads(shlz_claims.read_text(encoding='utf-8'))
        else:
            fixture = HERE / 'Итерация_3/Проверки_агента/SHLZ-2024-ОУР_b0004.response.json'
            data, _ = run_corpus.canonical_batch(json.loads(fixture.read_text(encoding='utf-8')))
        report = next(r for r in run_corpus.registry() if r['report_id'] == 'SHLZ-2024-ОУР')
        claims = data['claims']
        self.assertEqual(len(claims), 14)
        self.assertEqual([c for c in claims if run_corpus.source_review_for(report, c) is not None], [])

        unlocked = [run_corpus.auto_text_source_review_for(report, c) for c in claims]
        self.assertEqual(sum(item is not None for item in unlocked), 14)
        for claim, handoff in zip(claims, unlocked):
            self.assertEqual(handoff['status'], 'verified')
            self.assertEqual(handoff['review_level'], 'text_layer')
            self.assertTrue(handoff['requires_pdf_raster_for_contradicted'])
            self.assertEqual(handoff['claim_id'], claim['id'])
            self.assertEqual(handoff['quote'], claim['statement'])
            self.assertEqual(
                handoff['review_sha256'],
                run_corpus.auto_text_source_review_for(report, claim)['review_sha256'],
            )


if __name__ == '__main__':
    unittest.main()
