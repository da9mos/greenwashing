"""Offline checks of candidate coverage, prior-period guards and table routing."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pymupdf

import flow_extract as extract
import flow_pdf
from flow_model import Reviewer


@unittest.skipUnless(extract.current_disclosure, 'Requires the local extended register, ESG_LOCAL_CHECKOUT=1')
class CoverageTest(unittest.TestCase):
    def test_without_numeric_change_or_incident(self):
        examples = {
            'В группе действует антикоррупционная политика, утверждённая в 2019 году.': 'GR',
            'Общество создало Комитет по аудиту и утвердило положение о его работе.': 'GR',
            'По итогам 2025 года в компании трудятся 54 сотрудника с инвалидностью.': 'SR',
            'Снижение коэффициента LTIFR на 5% ежегодно от уровня 2021 года.': 'ST',
            'Предельная текучесть персонала не более 9% в 2026 году.': 'ST',
            'В 2025 году объём выбросов составил 25 тыс. тонн.': 'ER',
            'Группа ввела в эксплуатацию очистные сооружения сточных вод в 2025 году.': 'ER',
        }
        for quote, tag in examples.items():
            with self.subTest(quote=quote):
                self.assertTrue(extract.candidate(quote, 2025))
                self.assertEqual(extract.local_label(quote, 2025), tag)
                kind = 'результат' if tag[1] == 'R' else 'обязательство'
                claim = dict(statement=quote, type=kind, review={'extended': True})
                self.assertEqual(extract.rules.register_decision(claim, '2025')['action'], 'review')
                self.assertEqual(extract.rules.register_decision(dict(claim, repeat_of='a'), '2025')['action'],
                                 'archive')

    def test_preserve_original_register_and_reject_incomplete_or_hypothetical_text(self):
        claim = dict(statement='В обществе действует антикоррупционная политика.', type='результат')
        self.assertEqual(extract.rules.register_decision(claim, '2024')['action'], 'archive')
        for quote in [
            'В 2023 году выбросы компании составили 180 тыс. тонн.',
            'По сценарию развития выбросы составили бы 180 тыс. тонн.',
            'Группа планирует обновить политику защиты персональных данных.',
            'В компании действует политика обработки персональных данных для',
            'Кодекс корпоративной этики и рекомендации:',
            'Численность работников с инвалидностью 34 37 39',
        ]:
            with self.subTest(quote=quote):
                self.assertFalse(extract.candidate(quote, 2024))
                self.assertEqual(extract.local_label(quote, 2024), 'X')

    def test_criteria_are_reviewable_but_not_automatically_asserted(self):
        criterion = 'Комитет по аудиту создан решением Совета директоров Общества.'
        answers = {'1.1': criterion, '1.2': '□ Соблюдается', '1.3': '□ Частично соблюдается'}
        context = extract.page_context(answers)
        self.assertTrue(context)
        self.assertTrue(extract.candidate(criterion, 2024))
        self.assertEqual(extract.local_label(criterion, 2024, context), 'X')
        self.assertEqual(extract.local_label(criterion, 2024, False), 'GR')
        response = 'Частично соблюдается критерий 2. ' + criterion
        self.assertEqual(extract.local_label(response, 2024, context), 'GR')
        self.assertEqual(extract.local_label(response + ' Не соблюдается.', 2024, context), 'X')

    def test_do_not_attach_a_neighbouring_number_to_a_broken_chart_label(self):
        for quote in [
            'работников прошли обучение по тематике комплаенс в 2024 году >40 000',
            '6 ISO 45001 — международный стандарт безопасности труда. В компании введены меры.',
            '8 определяет политику в области климата компании',
        ]:
            self.assertEqual(extract.local_label(quote, 2024), 'X')
        self.assertEqual(extract.local_label(
            'В 2024 году 98 сотрудников прошли обучение по противодействию коррупции.', 2024), 'GR')
        self.assertEqual(extract.local_label(
            'Основной причиной травматизма в 2024 году стал выброс пара. Компания внедрила контроль.', 2024), 'SR')

    def test_narrative_and_table_in_local_and_agent_runs(self):
        # Exercise the normal PDF to selection pipeline. Substitute only the
        # geometric reader to test routing of an already validated annual cell.
        policy = 'В компании действует антикоррупционная политика, утверждённая в 2018 году.'
        table_text = 'Выбросы загрязняющих веществ, т 150 125 110'
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, ESG_LOCAL_CHECKOUT='1',
                                                             ESG_REMOTE_MODEL='0'):
            folder = Path(tmp)
            with pymupdf.open() as doc:
                for text in (policy, table_text):
                    doc.new_page().insert_htmlbox((20, 20, 570, 180), text)
                doc.save(folder/'input.pdf')
            found = [dict(title='Отчёт', year=2024, type='ГО', pages=2, company='Тест', code='TST',
                          url='https://example.org/test.pdf', path=str(folder/'input.pdf'))]
            reports, proof, reviews = flow_pdf.process(found, 'Тест', folder, lambda *_: None)
            self.assertEqual(extract.review_context(reports), {
                ('TST-2024-ГО', 1): False, ('TST-2024-ГО', 2): False})
            _, packets = extract.packets(reports)
            selection = folder/'labels.json'
            extract.agent_review(reports, packets, extract.instructions(), selection, None)
            data = json.loads(selection.read_text())
            self.assertEqual([v[2] for v in data['rows']], [policy])
            data['rows'][0][-1] = 'GR'
            selection.write_text(json.dumps(data))

            def scan(page, report, lines, *_):
                if not page.number:
                    return {}
                key, = [k for k, q in lines.items() if q == table_text]
                self.assertEqual(lines[key], table_text)
                return {(report['report_id'], key): dict(
                    block='E', statement='Тест. Выбросы загрязняющих веществ за 2024 год — 110 т',
                    metric='Выбросы загрязняющих веществ', unit='т', columns={'2024': '110'})}

            for review in (None, selection):
                with self.subTest(review=review), patch.object(extract.flow_tables, 'scan', side_effect=scan):
                    job = folder/('local' if review is None else 'agent')
                    job.mkdir()
                    (job/'pdf').symlink_to(folder/'pdf', target_is_directory=True)
                    records, _ = extract.classify(reports, proof, reviews, job, Reviewer(), lambda *_: None,
                                                  review=review)
                    claims = records['TST-2024-ГО']['claims']
                    self.assertEqual([(c['row_number'], c['block'], c['exact_quote']) for c in claims],
                                     [(1, 'G', policy), (2, 'E', table_text)])
                    self.assertEqual(claims[1]['decision']['basis'], 'verified_table')
                    self.assertEqual(claims[1]['review']['accepted'], 'ER')

    def test_notes_code_criteria_and_prior_results(self):
        self.assertTrue(extract.page_context({1:'Положение Кодекса корпоративного управления',2:'Примечание'}))
        self.assertEqual(extract.local_label('1 Понятие «авария» соответствует закону о промышленной безопасности.', 2024),'X')
        source = ('В 2024 году доля услуг, не относящихся к аудиту, была на допустимом уровне — '
                  'не более 9% от всех услуг, что подтвердил Комитет Совета директоров по аудиту.')
        self.assertEqual(extract.local_label(source, 2024), 'GR')
