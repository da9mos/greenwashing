from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import load_workbook

from review_gold import TAB, compare, frozen_sample, read_reviews, write_template


class BlindReviewTests(unittest.TestCase):
    def test_blank_form_contains_only_source_data(self):
        sample = frozen_sample()
        with TemporaryDirectory() as directory:
            first, second = (Path(directory) / name for name in ('a.xlsx', 'b.xlsx'))
            for name in (first, second):
                write_template(name, sample)
                book = load_workbook(name)
                self.assertEqual(book.sheetnames, [TAB, 'Внешние свидетельства', 'Ряды показателей', 'Измерения по отчётам'])
                self.assertEqual(book[TAB].max_row, 151)
                self.assertEqual(read_reviews(name, sample), {})
            report = compare(first, second, sample, ('Reviewer One', 'Reviewer Two'))
            self.assertEqual(report['both_annotated'], 0)
            self.assertIsNone(report['kappa_before_adjudication'])

    def test_changed_quote_or_unsupported_annotation_is_rejected(self):
        sample = frozen_sample()
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'review.xlsx'
            write_template(path, sample)
            book = load_workbook(path)
            book[TAB]['G2'] = 'подтверждено'
            book.save(path)
            with self.assertRaisesRegex(ValueError, 'Нужны класс'):
                read_reviews(path, sample)
            book[TAB]['E2'] = 'changed quote'
            book.save(path)
            with self.assertRaisesRegex(ValueError, 'изменена'):
                read_reviews(path, sample)
