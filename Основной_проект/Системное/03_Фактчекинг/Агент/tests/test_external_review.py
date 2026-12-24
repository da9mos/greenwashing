"""Synthetic search logs only. These records never enter the pilot."""
import copy
import csv
import tempfile
import unittest
from pathlib import Path

from test_factcheck import f, response


class ExternalReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        source = self.root / 'claims.json'
        source.write_bytes(f.encoded([{'id': 'sample', 'quote': 'Emissions 10 tonnes'}]))
        self.run = self.root / 'run'
        f.prepare(source, self.run)
        self.plan = f.load(self.run)
        self.p = response(self.plan)
        self.e = self.p['evidence'][0]
        self.q = self.p['searches']

    def ingest(self):
        path = self.root / 'answer.json'
        path.write_bytes(f.encoded(self.p))
        f.ingest(self.run, path)

    def test_order_and_categories(self):
        for field, value in [('stage', 'courts'), ('searched_at', '2024-01-01T00:00:00Z')]:
            with self.subTest(field=field):
                p = copy.deepcopy(self.p)
                p['searches'][1][field] = value
                with self.assertRaises(ValueError):
                    f.validate(p, self.plan)
        self.q[2]['stage'] = 'registry'
        with self.assertRaisesRegex(ValueError, 'wrong stage'):
            f.validate(self.p, self.plan)

    def test_legacy_plan_keeps_original_contract(self):
        self.plan.pop('required_search_stages')
        for query in self.q:
            query.pop('stage')
        self.e.pop('evidence_basis')
        f.validate(self.p, self.plan)

    def test_independent_reprint_is_not_a_primary_record(self):
        self.e.pop('evidence_basis')
        with self.assertRaisesRegex(ValueError, 'competent primary'):
            f.validate(self.p, self.plan)

    def test_media_follow_up_and_inaccessible_record(self):
        self.q[-1]['source_ids'] = ['s1']
        with self.assertRaisesRegex(ValueError, 'follow each'):
            f.validate(self.p, self.plan)
        self.q.append(dict(self.q[1], stage='primary', id='follow', media_id='s1',
                           status='blocked', outcome_note='fixture 403'))
        with self.assertRaisesRegex(ValueError, 'decisive aspect'):
            f.validate(self.p, self.plan)
        self.p['aspects'][0]['status'] = 'unresolved'
        self.p['verdict'] = 'insufficient_evidence'
        f.validate(self.p, self.plan)
        self.q[-1].update(status='completed', source_ids=['s1'])
        with self.assertRaisesRegex(ValueError, 'distinct opened record'):
            f.validate(self.p, self.plan)

    def test_news_to_court_and_wrong_period(self):
        media = dict(self.p['sources'][0], id='news', url='https://example.org/news')
        self.p['sources'].append(media)
        self.q[-1]['source_ids'] = ['news']
        self.q.append(dict(self.q[1], stage='primary', id='follow', media_id='news', source_ids=['s1']))
        self.e['evidence_basis'].update(claim_kind='legal_fact', record_type='court_decision')
        self.contradiction()
        f.validate(self.p, self.plan)
        self.e['alignment']['period']['status'] = 'mismatch'
        with self.assertRaisesRegex(ValueError, 'decisive aspect'):
            f.validate(self.p, self.plan)

    def add_assurance(self):
        report = dict(self.p['sources'][0], id='audit', url='https://example.org/assurance',
                      origin_group='auditor', content='Scope: 2023 emissions of plant A.')
        report['content_sha256'] = f.digest(report['content'].encode())
        self.p['sources'].append(report)
        self.q[0]['source_ids'].append('audit')
        self.e['assurance'] = dict(source_id='audit', locator='p.2', quote=report['content'],
                                   level='limited', scope_reason='test exact scope', entity='matched',
                                   period='matched', boundary='matched', metric='matched')

    def test_reliability_and_aggregation(self):
        self.assertEqual(f.evaluate(self.p, self.plan)['score'], 80)
        self.add_assurance()
        for level, expected in [('limited', 90), ('unspecified', 85), ('reasonable', 100)]:
            self.e['assurance']['level'] = level
            self.assertEqual(f.evaluate(self.p, self.plan)['score'], expected)
        other = dict(self.e, id='e2')
        other.pop('assurance')
        self.p['evidence'].append(other)
        aspect = self.p['aspects'][0]
        aspect['evidence_ids'].append('e2')
        self.assertEqual(f.evaluate(self.p, self.plan)['score'], 100)
        self.p['aspects'].append(dict(aspect, id='a2', evidence_ids=['e2']))
        self.assertEqual(f.evaluate(self.p, self.plan)['score'], 80)
        self.p.update(verdict='insufficient_evidence')
        aspect['status'] = 'unresolved'
        self.assertIsNone(f.evaluate(self.p, self.plan)['score'])

    def test_assurance_must_be_scoped_and_independent(self):
        self.add_assurance()
        for key, value in [('metric', 'unknown'), ('boundary', 'mismatch'), ('period', 'unknown'),
                           ('quote', 'invented quote'), ('source_id', 's1')]:
            with self.subTest(field=key), self.assertRaises(ValueError):
                p = copy.deepcopy(self.p)
                p['evidence'][0]['assurance'][key] = value
                f.evaluate(p, self.plan)
        self.p['sources'][1]['independence'] = 'issuer'
        with self.assertRaisesRegex(ValueError, 'independent report'):
            f.evaluate(self.p, self.plan)

    def contradiction(self):
        self.p['verdict'] = 'false'
        self.e['relation'] = 'contradicts'
        self.p['aspects'][0]['status'] = 'contradicted'

    def test_review_export_and_revisions(self):
        self.contradiction()
        self.ingest()
        self.assertFalse(f.queue(self.run))
        self.assertEqual(f.queue(self.run, True)[0]['candidate'], self.p)
        with self.assertRaises(ValueError):
            f.export(self.run, self.root / 'out')
        draft = f.export(self.run, self.root / 'out', True)
        self.assertEqual(draft['verdict_counts'], {'pending_review': 1})
        row = f.read(Path(draft['output']) / 'claims.json')['claims'][0]
        self.assertIsNone(row['assessment'])
        with (Path(draft['output']) / 'claims.csv').open(encoding='utf-8-sig') as src:
            self.assertEqual(next(csv.DictReader(src, delimiter=';'))['verdict'], 'pending_review')
        for revision, reviewer, checked in [(2, 'test', True), (1, 'test', False), (1, self.p['reviewer'], True)]:
            with self.assertRaises(ValueError):
                f.review(self.run, 'C000001', revision, reviewer, 'approve', 'fixture', checked)
        decision = f.review(self.run, 'C000001', 1, 'test', 'approve', 'synthetic comparison', True)
        out = f.export(self.run, self.root / 'out')
        self.assertEqual(out['verdict_counts'], {'false': 1})
        self.assertEqual(f.read(Path(out['output']) / 'claims.json')['claims'][0]['human_review'], decision)
        self.p['revision'] = 2
        self.ingest()
        self.assertEqual(len(f.queue(self.run, True)), 1)
        with self.assertRaises(ValueError):
            f.require_final(self.p, decision)
        f.review(self.run, 'C000001', 2, 'test', 'return', 'date mismatch')
        self.assertEqual(f.queue(self.run)[0]['return_reason'], 'date mismatch')
        self.assertEqual(f.queue(self.run)[0]['next_revision'], 3)
        with self.assertRaises(ValueError):
            f.export(self.run, self.root / 'new')
        f.review_path(self.run, self.p).write_text('{}')
        with self.assertRaisesRegex(ValueError, 'changed human review'):
            f.queue(self.run)

    def test_model_cannot_supply_review(self):
        self.p['human_review'] = {'decision': 'approve'}
        with self.assertRaises(ValueError):
            self.ingest()
