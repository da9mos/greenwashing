"""Contract checks for the quick register, including a company outside the corpus."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import run_company as runner
import register_report


class CompanyRegister(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.registry = self.root / 'index.json'
        self.md = self.root / 'input.md'
        self.md.write_text('<!-- pdf_page: 1 -->\nНа заводе произошло 12 аварий.\n'
                           '<!-- pdf_page: 2 -->\nОглавление.', encoding='utf-8')
        self.add(2025, 'ЭО')
        self.report = runner.select(self.registry, 'NEW')[0]
        self.group = next(runner.batches(self.report))
        self.raw = '1.1|E|Р|На заводе произошло 12 аварий.\n2.0|X|X|Оглавление.'

    def add(self, year, kind):
        register_report.register(self.registry, self.md, 'NEW', 'Новый завод', year, kind,
                                 'https://example.org/report.pdf#page=100')

    def test_policy_defaults_and_current_taxonomy(self):
        prompt = runner.instructions()
        for filename in ('esg_agent_v3_1.md', 'iteration3.md'):
            rules = (runner.worker.AGENT/'agent'/filename).read_text(encoding='utf-8')
            self.assertIn(rules.partition(runner.agent.iteration3.REGISTER_SECTION)[0], prompt)
        self.assertIn(runner.agent.iteration3.PROFILE, prompt)
        self.assertIn('безопасность труда', prompt)
        self.assertIn('classification_rules', prompt)

    def test_no_missing_pages_invalid_anchors_or_empty_statements(self):
        for text in (self.raw.splitlines()[0], self.raw.replace('1.1', '3.2'),
                     self.raw.replace('1.1', '1.2'), self.raw.replace('E|Р', 'X|Д'),
                     self.raw.replace('На заводе произошло 12 аварий.', 'В 2025 г.'),
                     self.raw.replace('На заводе', '=SUM(A1)')):
            with self.subTest(text=text), self.assertRaises(ValueError):
                runner.parse_response(self.report, self.group, text)

    def test_flag_changed_number_and_minus_sign_without_losing_row(self):
        for value in ('2', '−12', '12,4'):
            claims, _ = runner.parse_response(self.report, self.group, self.raw.replace('12', value))
            self.assertEqual(len(claims), 1)
            self.assertIn('Проверить числа', claims[0]['checks'][0])

    def test_annual_column_mismatch(self):
        self.group[1]['1.1'] = ('<table><tr><th>Тема</th><th>2024</th><th>2025</th></tr>'
                                '<tr><td>Аварии</td><td>12</td><td>45</td></tr></table>')
        raw = self.raw.replace('На заводе', 'В 2025 году на заводе')
        bad, _ = runner.parse_response(self.report, self.group, raw)
        good, _ = runner.parse_response(self.report, self.group, raw.replace('12', '45'))
        self.assertIn('другом столбце', str(bad))
        self.assertNotIn('другом столбце', str(good))
        self.assertIn('Сверить расположение', str(good))

    def test_pdf_numbers_do_not_merge_adjacent_cells(self):
        cells = '306\u00a0010\n313\u202f049\t316 232\n81,6 0 695,7\n31.12.2025'
        self.assertEqual(runner.numeric_tokens(cells), {
            '306010', '313049', '316232', '81,6', '0', '695,7', '31', '12', '2025'})

    def test_numeric_footnote_is_not_part_of_the_value(self):
        from unittest.mock import Mock
        import pymupdf
        page = Mock()
        page.get_text.return_value = {'blocks': [{'lines': [
            {'spans': [{'text': '45', 'flags': 0},
                       {'text': '5', 'flags': pymupdf.TEXT_FONT_SUPERSCRIPT}]},
            {'spans': [{'text': '−7,69', 'flags': 0}]},
            {'spans': [{'text': '45', 'flags': 0}, {'text': '6', 'flags': 0}]}
        ]}]}
        self.assertEqual(runner.pdf_numbers(page), {'45', '-7,69', '456'})

    def test_arrow_requires_direction_check_even_when_magnitude_matches(self):
        self.group[1]['1.1'] = 'Выбросы ↓12 %'
        claims, _ = runner.parse_response(self.report, self.group,
            '1.1|E|Р|Выбросы выросли на 12 %.\n2.0|X|X|Оглавление.')
        self.assertIn('Сверить направление изменения с PDF', claims[0]['checks'])

    def test_company_boundary_comes_only_from_cited_footnote(self):
        self.group[1]['1.2'] = '1 Данные представлены по заводам группы без филиалов. 2 Другой показатель.'
        raw = self.raw.replace('заводе', 'заводе этого периметра')
        first, _ = runner.parse_response(self.report, self.group, raw)
        second, _ = runner.parse_response(self.report, self.group, raw.replace('1.1|','1.1,1.2|'))
        self.assertIn('Уточнить состав', str(first[0]['checks']))
        self.assertTrue(second[0]['statement'].endswith('Данные представлены по заводам группы без филиалов.'))

    def test_cache_identity_and_recovery_of_partial_response(self):
        calls = []
        def fake_run(command, **kwargs):
            calls.append(kwargs['input'])
            output = Path(command[command.index('-o') + 1])
            # Full batch omitted page 2. Split requests can answer both pages.
            output.write_text(self.raw.splitlines()[int('Страницы 2–2' in calls[-1])], encoding='utf-8')
            return runner.subprocess.CompletedProcess(command, 0)
        def run(rules):
            return runner.process_group(self.report, self.group, rules, self.root, 'test-model')
        with patch.object(runner.subprocess, 'run', side_effect=fake_run):
            tasks = run('rules')
            self.assertEqual(len(tasks), 2)
            result = runner.assemble([self.report], tasks, 'test-model')[self.report['report_id']]
            self.assertEqual(len(result['claims']), 1)
            self.assertEqual(result['page_notes'], [{'page': 2, 'reason': 'Оглавление.'}])
            self.assertEqual(run('rules'), tasks)
            self.assertEqual(len(calls), 3)
            run('updated rules')
            self.assertEqual(len(calls), 6)

    def test_same_year_order_source_and_pending_checks(self):
        self.add(2025, 'ОУР')
        self.add(2024, 'ОУР')
        reports = runner.select(self.registry, 'NEW')
        records = {}
        for r in reports:
            claims, notes = runner.parse_response(r, self.group, self.raw)
            records[r['report_id']] = dict(claims=claims, page_notes=notes)
        data = runner.workbook_input(reports, records)
        self.assertEqual([s['title'] for s in data['sheets']], ['2024','2025'])
        sheet = data['sheets'][1]
        self.assertEqual([row[0] for row in sheet['rows']], [1,2])
        self.assertEqual([row[2] for row in sheet['rows']], ['ОУР 2025, с. 1', 'ЭО 2025, с. 1'])
        self.assertEqual(sheet['links'], ['https://example.org/report.pdf#page=1'] * 2)
        self.assertEqual(data['headers'], ['№', 'Заявление', 'Источник заявления', 'Тип заявления',
                                           'E/S/G', 'Проверка по другим годам', 'Общая проверка',
                                           'Комментарий', 'Источник проверки'])
        self.assertEqual(sheet['rows'][0][5:], ['Не проводилась', 'Не проверено', '—', '—'])

    def test_avoid_losing_other_years_or_unrelated_work(self):
        rid = self.report['report_id']
        folder = self.root / self.report['company'] / 'Данные'
        folder.mkdir(parents=True)
        other = folder/'NEW-2024-ОУР.json'
        other.write_text('keep')
        with self.assertRaisesRegex(ValueError, 'прежние отчёты'):
            runner.publish([self.report], {rid:{'claims':[]}}, self.root)
        self.assertEqual(other.read_text(), 'keep')

    def test_changed_text_cannot_reuse_cache(self):
        self.md.write_text('<!-- pdf_page: 1 -->\nИзменение данных.', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'изменился исходник'):
            list(runner.batches(self.report))

    def test_offline_roundtrip_preserves_every_row_and_handoff(self):
        rid = self.report['report_id']
        folder = self.root / 'cache'
        folder.mkdir()
        (folder/'response.txt').write_text(self.raw+'\n'+self.raw.splitlines()[0], encoding='utf-8')
        records = runner.assemble([self.report], [(self.report,self.group,folder,'test')], 'test-model')
        claims = records[rid]['claims']
        self.assertEqual(len(claims), 2)
        self.assertEqual(claims[1]['repeat_of'], claims[0]['id'])
        output = self.root / 'results'
        def fake_book(data, folder, staging):
            folder.mkdir()
            (folder/(data['company']+'.xlsx')).touch()
        with patch.object(runner, 'write_book', side_effect=fake_book):
            runner.publish([self.report], records, output)
        self.assertEqual(records, runner.load_results([self.report], output))
        for _ in range(2):
            runner.prepare_queue([self.report], output, self.root/'queue')
        plan = runner.worker.factcheck.load(self.root/'queue'/rid)
        self.assertEqual([row['source_id'] for row in plan['claims']], [row['id'] for row in claims if row['row_number']])
        self.assertFalse(plan['extraction_coverage_complete'])
        claims[0]['statement'] = 'Новая строка.'
        runner.base.write(output / self.report['company'] / 'Данные' / (rid+'.json'), records[rid])
        with self.assertRaisesRegex(ValueError, 'повреждён'):
            runner.load_results([self.report], output)
        with self.assertRaisesRegex(ValueError, 'другая версия'):
            runner.prepare_queue([self.report], output, self.root/'queue')

    def test_one_current_year_per_metric_without_discarding_history(self):
        rows = [f'1.1|S|Р|За {year} год число {metric} составило {n}.'
                for metric in ('пожаров', 'пострадавших', 'погибших')
                for year, n in [(2023,1),(2024,2),(2025,0)]]
        rows += ['1.1|S|Р|За 2025 год проведены 4 учения по тушению пожаров.',
                 '1.1|S|Р|В 2025 году аварий не было.',
                 '1.1|E|О|К 2030 году снизить выбросы на 25 % относительно 2020 года.',
                 '1.1|E|Р|В 2025 году выбросы выросли на 4 % к 2024 году.',
                 '2.0|X|X|Оглавление.']
        claims, _ = runner.parse_response(self.report, self.group, '\n'.join(rows))
        data = runner.workbook_input([self.report], {self.report['report_id']:{'claims':claims}})
        sheet = data['sheets'][0]
        self.assertEqual(sheet['candidates'], 13)
        self.assertEqual([i for i,c in enumerate(claims,1) if c['row_number']], [3,6,9,11,12,13])
        self.assertEqual([r[0] for r in sheet['rows']], list(range(1,7)))
        self.assertEqual([r[1] for r in sheet['rows']], [c['statement'] for c in claims if c['row_number']])
        self.assertEqual(claims[0]['decision']['basis'], 'prior_period')
        self.assertEqual(claims[11]['decision']['basis'], 'commitment')


    def test_potential_and_prevention_are_not_results(self):
        rows = [
            '1.1|E|Р|Модернизация позволяет снизить энергопотребление на 45 %.',
            '1.1|S|Р|В зале установили 12 татами для снижения риска травм.',
            '1.1|S|Р|Выявлено 12 рисков производственной безопасности, включая риски травм.',
            '1.1|E|Р|В 2025 году модернизация позволила снизить энергопотребление на 45 %.',
            '2.0|X|X|Оглавление.']
        claims, _ = runner.parse_response(self.report, self.group, '\n'.join(rows))
        runner.workbook_input([self.report], {self.report['report_id']:{'claims':claims}})
        self.assertEqual([c['row_number'] for c in claims], [None, None, None, 1])

    def test_program_years_are_not_target_values(self):
        rows = [
            '1.1|E|О|Программа ПАО «Газпром» на 2023–2025 гг. предусматривает исследования скважин без стравливания, эвакуацию газа и обнаружение и ликвидацию утечек.',
            '1.1|E|О|Программа ПАО «Газпром» на 2023–2025 гг. предусматривает внедрение технологий и разработку решений для оптимизации работы энергетического оборудования ЕСГ и снижения потребления и потерь газа.',
            '1.1|S|Р|В мартовском учении 2025 года по защите от пожаров участвовали 43 организации.',
            '1.1|G|Р|В 2025 году уплачено 200 млн руб. налогов без учета штрафов.',
            '1.1|E|Р|Компания планирует внедрить 250 мероприятий по сокращению выбросов.',
            '1.1|E|О|К 2030 году завод снизит потери газа на 10 % к 2024 году.',
            '1.1|E|Р|В 2025 году потери природного газа при аварии составили 350 м³.',
            '2.0|X|X|Оглавление.']
        claims, _ = runner.parse_response(self.report, self.group, '\n'.join(rows))
        result = runner.workbook_input([self.report], {self.report['report_id']:{'claims':claims}})
        self.assertEqual([c['row_number'] for c in claims], [None]*5+[1,2])
        self.assertEqual(len(result['sheets'][0]['rows']), 2)
        self.assertEqual(claims[0]['decision']['basis'], 'no_measurable_target')


if __name__ == '__main__':
    unittest.main()
