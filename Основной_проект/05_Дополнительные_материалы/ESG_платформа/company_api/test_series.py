"""Regression checks for year alignment and conservative comparison of disclosures."""
import unittest
from copy import deepcopy

import flow_tables as tables


def box(x, text):
    return (x, 10, x + len(text)*5, 18, text)


def row(year, values):
    columns = {str(year - i): v for i, v in enumerate(reversed(values))}
    table = dict(standard=tables.SERIES, boundary='Группа (ГО)', unit='чел.',
                 metric='Численность сотрудников', columns=columns, statement=values[-1],
                 pdf=str(year), header='Показатель ' + ' '.join(sorted(columns)))
    return dict(company='Группа', report_id=str(year), year=year, statement=values[-1],
                url=f'https://example.org/{year}.pdf', quote=' '.join(values), table=table)


class SeriesTest(unittest.TestCase):
    def setUp(self):
        self.left = row(2024, ['31', '42', '54'])
        self.right = row(2025, ['42', '54', '68'])

    def test_aligned_thousands_and_missing_column(self):
        header = [box(20, '2023'), box(90, '2024'), box(160, '2025')]
        numbers = [box(20, '1'), box(26, '200'), box(90, '1012'), box(160, '1033')]
        self.assertEqual([x[4] for x in tables.aligned_cells(header, numbers)], ['1 200', '1012', '1033'])
        self.assertIsNone(tables.aligned_cells(header, numbers[:-1]))
        self.assertIsNone(tables.aligned_cells(header, list(reversed(numbers))))
        self.assertIsNone(tables.aligned_cells(header, numbers[:2]+[box(105,'1012')]+numbers[3:]))

    def test_metadata_and_duplicates(self):
        def find(*others):
            return tables.counterparts(self.left, [self.left, *others], lambda r: True)
        self.assertEqual(find(self.right), [self.right])
        self.assertFalse(find(self.right, deepcopy(self.right)))
        for field in ['unit','metric','boundary','pdf']:
            other = deepcopy(self.right)
            other['table'][field] = '2024' if field == 'pdf' else 'другое'
            self.assertFalse(find(other))

    def test_minimum_shared_periods(self):
        for left, right in [(self.left, row(2025, ['54','68'])),
                            (row(2024, ['0','0','0']), row(2025, ['0','0','23'])),
                            (self.left, row(2025, ['41','54','68']))]:
            self.assertIsNone(tables.comparison(left, right, 'id'))

    def test_match_and_disagreement(self):
        match = tables.comparison(self.left, self.right, 'id')
        self.assertEqual((match['first'], match['second'], match['relation']), ('54','54','supports'))
        self.right['table']['columns']['2024'] = '53'
        self.assertEqual(tables.comparison(self.left, self.right, 'id')['relation'], 'contradicts')

    def test_breakdowns_and_overlapping_populations(self):
        self.assertFalse(tables.standalone('хищения и коррупция в подразделениях'))
        self.assertFalse(tables.standalone('Сотрудники Компании'))
        self.assertFalse(tables.standalone('опасных отходов'))
        self.assertFalse(tables.standalone('Доля женщин'))
        self.assertTrue(tables.standalone('Доля женщин среди специалистов'))
        self.assertTrue(tables.standalone('Количество микротравм'))
        a, b = self.left['table'], self.right['table']
        rows = {('r',1): a, ('r',2): dict(a, statement='other'), ('s',1): b}
        self.assertEqual(tables.unique_series(rows), {('s',1): b})

    def test_superscript_is_not_an_extra_digit(self):
        class Page:
            rotation = 0

            def get_text(self, *args, **kwargs):
                note = dict(flags=5, bbox=[8, 9, 12, 16])
                return dict(blocks=[dict(lines=[dict(spans=[note])])])
        self.assertFalse(tables.read_cells(Page(), [box(0, '113')]))

    def test_later_revision_may_supersede_two_older_reports(self):
        body = 'Текучесть кадров¹. Данные за 2022–2024 годы были пересчитаны'
        self.assertTrue(tables.ADJUSTED.search(body))
        pages = [('T-2025-ГО', 2025, 106, tables.folded(body))]
        self.assertIn('106', tables.revision_notice('Текучесть кадров', 2023, pages))
        self.assertIsNone(tables.revision_notice('Текучесть кадров', 2025, pages))
        self.assertIsNone(tables.revision_notice('Количество травм', 2023, pages))
