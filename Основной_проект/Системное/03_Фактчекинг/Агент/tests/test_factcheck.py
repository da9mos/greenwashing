import copy
import csv
import json
from pathlib import Path
import tempfile
import unittest
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / '03_Фактчекинг/Агент'))
import factcheck as f


def response(plan):
    content = 'Synthetic independent measurement: emissions were 10 tonnes in 2023.'
    packet = {'schema_version': f.SCHEMA, 'source_sha256': plan['source_sha256'],
            'claim_id':'C000001', 'quote':plan['claims'][0]['quote'], 'revision':1,
            'reviewer':'synthetic-test-reviewer','checked_at':'2026-11-19T09:00:00+05:00',
            'research_status':'complete','verdict':'true','reason':'Synthetic fixture only',
            'target':{'proposition':'Emissions 10 tonnes','entity':'Test Co','period':'2023',
                      'boundary':'one plant','assessment_object':'reported_fact'},
            'source_review':{'status':'verified','method':'synthetic fixture','locator':'fixture:1'},
            'aspect_coverage_confirmed':True,'aspect_coverage_reason':'One numerical claim in fixture',
            'searches':[{'id':'q1','query':'synthetic supporting query','direction':'support','tool':'fixture',
                         'tool_ref':'fixture:q1','searched_at':'2026-11-19T08:00:00+05:00','status':'completed','source_ids':['s1'],'outcome_note':'synthetic hit'},
                        {'id':'q2','query':'synthetic opposing query','direction':'contradiction','tool':'fixture',
                         'tool_ref':'fixture:q2','searched_at':'2026-11-19T08:01:00+05:00','status':'completed','source_ids':[],'outcome_note':'synthetic zero hits'}],
            'sources':[{'id':'s1','url':'https://example.org/synthetic','publisher':'synthetic','origin_group':'independent lab',
                        'origin_basis':'synthetic independent measurement fixture','publication_date':'2024-01-01',
                        'event_period':'2023','locator':'fixture paragraph1','content':content,
                        'content_sha256':f.digest(content.encode()),'tool_ref':'fixture:open1',
                        'retrieved_at':'2026-11-19T08:02:00+05:00','access':'excerpt','independence':'independent'}],
            'evidence':[{'id':'e1','source_id':'s1','quote':'emissions were 10 tonnes in 2023.',
                         'relation':'supports','reason':'fixture measurement',
                         'alignment':{k:{'status':'matched','reason':'synthetic exact match'} for k in f.AXES}}],
            'aspects':[{'id':'a1','proposition':'10 tonnes','status':'supported','evidence_ids':['e1'],'reason':'fixture'}]}

    packet['searches'][0]['stage'] = 'disclosures'
    packet['searches'][1]['stage'] = 'registry'
    packet['evidence'][0]['evidence_basis'] = {
        'kind': 'authoritative_primary', 'claim_kind': 'disclosed_quantity',
        'record_type': 'statistical_record', 'competence': 'Synthetic lab measurement',
        'why_sufficient': 'Synthetic protocol records the metric directly',
        'source_locator': 'fixture paragraph1', 'statement_scope': 'one plant in 2023',
        'record_id': 'synthetic lab protocol 1', 'source_url': packet['sources'][0]['url'],
        'reviewed_record': True, 'not_circular': True}
    packet['risk_checks'] = []
    for category in f.CATEGORY_STAGE:
        i = len(packet['searches'])
        q = copy.deepcopy(packet['searches'][0])
        q.update(id='fixture-' + category, query='synthetic category query ' + category,
                 category=category, stage=f.CATEGORY_STAGE[category], source_ids=[], direction='support',
                 searched_at=packet['searches'][1]['searched_at'])
        packet['searches'].append(q)
        packet['risk_checks'].append({'category': category, 'search_indexes': [i],
                                     'finding': 'synthetic fixture only', 'entity_scope': 'Test Co', 'period_scope': '2023'})
    return packet



class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.run=self.root/'run'
        src=self.root/'input.json';src.write_text(json.dumps({'claims':[{'id':'original','page':1,'quote':'Emissions 10 tonnes','block':'E'}, {'quote':'Pending second claim','block':''}]}))
        f.prepare(src,self.run);self.plan=f.load(self.run);self.p=response(self.plan)
    def tearDown(self): self.tmp.cleanup()
    def ingest(self,p=None):
        path=self.root/'response.json';path.write_text(json.dumps(p or self.p));return f.ingest(self.run,path)
    def bad(self,mutator):
        mutator(self.p)
        with self.assertRaises((ValueError,TypeError)): f.validate(self.p,self.plan)
    def test_resume_and_csv_readback(self):
        self.ingest();self.assertEqual(len(f.queue(self.run)),1)
        with self.assertRaises(ValueError):f.export(self.run,self.root/'out')
        r=f.export(self.run,self.root/'out',True);self.assertEqual(r['unfinished'],1)
        with (Path(r['output'])/'claims.csv').open(encoding='utf-8-sig') as file:
            rows=list(csv.DictReader(file,delimiter=';'))
        self.assertEqual(rows[1]['verdict'],'not_researched');self.assertEqual(rows[0]['quote'],'Emissions 10 tonnes')
    def test_revisions(self):
        self.ingest()
        with self.assertRaises(ValueError):self.ingest()
        self.p['revision']=2;self.ingest();self.assertEqual(len(list((self.run/'results').glob('*.json'))),2)

    def test_report_cannot_be_its_own_independent_confirmation(self):
        source = self.p['sources'][0]
        self.plan['claims'][0]['original']['source_url'] = source['url'] + '#page=1'
        source['url'] += '#page=2'
        self.p['evidence'][0]['evidence_basis']['source_url'] = source['url']
        with self.assertRaisesRegex(ValueError, 'distinct underlying|decisive aspect'):
            f.validate(self.p, self.plan)

    def test_partial_extraction_manifest_cannot_certify_complete_coverage(self):
        source = self.root / 'partially-extracted.json'
        source.write_bytes(f.encoded({
            'manifest': {'batches': [{'id': 'b1'}, {'id': 'b2'}]},
            'accepted_batch_ids': ['b1'],
            'coverage': [{'status': 'extracted'}],
            'claims': [{'id': 'c1', 'statement': 'Saved claim'}],
        }))
        run = self.root / 'partial-input-run'
        f.prepare(source, run)
        self.assertFalse(f.load(run)['extraction_coverage_complete'])

    def test_mixed_aspects_partial_and_complete_export(self):
        e=copy.deepcopy(self.p['evidence'][0]);e.update(id='e2',relation='contradicts')
        self.p['evidence'].append(e)
        self.p['aspects'].append({'id':'a2','proposition':'Second aspect','status':'contradicted','evidence_ids':['e2'],'reason':'fixture'})
        self.p['verdict']='partial';self.ingest()
        p2=copy.deepcopy(self.p);p2.update(claim_id='C000002',quote='Pending second claim',verdict='not_verifiable')
        p2['target']['assessment_object']='principle'
        p2['aspects']=[{'id':'a1','proposition':'not operationalized','status':'unresolved','evidence_ids':['e1','e2'],'reason':'fixture'}]
        for e in p2['evidence']:
            e.pop('evidence_basis')
            e['relation'] = 'context'
        self.ingest(p2)
        with self.assertRaises(ValueError):
            f.export(self.run, self.root/'complete')
        f.review(self.run, 'C000001', 1, 'fixture reviewer', 'approve', 'synthetic comparison', True)
        result=f.export(self.run,self.root/'complete')
        self.assertEqual(result['status'],'research_complete')
        self.assertEqual(result['verdict_counts']['partial'],1)
    def test_false_with_contradicting_evidence(self):
        self.p['evidence'][0]['relation']='contradicts'
        self.p['aspects'][0]['status']='contradicted';self.p['verdict']='false'
        f.validate(self.p,self.plan)
    def test_blocked_opposing_query_is_not_completed(self):
        self.bad(lambda p:p['searches'][1].update(status='blocked'))
    def test_forged_quote(self):self.bad(lambda p:p['evidence'][0].update(quote='9 tonnes'))
    def test_wrong_entity(self):self.bad(lambda p:p['evidence'][0]['alignment']['entity'].update(status='mismatch'))
    def test_issuer_republication(self):self.bad(lambda p:p['sources'][0].update(independence='issuer_republication'))
    def test_snippet(self):self.bad(lambda p:p['sources'][0].update(access='snippet'))
    def test_missing_search_direction(self):self.bad(lambda p:p['searches'].pop())
    def test_unknown_evidence(self):self.bad(lambda p:p['aspects'][0]['evidence_ids'].append('missing'))
    def test_unresolved_cannot_partial(self):
        self.p['aspects'].append({'id':'a2','proposition':'Other part','status':'unresolved','evidence_ids':[],'reason':'not found'})
        self.bad(lambda p:p.update(verdict='partial'))
    def test_insufficient_requires_search(self):
        self.p['aspects'][0]['status']='unresolved';self.p['verdict']='insufficient_evidence'
        f.validate(self.p,self.plan)
        self.bad(lambda p:p.update(research_status='blocked'))
    def test_blocked_not_insufficient(self):
        self.p.update(sources=[],evidence=[],searches=[],research_status='blocked',verdict='not_verifiable')
        for check in self.p['risk_checks']: check['search_indexes']=[]
        self.p['aspects'][0].update(status='unresolved',evidence_ids=[])
        self.ingest();self.assertEqual(len(f.queue(self.run)),2)
    def test_legacy_and_current_uncertainty_share_verdict_but_keep_reasons(self):
        reasons = ['Нет сопоставимого документа за 2023 год.', 'Не указана база сравнения.']
        for claim, verdict, reason in zip(self.plan['claims'], ['insufficient_evidence', 'not_verifiable'], reasons):
            packet = copy.deepcopy(self.p)
            packet.update(claim_id=claim['id'], quote=claim['quote'], verdict=verdict, reason=reason)
            packet['aspects'][0]['status'] = 'unresolved'
            self.ingest(packet)
        out = f.export(self.run, self.root/'out')
        self.assertEqual(out['verdict_counts'], {'insufficient_evidence': 2})
        rows = f.read(Path(out['output'])/'claims.json')['claims']
        for row in rows:
            self.assertEqual(row['verdict'], 'insufficient_evidence')
            self.assertEqual(row['assessment']['verdict'], row['verdict'])
            self.assertIsNone(row['reliability']['score'])
        with (Path(out['output'])/'claims.csv').open(encoding='utf-8-sig') as file:
            items = list(csv.DictReader(file, delimiter=';'))
        self.assertEqual([x['reason'] for x in items], reasons)
        self.assertEqual([x['verdict'] for x in items], ['insufficient_evidence'] * 2)
        self.assertTrue(all(x['reliability'] == '' for x in items))

    def test_no_final_verdict_for_unfinished_or_unstarted_search(self):
        self.p['aspects'][0]['status'] = 'unresolved'
        self.p.update(research_status='partial', verdict=None)
        self.ingest()
        self.assertEqual(len(f.queue(self.run)), 2)
        with self.assertRaises(ValueError):
            f.export(self.run, self.root/'out')
        out = f.export(self.run, self.root/'out', True)
        self.assertEqual(out['verdict_counts'], {'unfinished': 1, 'not_researched': 1})
        rows = f.read(Path(out['output'])/'claims.json')['claims']
        self.assertTrue(all(x['verdict'] is None and 'reliability' not in x for x in rows))

    def test_uncertainty_needs_reason_unresolved_aspect_and_completed_search(self):
        for change in ({'reason': ' '}, {'research_status': 'blocked'}, {'verdict': None}):
            packet = copy.deepcopy(self.p)
            packet['verdict'] = 'insufficient_evidence'
            packet['aspects'][0]['status'] = 'unresolved'
            packet.update(change)
            with self.assertRaises(ValueError):
                f.validate(packet, self.plan)
        self.bad(lambda p: p.update(verdict='insufficient_evidence'))

    def test_future_promise(self):
        self.p['target'].update(assessment_object='promise_fulfillment',due_date='2030-01-01',deadline_basis='fixture')
        self.bad(lambda p:None)
        self.p['verdict']='not_due';f.validate(self.p,self.plan)
    def test_source_review(self):self.bad(lambda p:p.pop('source_review'))
    def test_changed_input(self):
        (self.run/'input.json').write_text('{}')
        with self.assertRaises(ValueError):f.load(self.run)
    def test_changed_prompt(self):
        (self.run/'prompt.md').write_text('changed')
        with self.assertRaises(ValueError):f.load(self.run)
    def test_checkpoint_tampering(self):
        self.ingest();path=next((self.run/'results').glob('*.json'));path.write_text('{}')
        with self.assertRaises(ValueError):f.queue(self.run)
    def test_conflict_requires_resolution(self):
        e=copy.deepcopy(self.p['evidence'][0]);e.update(id='e2',relation='contradicts');self.p['evidence'].append(e)
        self.p['aspects'][0]['evidence_ids'].append('e2');self.bad(lambda p:None)
    def test_missing_publication_metadata(self):self.bad(lambda p:p['sources'][0].pop('publication_date'))
    def test_unknown_claim(self):self.bad(lambda p:p.update(claim_id='C999999'))
    def test_false_must_have_contradiction(self):self.bad(lambda p:p.update(verdict='false'))

if __name__=='__main__':unittest.main()
