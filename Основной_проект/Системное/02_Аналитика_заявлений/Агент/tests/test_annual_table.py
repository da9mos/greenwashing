"""Annual-cell regressions based on the SHLZ-2024 injury table."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str((Path(__file__).resolve().parents[4] / '02_Аналитика_заявлений/Агент/scripts')))
from annual_table import annual_tables, check_annual_cells


# SHLZ-2024-ОУР.md, table at lines 6814-6821. Keep repeated digits,
# explicit unit spans and the multiline LTIFR unit from the report.
SHLZ_TABLE = '''<table>
<tr><td colspan="1" rowspan="1">Показатель</td><td colspan="1" rowspan="1"></td><td colspan="1" rowspan="1">2022</td><td colspan="1" rowspan="1">2023</td><td colspan="1" rowspan="1">2024</td></tr>
<tr><td colspan="1" rowspan="1">Общее количество инцидентов</td><td colspan="1" rowspan="1">шт.</td><td colspan="1" rowspan="1">5</td><td colspan="1" rowspan="1">16</td><td colspan="1" rowspan="1">12</td></tr>
<tr><td colspan="1" rowspan="1">Со смертельным исходом</td><td colspan="1" rowspan="1">шт.</td><td colspan="1" rowspan="1">0</td><td colspan="1" rowspan="1">0</td><td colspan="1" rowspan="1">0</td></tr>
<tr><td colspan="1" rowspan="1">Количество микротравм</td><td colspan="1" rowspan="1">шт.</td><td colspan="1" rowspan="1">5</td><td colspan="1" rowspan="1">14</td><td colspan="1" rowspan="1">7</td></tr>
<tr><td colspan="1" rowspan="1">Зарегистрированные несчастные случаи</td><td colspan="1" rowspan="1">шт.</td><td colspan="1" rowspan="1">0</td><td colspan="1" rowspan="1">2</td><td colspan="1" rowspan="1">5</td></tr>
<tr><td colspan="1" rowspan="1">Уровень LTIFR</td><td colspan="1" rowspan="1">1 млн *<br/>кол-во травм/<br/>общее кол-во<br/>отр. часов</td><td colspan="1" rowspan="1">0</td><td colspan="1" rowspan="1">0,19</td><td colspan="1" rowspan="1">0,41</td></tr>
</table>'''
ACCIDENTS = 'Зарегистрированные несчастные случаи'


class AnnualCellTests(unittest.TestCase):
    def check_claim(self, value, year, metric=ACCIDENTS, text=SHLZ_TABLE):
        calls = []

        def require(condition, message):
            calls.append(condition)
            if not condition:
                raise ValueError(message)

        claim = {
            'id': 'injuries', 'source_kind': 'table', 'type': 'результат',
            'quantitative': True, 'metric': metric, 'value': value,
            'period': year,
            'evidence': [
                {'role': 'metric', 'block_id': 'b1', 'quote': metric},
                {'role': 'value', 'block_id': 'b1', 'quote': value},
            ],
        }
        check_annual_cells(claim, {'b1': text},
                           {'b1': list(annual_tables(text))}, require)
        return calls

    def test_correct_annual_pairs(self):
        for value, year in [('2', '2023'), ('5', '2024')]:
            with self.subTest(value=value, year=year):
                self.assertEqual(self.check_claim(value, year), [True])

    def test_cannot_borrow_value_from_another_year(self):
        for value, year in [('2', '2024'), ('5', '2023'), ('0', '2024')]:
            with self.subTest(value=value, year=year):
                with self.assertRaisesRegex(ValueError, 'ячейке'):
                    self.check_claim(value, year)

    def test_cannot_borrow_value_from_another_row(self):
        # Seven is present in the 2024 micro-injury cell, not accident cell.
        with self.assertRaisesRegex(ValueError, 'ячейке'):
            self.check_claim('7', '2024')

    def test_genuine_zero_is_supported(self):
        self.assertEqual(self.check_claim('0', '2024', 'Со смертельным исходом'), [True])
        self.assertEqual(self.check_claim('0', '2022'), [True])

    def test_merged_header_is_left_for_review(self):
        merged = SHLZ_TABLE.replace(
            '<table>', '<table><tr><th colspan="5">Охрана труда</th></tr>', 1)
        self.assertEqual(list(annual_tables(merged)), [])
        self.assertEqual(self.check_claim('2', '2024', text=merged), [])

    def test_incomplete_or_ambiguous_table_is_left_for_review(self):
        examples = (
            SHLZ_TABLE.replace('>2022</td>', '>2024</td>', 1),
            SHLZ_TABLE.replace('<td colspan="1" rowspan="1">2022</td>', '', 1),
            SHLZ_TABLE.replace('<td colspan="1" rowspan="1">12</td>', '', 1),
            '<table><tr><td>' + SHLZ_TABLE + '</td></tr></table>',
        )
        for example in examples:
            with self.subTest(example=example[:160]):
                self.assertEqual(list(annual_tables(example)), [])

    def test_no_reliable_metric_cell_is_left_for_review(self):
        self.assertEqual(self.check_claim('2', '2024', 'Несчастные случаи'), [])


if __name__ == '__main__':
    unittest.main()
