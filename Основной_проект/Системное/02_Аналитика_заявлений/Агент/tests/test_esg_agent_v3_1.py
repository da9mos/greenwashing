import copy
import csv
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS = (Path(__file__).resolve().parents[4] / '02_Аналитика_заявлений/Агент/scripts')/''
sys.path.insert(0, str(SCRIPTS))
import esg_agent_v3_1 as agent
from test_annual_table import ACCIDENTS, SHLZ_TABLE


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.src = self.root/'source.md'; self.src.write_text('<!-- pdf_page: 1 -->Мы снизили выбросы.\n\nОглавление')
        self.prompt = self.root/'prompt.md'; self.prompt.write_text('Read all')
        self.taxonomy = self.root/'taxonomy.csv'; self.taxonomy.write_text('block;topic\nE;климат\nS;персонал\n')
        self.rules = self.root/'rules.json'
        agent.base.write(self.rules, {'version':'3.1', 'sources':{'ESRS':{'url':'https://example.test/esrs'}, 'GRI':{'url':'https://example.test/gri'}}, 'inclusion_rules':{'I1':{'description':'Assertion'}}, 'classification_rules':{'E1':{'block':'E','description':'Climate','source_refs':['ESRS']}, 'S1':{'block':'S','description':'People','source_refs':['GRI']}}, 'exclusion_rules':{'X1':{'description':'Navigation'}}})
        self.work = self.root/'work'
        self.manifest = agent.prepare(self.src,self.work,'TEST-2024',self.prompt,self.taxonomy,self.rules)
        batch = agent.base.read(self.work/self.manifest['batches'][0]['file'])
        blocks = batch['blocks']
        self.data = {'schema_version':agent.base.VERSION,'source_sha256':self.manifest['source_sha256'],'batch_id':batch['batch_id'],'reviewer':'Test model', 'claims':[{'id':'c1','type':'результат','block':'E','topic':'климат','block2':'','statement':'Мы снизили выбросы.','source_kind':'text','source_status':'md_only','reason':'Action','quantitative':False,'evidence':[{'block_id':blocks[0]['id'],'quote':'Мы снизили выбросы.','role':'statement'}], 'decision':{'inclusion_rule':'I1','classification_rule':'E1','subject':'Мы','proposition':'Снизили выбросы','esg_object':'Выбросы','source_refs':['ESRS'],'classification_status':'resolved','secondary_blocks':[],'ambiguity_note':''}}], 'coverage':[{'block_id':blocks[0]['id'],'status':'extracted','reason':'Claim','claim_ids':['c1']},{'block_id':blocks[1]['id'],'status':'excluded','reason':'Navigation','claim_ids':[],'exclusion_rule':'X1'}]}
    def response(self):
        path=self.root/'response.json';agent.base.write(path,self.data);return path
    def decision(self):return self.data['claims'][0]['decision']
    def prepare_selection(self, work, source=None):
        manifest = agent.prepare(source or self.src, work, 'TEST-2024', self.prompt,
                                 self.taxonomy, self.rules, for_iteration3=True)
        self.data.update(source_sha256=manifest['source_sha256'], prompt_sha256=manifest['prompt_sha256'],
                         selection_profile=manifest['selection_profile'])
        return manifest

    def test_valid_trace(self):
        _,stats=agent.check(self.work,self.data);self.assertEqual(stats['pending_classifications'],0)

    def test_workspace_with_old_taxonomy_bytes_can_resume_after_csv_reformat(self):
        archived = agent.base.ARCHIVED_INPUTS / 'taxonomy_v3_1.csv'
        work = self.root / 'legacy'
        manifest = agent.prepare(self.src, work, 'TEST-2024', taxonomy=archived)
        manifest['taxonomy_path'] = str(agent.ROOT / 'agent/taxonomy_v3_1.csv')
        path = work / 'manifest.json'
        agent.base.write(path, manifest)
        (work / 'manifest.sha256').write_text(agent.base.sha(path), encoding='ascii')

        reopened, topics = agent.base.workspace(work)
        self.assertEqual(Path(reopened['taxonomy_path']), archived)
        self.assertEqual(len(topics), 21)
        self.assertIn(('E', 'климат'), topics)
    def test_missing_decision(self):
        del self.data['claims'][0]['decision']
        with self.assertRaises(ValueError):agent.check(self.work,self.data)
    def test_invalid_inclusion(self):
        self.decision()['inclusion_rule']='NO'
        with self.assertRaises(ValueError):agent.check(self.work,self.data)
    def test_wrong_block_rule(self):
        self.decision().update(classification_rule='S1',source_refs=['GRI'])
        with self.assertRaises(ValueError):agent.check(self.work,self.data)
    def test_unknown_source(self):
        self.decision()['source_refs']=['ESRS','FAKE']
        with self.assertRaises(ValueError):agent.check(self.work,self.data)
    def test_rule_source_required(self):
        self.decision()['source_refs']=['GRI']
        with self.assertRaises(ValueError):agent.check(self.work,self.data)
    def test_empty_subject(self):
        self.decision()['subject']=' '
        with self.assertRaises(ValueError):agent.check(self.work,self.data)
    def test_policy_change(self):
        policy=agent.base.read(self.rules);policy['sources']['ESRS']['url']='changed';agent.base.write(self.rules,policy)
        with self.assertRaises(ValueError):agent.check(self.work,self.data)
    def test_exclusion_rule_required(self):
        del self.data['coverage'][1]['exclusion_rule']
        with self.assertRaises(ValueError):agent.check(self.work,self.data)
    def test_pending_needs_ambiguity_note(self):
        self.decision()['classification_status']='pending'
        with self.assertRaises(ValueError):agent.check(self.work,self.data)
    def test_pending_export_blocked_without_flag(self):
        self.decision().update(classification_status='pending',ambiguity_note='Two plausible topics')
        with self.assertRaises(ValueError):agent.export(self.work,[self.response()],self.root/'out')
        self.assertFalse((self.root/'out').exists())
    def test_model_inputs_omit_bibliography_and_export_restores_rule_refs(self):
        policy = agent.load_policy(self.rules)
        model_files = agent.write_model_inputs(self.root / 'model', self.manifest, policy)
        rules = agent.base.read(model_files['decision_rules'])
        self.assertNotIn('sources', rules)
        self.assertEqual(rules['classification_rules']['E1'], {'block': 'E', 'description': 'Climate'})
        self.assertNotIn('https://', Path(model_files['decision_rules']).read_text(encoding='utf-8'))
        self.decision().pop('source_refs')
        response = self.response()
        data, _ = agent.check(self.work, response)
        self.assertNotIn('source_refs', data['claims'][0]['decision'])
        out, _ = agent.export(self.work, [response], self.root / 'out')
        self.assertEqual(agent.base.read(out / 'claims.json')['claims'][0]['decision']['source_refs'], ['ESRS'])
        self.assertNotIn('source_refs', agent.base.read(response)['claims'][0]['decision'])
    def test_pending_preserved_in_draft_and_csv(self):
        self.decision().update(classification_status='pending',ambiguity_note='Two plausible topics')
        out,summary=agent.export(self.work,[self.response()],self.root/'out',True)
        self.assertEqual(out.name,'out_draft');self.assertEqual(summary['status'],'partial');self.assertEqual(summary['pending_classifications'],1)
        for filename in ('claims.csv','E.csv'):
            with (out/filename).open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f,delimiter=';'))
            self.assertEqual(rows[0]['classification_status'],'pending');self.assertEqual(rows[0]['source_refs'],'ESRS');self.assertEqual(rows[0]['statement'],'Мы снизили выбросы.')
            self.assertEqual(rows[0]['report_id'], self.manifest['report_id'])
            self.assertEqual(agent.base.json.loads(rows[0]['evidence_json']), self.data['claims'][0]['evidence'])
        self.assertEqual(agent.base.read(out/'claims.json')['claims'][0]['decision'],self.decision())
    def test_all_three_topics_preserved(self):
        self.data['claims'][0]['block2']='S';self.decision()['secondary_blocks']=['S','G']
        out,summary=agent.export(self.work,[self.response()],self.root/'out')
        self.assertEqual(summary['secondary_counts'],{'E':0,'S':1,'G':1})
        self.assertEqual(summary['legacy_block2_counts'],{'E':0,'S':1,'G':0})
        with (out/'claims.csv').open(encoding='utf-8-sig',newline='') as f:row=next(csv.DictReader(f,delimiter=';'))
        self.assertEqual(row['secondary_blocks'],'S,G')
    def test_repeated_or_primary_secondary_rejected(self):
        for secondary in (['E'], ['S','S']):
            self.decision()['secondary_blocks']=secondary
            with self.assertRaises(ValueError):agent.check(self.work,self.data)
    def test_block2_must_match_first_secondary(self):
        self.decision()['secondary_blocks']=['G','S'];self.data['claims'][0]['block2']='S'
        with self.assertRaises(ValueError):agent.check(self.work,self.data)
    def test_no_mutation_of_responses(self):
        path=self.response();before=path.read_bytes();agent.export(self.work,[path],self.root/'out');self.assertEqual(path.read_bytes(),before)
    def test_old_workspace_not_accepted(self):
        work=self.root/'old';agent.base.prepare(self.src,work,'TEST-2024',self.prompt,self.taxonomy)
        with self.assertRaises(ValueError):agent.check(work,self.data)
    def test_unknown_policy_reference_before_prepare(self):
        policy=agent.base.read(self.rules);policy['classification_rules']['E1']['source_refs']=['BAD'];agent.base.write(self.rules,policy)
        out=self.root/'bad'
        with self.assertRaises(ValueError):agent.prepare(self.src,out,'TEST',self.prompt,self.taxonomy,self.rules)
        self.assertFalse(out.exists())

    def test_iteration3_profile_checks_and_exports_selection(self):
        work = self.root/'iteration3'
        manifest = self.prepare_selection(work)
        self.assertIn('Отбор для третьей итерации', Path(manifest['prompt_path']).read_text(encoding='utf-8'))
        policy = agent.policy_for(work)
        self.assertIn('X7', policy['exclusion_rules'])
        self.assertNotIn('X7', agent.policy_for(self.work)['exclusion_rules'])
        paths = agent.write_model_inputs(self.root/'model', manifest, policy)
        self.assertEqual(agent.base.read(paths['decision_rules'])['selection_profile'], agent.iteration3.PROFILE)
        with self.assertRaisesRegex(ValueError, 'нет обоснования отбора'):
            agent.check(work, self.data)
        self.decision()['iteration3'] = {'basis': 'practice', 'reason': 'Снижение выбросов от конкретной меры'}
        self.data['coverage'][1]['exclusion_rule'] = 'X7'
        out, summary = agent.export(work, [self.response()], self.root/'out')
        self.assertEqual(summary['selection_profile'], agent.iteration3.PROFILE)
        with (out/'claims.csv').open(encoding='utf-8-sig', newline='') as stream:
            self.assertEqual(next(csv.DictReader(stream, delimiter=';'))['iteration3_basis'], 'practice')

    def test_iteration3_checkable_declaration_and_absolute_compliance(self):
        work = self.root/'iteration3'
        for statement, basis in (
            ('Экологическая политика действует для всех подрядчиков группы.', 'practice'),
            ('В 2024 году экологическое законодательство соблюдалось без исключений.', 'incident'),
        ):
            with self.subTest(basis=basis):
                source = self.root/f'{basis}.md'
                source.write_text(f'<!-- pdf_page: 1 -->{statement}\n\nОглавление', encoding='utf-8')
                directory = work/basis
                self.prepare_selection(directory, source)
                claim = self.data['claims'][0]
                claim.update(type='декларация', statement=statement)
                claim['evidence'][0]['quote'] = statement
                self.decision()['iteration3'] = {'basis': basis, 'reason': statement}
                agent.check(directory, self.data)
        self.decision()['iteration3']['basis'] = 'indicator'
        with self.assertRaisesRegex(ValueError, 'у декларации нет проверяемого основания'):
            agent.check(directory, self.data)

    def test_iteration3_rejects_repeated_claim_with_new_id(self):
        work = self.root/'iteration3'
        self.prepare_selection(work)
        self.decision()['iteration3'] = {'basis': 'practice', 'reason': 'Снижение выбросов'}
        duplicate = copy.deepcopy(self.data['claims'][0])
        duplicate.update(id='c2', reason='Похожее объяснение')
        self.data['claims'].append(duplicate)
        self.data['coverage'][0]['claim_ids'].append('c2')
        with self.assertRaisesRegex(ValueError, 'c2: повтор заявления c1'):
            agent.check(work, self.data)

    def test_iteration3_checks_annual_table_in_normal_batch_validation(self):
        source = self.root/'table.md'
        source.write_text(f'<!-- pdf_page: 1 -->Группа\n\n{SHLZ_TABLE}', encoding='utf-8')
        work = self.root/'table'
        manifest = self.prepare_selection(work, source)
        batch = agent.base.read(work / manifest['batches'][0]['file'])
        subject_id, table_id = batch['target_block_ids']
        claim = self.data['claims'][0]
        claim.update(type='результат', block='S', topic='персонал', source_kind='table',
                     statement=f'{ACCIDENTS}, 2024: 5 шт.', quantitative=True,
                     metric=ACCIDENTS, value='5', unit='шт.', period='2024', entity_scope='Группа')
        claim['evidence'] = [
            {'block_id': table_id, 'role': role, 'quote': quote}
            for role, quote in [('metric', ACCIDENTS), ('value', '5'), ('unit', 'шт.'), ('period', '2024')]
        ] + [{'block_id': subject_id, 'role': 'subject', 'quote': 'Группа'}]
        claim['decision'].update(classification_rule='S1', source_refs=['GRI'], subject='Группа',
                                 proposition='Количество несчастных случаев в 2024', esg_object=ACCIDENTS,
                                 iteration3={'basis': 'indicator', 'reason': 'Производственная безопасность'})
        self.data['coverage'] = [{'block_id': bid, 'status': 'extracted', 'reason': 'Опора', 'claim_ids': ['c1']}
                                 for bid in batch['target_block_ids']]
        agent.check(work, self.data)
        claim.update(value='7', statement=f'{ACCIDENTS}, 2024: 7 шт.')
        claim['evidence'][1]['quote'] = '7'
        with self.assertRaisesRegex(ValueError, 'ячейке'):
            agent.check(work, self.data)
        self.data['prompt_sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'SHA промпта'):
            agent.check(work, self.data)

    def test_iteration3_target_exports_zero_threshold_and_checks_deadline(self):
        statement = 'Группа обязуется снизить выбросы до 0 тонн к концу 2028 года.'
        self.src.write_text(f'<!-- pdf_page: 1 -->{statement}\n\nОглавление', encoding='utf-8')
        work = self.root/'target'
        self.prepare_selection(work)
        claim = self.data['claims'][0]
        block_id = claim['evidence'][0]['block_id']
        claim.update(type='обязательство', statement=statement, quantitative=True, metric='выбросы',
                     value='0', unit='тонн', period='к концу 2028 года', entity_scope='Группа')
        claim['evidence'] = [
            {'block_id': block_id, 'role': role, 'quote': quote}
            for role, quote in (('statement', statement), ('metric', 'выбросы'), ('value', '0'),
                                ('unit', 'тонн'), ('period', 'к концу 2028 года'), ('subject', 'Группа'))
        ]
        target = {'operator': '<=', 'deadline': claim['period'], 'baseline_year': None, 'reference': 'absolute'}
        self.decision()['iteration3'] = {'basis': 'target', 'reason': 'Цель по выбросам', 'target': target}
        out, _ = agent.export(work, [self.response()], self.root/'out')
        saved = agent.base.read(out/'claims.json')['claims'][0]
        self.assertEqual(saved['decision']['iteration3']['target'], target)
        with (out/'claims.csv').open(encoding='utf-8-sig', newline='') as stream:
            row = next(csv.DictReader(stream, delimiter=';'))
        self.assertEqual(row['value'], '0')
        self.assertEqual(agent.base.json.loads(row['iteration3_target_json']), target)
        target['deadline'] = '2029'
        with self.assertRaisesRegex(ValueError, 'срок цели'):
            agent.check(work, self.data)
        target.update(deadline=claim['period'], baseline_year=2020, reference='relative')
        with self.assertRaisesRegex(ValueError, 'базовый год'):
            agent.check(work, self.data)

    def test_iteration3_assurance_requires_explicit_status(self):
        claim = {'id': 'c1', 'type': 'результат', 'block': 'G', 'quantitative': False,
                 'evidence': [{'role': 'statement', 'quote': 'Общественное заверение за 2024 год не проводилось.'}],
                 'decision': {'iteration3': {'basis': 'assurance', 'reason': 'Явное отсутствие заверения',
                                             'assurance': {'kind': 'public', 'status': 'no', 'period': '2024'}}}}
        agent.iteration3.check_claim(claim, agent.base.require)
        claim['decision']['iteration3']['assurance']['status'] = 'unknown'
        with self.assertRaisesRegex(ValueError, 'явное сообщение'):
            agent.iteration3.check_claim(claim, agent.base.require)

    def test_iteration3_comparison_preserves_zero_gaps_and_assurance_loss(self):
        compare = agent.iteration3.compare
        series = {'id': 'injuries', 'better': 'lower', 'values': {
            '2023': {'value': 0, 'basis': 'workers', 'source': 'report 23'},
            '2024': {'value': 2, 'basis': 'workers', 'source': 'report 24'},
            '2025': {'value': 5, 'basis': 'workers and contractors', 'source': 'report 25'},
        }}
        payload = {'metrics': [series], 'as_of_year': 2025, 'goals': [
            {'id': 'zero', 'metric': 'injuries', 'basis': 'workers', 'deadline': 2024, 'operator': '<=', 'threshold': 0},
        ], 'assurance': {'public': {
            '2024': {'status': 'yes', 'source': 'statement 24'},
            '2025': {'status': 'no', 'source': 'report explicitly says no'},
        }}}
        result = compare(payload)
        self.assertEqual(result['metrics']['injuries']['changes'], [
            {'delta': 2, 'signal': '-'}, {'delta': None, 'signal': 'Несопоставимо'},
        ])
        self.assertEqual(result['goals']['zero'], 'Не достигнута')
        self.assertEqual(result['assurance']['public']['changes'], ['Не установлено', 'Прекратилось'])
        del series['values']['2024']
        self.assertEqual(compare(payload)['goals']['zero'], 'Исполнение не установлено')

    def test_iteration3_compares_relative_goals_to_percent_change(self):
        series = {'id': 'energy', 'better': 'higher', 'values': {}}
        goal = {'id': 'energy_growth', 'metric': 'energy', 'basis': 'production',
                'deadline': 2025, 'operator': '>=', 'threshold': 15, 'unit': '%',
                'reference': 'relative', 'baseline_year': 2024}
        payload = {'metrics': [series], 'as_of_year': 2025, 'goals': [goal], 'assurance': {}}

        for before, after, threshold, operator, expected in (
            (100, 110, 15, '>=', 'Не достигнута'),
            (5, 6, 15, '>=', 'Достигнута'),
            (1, 1.15, 15, '>=', 'Достигнута'),
            (100, 80, -15, '<=', 'Достигнута'),
        ):
            with self.subTest(before=before, after=after):
                series['values'] = {
                    '2024': {'value': before, 'basis': 'production', 'source': 'report 24'},
                    '2025': {'value': after, 'basis': 'production', 'source': 'report 25'},
                }
                goal.update(threshold=threshold, operator=operator)
                self.assertEqual(agent.iteration3.compare(payload)['goals']['energy_growth'], expected)

    def test_iteration3_leaves_relative_goals_open_without_a_comparable_positive_baseline(self):
        series = {'id': 'energy', 'better': 'higher', 'values': {
            '2024': {'value': 0, 'basis': 'production', 'source': 'report 24'},
            '2025': {'value': 20, 'basis': 'production', 'source': 'report 25'},
        }}
        goal = {'id': 'energy_growth', 'metric': 'energy', 'basis': 'production',
                'deadline': 2025, 'operator': '>=', 'threshold': 15, 'unit': '%',
                'reference': 'relative', 'baseline_year': 2024}
        payload = {'metrics': [series], 'as_of_year': 2025, 'goals': [goal], 'assurance': {}}

        for before, basis, year, unit in (
            (None, 'production', 2024, '%'),
            (0, 'production', 2024, '%'),
            (-100, 'production', 2024, '%'),
            (10, 'another entity', 2024, '%'),
            (10, 'production', None, '%'),
            (10, 'production', 2025, '%'),
            (10, 'production', 2024, 'п. п.'),
        ):
            with self.subTest(before=before, basis=basis, year=year, unit=unit):
                series['values']['2024'] = None if before is None else {
                    'value': before, 'basis': basis, 'source': 'report 24',
                }
                goal.update(baseline_year=year, unit=unit)
                self.assertEqual(agent.iteration3.compare(payload)['goals']['energy_growth'],
                                 'Исполнение не установлено')

if __name__=='__main__':unittest.main()
