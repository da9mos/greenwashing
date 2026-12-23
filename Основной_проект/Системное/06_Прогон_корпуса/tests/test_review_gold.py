import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

from review_gold import TAB, audit_citations, compare, frozen_sample, read_reviews, write_template


class BlindReviewTests(unittest.TestCase):
    def test_blank_form_contains_only_source_data(self):
        sample = frozen_sample()
        with TemporaryDirectory() as directory:
            first, second = (Path(directory) / name for name in ('a.xlsx', 'b.xlsx'))
            for name in (first, second):
                write_template(name, sample)
                book = load_workbook(name)
                self.assertEqual(book.sheetnames, [TAB, 'Внешние свидетельства', 'Ряды показателей',
                                                  'Измерения по отчётам', 'Сверка цитат'])
                self.assertEqual(book[TAB].max_row, 151)
                self.assertEqual(book['Сверка цитат'].max_row, 151)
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

    def test_citation_audit_relocates_exact_text_without_closing_a_cut_quote(self):
        import pymupdf

        with TemporaryDirectory() as directory:
            root = Path(directory)
            pdf = root / 'report.pdf'
            with pymupdf.open() as document:
                first = document.new_page()
                first.insert_text((45, 60), 'There was a recorded incident')
                second = document.new_page()
                second.insert_text((45, 60), 'Freshwater use was measured')
                document.save(pdf)
            cases = [('exact', 'There was a recorded incident'),
                     ('other', 'Freshwater use was measured'),
                     ('truncated', 'There was a recorded inci'),
                     ('missing', 'Different statement')]
            sample = [(cid, 'Company', 'report', 1, quote, 'https://example.org/report#page=1')
                      for cid, quote in cases]
            output = root / 'audit.csv'
            registry = [{'report_id': 'report', 'repository_path': 'report.md'}]
            diagnosis = ({'report_id': 'report'}, {1: '', 2: ''})
            with patch('review_gold.read_json', return_value=registry), \
                    patch('review_gold.report_structure', return_value=diagnosis):
                audit_citations(sample, root, output)
            with output.open(encoding='utf-8-sig', newline='') as stream:
                rows = list(csv.DictReader(stream, delimiter=';'))
            self.assertEqual([row['Найденная страница'] for row in rows], ['1', '2', '', ''])
            self.assertTrue(rows[1]['PDF'].endswith('#page=2'))
            self.assertTrue(rows[2]['PDF'].endswith('#page=1'))
            self.assertEqual(rows[2]['Сверка'], 'Обрыв цитаты посреди слова')
            self.assertEqual(rows[3]['Сверка'], 'Требуется сверка')
