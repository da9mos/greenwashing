import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str((Path(__file__).resolve().parents[4] / '02_Аналитика_заявлений/Агент/scripts')))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

import review_gold_alignment as review


class GoldAlignmentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'report.md'
        self.first = 'За год обучение прошли 50 сотрудников'
        self.second = 'из двух производственных подразделений компании.'
        self.repeated = 'Организация поддерживает интерес к корпоративному спорту.'
        self.source.write_text(f'<!-- pdf_page: 1 -->\n<p>{self.first}</p>\n\n<p>{self.second}</p>\n\n'
                               f'{self.repeated}\n\n{self.repeated}\n<!-- pdf_page: 2 -->\n{self.first}',
                               encoding='utf-8')
        self.digest = review.base.sha(self.source)
        self.report = {'report_id': 'R', 'repository_path': self.source.name,
                       'packaged_md_sha256': self.digest}
        self.results = {
            'report_id': 'R', 'source_sha256': self.digest,
            'coverage': [{'block_id': 'R:p1:b1', 'status': 'extracted'},
                         {'block_id': 'R:p1:b2', 'status': 'pending'}],
            'claims': [{'id': 'r1', 'type': 'result', 'block': 'S',
                        'evidence': [{'block_id': 'R:p1:b1', 'role': 'statement', 'quote': self.first}]}],
        }

    def gold(self, sid, page, text):
        return {'sentence_id': sid, 'report_id': 'R', 'page': page, 'sentence': text,
                'final_is_claim': 'да', 'final_type': 'result', 'final_esg_block': 'S'}

    def test_links_spanning_blocks_keep_distinct_coverage(self):
        rows = [self.gold('multi', 1, f'{self.first} {self.second}'),
                self.gold('same', 1, self.first), self.gold('unprocessed', 2, self.first),
                self.gold('wrong', 2, self.second), self.gold('repeated', 1, self.repeated)]
        result = review.make_review(rows, [self.report], [self.results], self.root)
        linked, same, unprocessed, wrong, repeated = result['rows']
        self.assertEqual(linked['coverage'], 'mixed_coverage')
        self.assertEqual(linked['source_blocks'], {'R:p1:b1': 'extracted', 'R:p1:b2': 'pending'})
        self.assertEqual(linked['candidate_links'][0]['link'], 'source_overlap')
        self.assertEqual(same['candidate_links'][0]['link'], 'same_text')
        self.assertEqual(unprocessed['coverage'], 'not_processed')
        self.assertEqual(wrong['coverage'], 'source_unmatched')
        self.assertEqual(repeated['coverage'], 'source_ambiguous')

    def test_does_not_link_context_or_a_quote_outside_its_block(self):
        evidence = self.results['claims'][0]['evidence']
        evidence[0]['role'] = 'context'
        evidence.append({'block_id': 'R:p1:b2', 'role': 'statement', 'quote': self.first})
        evidence.append({'block_id': 'R:p1:b1', 'role': 'metric', 'quote': '50'})
        rows = [self.gold('multi', 1, f'{self.first} {self.second}')]
        result = review.make_review(rows, [self.report], [self.results], self.root)
        self.assertEqual(result['rows'][0]['candidate_links'], [])

    def test_regular_export_and_runner_hashes_are_checked(self):
        path = self.root / 'claims.json'
        manifest = {'report_id': 'R', 'source_sha256': self.digest, 'selection_profile': 'iteration3-v3'}
        review.base.write(path, {'manifest': manifest, 'coverage': self.results['coverage'], 'claims': []})
        snapshot = review.load_snapshot(path)
        rows = [self.gold('same', 1, self.first)]
        result = review.make_review(rows, [self.report], [snapshot], self.root)
        self.assertEqual(result['coverage'], {'extracted': 1})
        snapshot['source_sha256'] = 'different'
        with self.assertRaisesRegex(ValueError, 'Противоречивые сведения'):
            review.make_review(rows, [self.report], [snapshot], self.root)
        del snapshot['source_sha256']
        snapshot['manifest']['source_sha256'] = 'different'
        with self.assertRaisesRegex(ValueError, 'Версии результата'):
            review.make_review(rows, [self.report], [snapshot], self.root)


if __name__ == '__main__':
    unittest.main()
