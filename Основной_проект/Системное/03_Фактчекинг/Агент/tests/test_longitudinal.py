from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / '03_Фактчекинг/Агент'))
from longitudinal import (attainment, compare_disclosures, goal_operator, locate_pdf_quote,
                          locate_unique_page, normalized, page_match, restatement_candidates,
                          screen_event, truncated_pdf_quote, truncated_word_suggestion)


class LongitudinalTests(unittest.TestCase):
    def observation(self, **updates):
        return {'entity': 'CMP', 'metric': 'emissions', 'period': 2023, 'unit': 'tonnes',
                'boundary': 'group', 'method': 'method A', 'baseline': 'absolute',
                'report_year': 2023, 'value': '313,5', 'page': 12, 'comparable': True, **updates}

    def test_same_year_restated_or_discrepancy(self):
        first = self.observation()
        second = self.observation(**{'report_year': 2025})
        self.assertEqual(compare_disclosures([first, second])[0][2], 'Совпадает')
        second.update(value=321)
        self.assertEqual(compare_disclosures([first, second])[0][2], 'Расхождение к сверке')
        second.update(restatement='scope corrected', restatement_page=15)
        self.assertEqual(compare_disclosures([first, second])[0][2], 'Пересчёт пояснён')
        for key in ('boundary', 'unit', 'method', 'period', 'baseline'):
            different = {**second, key: 'different'}
            self.assertFalse(compare_disclosures([first, different]))

    def test_deadline_and_scope(self):
        goal = {'deadline': 2025, 'operator': '>=', 'target': 20, 'unit': '%'}
        first = self.observation(period=2024, value='22')
        outcome, _, _ = attainment(goal, [first], 2024)
        self.assertEqual(outcome, 'Срок впереди')
        outcome, _, _ = attainment(goal, [first], 2025)
        self.assertEqual(outcome, 'Требует проверки')
        second = self.observation(period=2025, value='12', comparable=False)
        outcome, _, _ = attainment(goal, [first, second], 2025)
        self.assertEqual(outcome, 'Требует проверки')
        second['comparable'] = True
        outcome, hit, _ = attainment(goal, [first, second], 2025)
        self.assertEqual(outcome, 'Порог не достигнут — к сверке')
        self.assertIs(hit, second)
        third = dict(second, value='21', report_year=2026)
        self.assertEqual(attainment(goal, [second, third], 2026)[0], 'Требует проверки')
        self.assertEqual(attainment(goal, [third], 2026)[0], 'Порог достигнут')
        self.assertEqual(attainment(dict(goal, revised=True), [third], 2026)[0], 'Цель или база изменены')

    def test_report_accepts_earlier_measurement_without_changing_its_year(self):
        goal = {'deadline': 2025, 'operator': '>=', 'target': 65, 'unit': 'п. п.'}
        earlier = self.observation(period=2024, report_year=2025, value=76)
        self.assertEqual(attainment(goal, [earlier], 2025)[0], 'Требует проверки')
        earlier.update(assessment_period=2025, assessment_basis='В отчёте принят последний опрос.')
        status, hit, reason = attainment(goal, [earlier], 2025)
        self.assertEqual(status, 'Порог достигнут')
        self.assertEqual(hit['period'], 2024)
        self.assertIn('Данные за 2024 год.', reason)
        conflicting = self.observation(period=2025, report_year=2025, value=61)
        self.assertEqual(attainment(goal, [earlier, conflicting], 2025)[0], 'Требует проверки')

    def test_html_cells_keep_multi_year_decimals_separate(self):
        body = '<tr><td>Выбросы</td><td>10,2</td><td>11,4</td></tr>'
        pages = {15: normalized(body)}
        self.assertEqual(page_match(pages, '15', 'Выбросы 10,2 11,4'), 15)
        self.assertIsNone(page_match(pages, '14', 'Выбросы 10,2 11,4'))
        self.assertIsNone(page_match(pages, '15', 'Выбросы 10,2 114'))

    def test_partial_token_is_flagged_but_is_not_an_exact_match(self):
        variants = {15: ('требования прошли проверку полностью',)}
        self.assertTrue(truncated_pdf_quote(variants, 15, 'прошли провер'))
        self.assertFalse(truncated_pdf_quote(variants, 16, 'прошли провер'))
        self.assertFalse(truncated_pdf_quote(variants, 15, 'шли провер'))
        self.assertEqual(locate_pdf_quote(variants, 15, 'прошли провер'), (None, 'missing'))
        self.assertEqual(truncated_word_suggestion(variants[15], 'прошли провер'), 'проверку')
        self.assertIsNone(truncated_word_suggestion(('прошли проверку', 'прошли проверки'), 'прошли провер'))
        self.assertIsNone(truncated_word_suggestion(('всё проверено',), 'прошли провер'))

    def test_literal_comparison_must_match_archived_threshold(self):
        self.assertEqual(goal_operator('x <= 0.238', 0.238), '<=')
        self.assertEqual(goal_operator('x ≥ 12', '12'), '>=')
        self.assertIsNone(goal_operator('x <= 0.238', '0.25'))
        self.assertIsNone(goal_operator('x >= 80; observed x > 90', '80'))

    def test_new_page_requires_unique_exact_text(self):
        pages = {1: 'краткий отчёт', 4: 'выбросы составили 12 тонн'}
        self.assertEqual(locate_unique_page(pages, 'выбросы составили 12 тонн'), 4)
        pages[5] = pages[4]
        self.assertIsNone(locate_unique_page(pages, 'выбросы составили 12 тонн'))

    def test_pdf_lookup_uses_both_reading_orders_and_requires_a_unique_page(self):
        pages = {3: ('проект итог', 'итог проект'), 5: ('проект итог',)}
        self.assertEqual(locate_pdf_quote(pages, 3, 'итог проект'), (3, 'cited'))
        self.assertEqual(locate_pdf_quote(pages, 4, 'итог проект'), (3, 'other'))
        self.assertEqual(locate_pdf_quote(pages, 4, 'проект итог'), (None, 'ambiguous'))
        self.assertEqual(locate_pdf_quote(pages, 4, 'проект 10 итог'), (None, 'missing'))

    def test_restatement_scan_returns_page_and_clue(self):
        pages = {2: 'показатель за 2023 год пересчитан вследствие изменения методики',
                 3: 'значение пересчитано за отчетный 2025 год'}
        self.assertEqual(list(restatement_candidates(pages, 2025)), [(2, [2023], pages[2])])

    def test_event_search_leaves_unmatched_open(self):
        event = {'anchors': ['месторождение Тихое', 'река Белая']}
        pages = {12: normalized('Разлив у месторождение Тихое затронул река Белая'),
                 15: normalized('Документ о промышленной безопасности')}
        self.assertEqual(screen_event(event, [('A', pages)])[1], [('A', 12)])
        self.assertIn('к сверке', screen_event(event, [('A', {15: pages[15]})])[0])
        self.assertEqual(screen_event({'anchors': ['река', 'река']}, [('A', pages)])[0],
                         'Нужны поисковые признаки')
