"""No legacy claim registry, network access, model or canned company lookup."""

import tempfile
import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import evidence
import flow_longitudinal as years


def row(year, text, goal=False, **changes):
    record = dict(
        id=str(year),
        report_id=f'X-{year}',
        year=year,
        company='Исток',
        page=2,
        pages=3,
        statement=text,
        quote=text,
        type='обязательство' if goal else 'результат',
        url=f'https://example.org/{year}.pdf#page=2',
        block='E',
        checks=[],
        pdf_number_check='found',
    )
    return {**record, **changes}


def pairs(left, right, *more, reports=None):
    result = years.find([left], [left, right, *more], evidence.valid_quote, reports)
    return [m for _, m in result.get(left['id'], [])]


class CrossYear(unittest.TestCase):
    def test_explicit_threshold_at_deadline_only(self):
        left = row(2023, 'К 2025 году водопотребление ПАО «Исток» будет не более 50 м³.', True)
        right = row(2025, 'В 2025 году водопотребление ПАО «Исток» составило 49,5 м³.')
        before = deepcopy((left, right))
        (verified,) = pairs(left, right)
        self.assertEqual(
            ('supports', '<=', '49,5', 2025),
            tuple(verified[k] for k in ('relation', 'operator', 'second', 'period')),
        )
        self.assertEqual((left, right), before)
        for value, relation in [('50', 'supports'), ('50,1', 'contradicts')]:
            fact = row(2025, right['quote'].replace('49,5', value))
            self.assertEqual(pairs(left, fact)[0]['relation'], relation)
        for bad in [
            dict(year=2024),
            dict(company='Инвестор'),
            dict(block='S'),
            dict(url=left['url']),
            dict(pdf_number_check='unresolved'),
            dict(checks=['уточнение']),
            dict(type='декларация'),
            dict(review={'literal_pdfium': False}),
            dict(repeat_of='duplicate'),
            dict(statement='Другой показатель'),
        ]:
            self.assertFalse(pairs(left, {**right, **bad}))
        for a, b in [
            ('ПАО', 'АО'),
            ('ПАО', 'Группа'),
            ('49,5', 'около 49,5'),
            ('м³', 'тонн'),
            ('2025', '2024'),
            ('водопотребление', 'удельное водопотребление'),
            ('составило', 'должно составить'),
        ]:
            self.assertFalse(pairs(left, row(2025, right['quote'].replace(a, b))))

    def test_date_rephrasing_is_not_a_comparative_record(self):
        left = row(2023, 'В 2023 году энергопотребление АО Исток составило 41 ГДж.')
        right = row(2024, 'За 2023 год энергопотребление АО Исток составило 41 ГДж.')
        self.assertFalse(pairs(left, right))
        self.assertFalse(pairs(left, row(2024, left['quote'])))
        left = row(2023, 'В 2024 году энергопотребление АО Исток будет не менее 40 ГДж.', True)
        right = row(2024, 'В 2024 году энергопотребление АО Исток составило 41 ГДж.')
        self.assertEqual(pairs(left, right)[0]['relation'], 'supports')
        clone = [dict(report_id=r['report_id'], pdf_source_sha256='a' * 64) for r in (left, right)]
        self.assertFalse(pairs(left, right, reports=clone))

    def test_elapsed_years_are_context(self):
        a = row(2023, 'В 2023 году водопотребление АО Исток составило 45 м³.')
        b = row(2024, 'В 2024 году водопотребление АО Исток составило 46 м³.')
        values = pairs(a, b)
        self.assertEqual([v['relation'] for v in values], ['context'])

    def test_reduction_requires_matching_scope_and_baseline(self):
        first = row(
            2022,
            'В Компании установлена цель — к 2024 году снизить выбросы диоксида серы в атмосферу на 15% по сравнению с базовым 2018 годом.',
            True,
        )
        text = 'Компания зафиксировала выполнение и перевыполнение цели по снижению выбросов диоксида серы на 15% к уровню 2018 года. По итогам отчетного года выбросы сокращены на 22%.'
        (verified,) = pairs(first, row(2024, text))
        self.assertEqual(
            ('supports', '15', '22', 2018), tuple(verified[k] for k in ('relation', 'first', 'second', 'baseline'))
        )
        for old, new in [
            ('2018', '2019'),
            ('серы', 'азота'),
            ('15%', '19%'),
            ('22%', '1%'),
            ('22%', '22% по площадке'),
            ('Компания', 'Площадка'),
            ('выбросы сокращены', 'выбросы планируется сократить'),
        ]:
            self.assertTrue(
                all(v['relation'] == 'context' for v in pairs(first, row(2024, text.replace(old, new))))
            )

    def test_suppliers_cost_not_supplier_count(self):
        first = row(
            2023,
            '«Исток» ставит перед собой цель к 2025 году провести ESG-оценку 65% поставщиков по стоимости закупок.',
            True,
        )
        text = 'В 2025 году «Исток» достиг поставленной ранее цели по проведению ESG-оценки более 65% поставщиков по сумме закупок. По итогам отчетного года показатель составил 67,1%.'
        second = row(2025, text)
        (verified,) = pairs(first, second)
        self.assertEqual(('supports', '65', '67,1'), tuple(verified[k] for k in ('relation', 'first', 'second')))
        for old, new in [
            ('по сумме закупок', 'по количеству'),
            ('67,1%', '64%'),
            ('Исток', 'Партнёр'),
            ('2025', '2024'),
        ]:
            self.assertFalse(pairs(first, row(2025, text.replace(old, new))))

    def test_changed_deadline_does_not_establish_failure(self):
        left = row(2023, 'Снижение коэффициента LTIFR до 0,75 к 2024 году', True)
        right = row(2024, 'Снижение коэффициента LTIFR до 0,75 к 2029 году', True)
        (result,) = pairs(left, right)
        self.assertEqual(result['relation'], 'context')
        self.assertIn('2029', result['explanation'])
        self.assertIn('2024', result['explanation'])

    def test_markdown_method_note_context_only(self):
        left = row(2023, 'К 2024 году снизить удельное потребление воды на 4% по сравнению с 2019 годом.', True)
        note = 'В 2024 году подход к расчету удельного потребления воды скорректирован.'
        other = row(2024, 'Новый отчёт.')
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / 'report.md'
            md.write_text('<!-- pdf_page: 2 -->\n' + note, encoding='utf8')
            reports = [
                dict(
                    report_id=other['report_id'],
                    company=other['company'],
                    year=2024,
                    physical_pages=3,
                    repository_path=str(md),
                    pdf_source_url=other['url'],
                    packaged_md_sha256=sha256(md.read_bytes()).hexdigest(),
                )
            ]
            (found,) = pairs(left, other, reports=reports)
            self.assertEqual(found['relation'], 'context')
            md.write_text('<!-- pdf_page: 1 -->\n' + note, encoding='utf8')
            self.assertFalse(pairs(left, other, reports=reports))

    def test_comparison_uses_actual_emissions_not_plan(self):
        left = row(
            2022,
            'Компания планирует к 2024 году сократить выбросы оксидов азота не менее чем на 16% к уровню 2019 года.',
            True,
        )
        text = 'По итогам 2024 года Компания сократила выбросы оксидов азота на 12,5% к уровню 2019 года.'
        (result,) = pairs(left, row(2024, text))
        self.assertEqual((result['relation'], result['baseline']), ('contradicts', 2019))
        for a, b in [
            ('2019', '2020'),
            ('оксидов азота', 'оксида углерода'),
            ('компания', 'подрядная организация'),
            ('сократила', 'планирует сократить'),
        ]:
            values = pairs(left, row(2024, text.lower().replace(a, b)))
            self.assertTrue(all(q['relation'] == 'context' for q in values))
        (shifted,) = pairs(left, row(2024, text.replace('2019', '2020')))
        self.assertIn('Годы базы различаются', shifted['explanation'])

    def test_different_annual_units_and_reporting_scopes(self):
        goal = row(2023, 'К 2025 году выбросы АО Исток составят не более 100 тонн.', True)
        fact = row(2025, 'В 2025 году выбросы АО Исток составили 99 тонн.')
        self.assertEqual(pairs(goal, fact)[0]['relation'], 'supports')
        for changed in [
            'В 2025 году выбросы АО Исток составили 99 тыс. тонн.',
            'В 2025 году выбросы группы Исток составили 99 тонн.',
            'В 2025 году выбросы АО Исток составили 99 тонн, по пересчитанным данным.',
            'В 2025 году выбросы АО Исток составили 99 тонн без учета филиалов.',
        ]:
            self.assertFalse(pairs(goal, row(2025, changed)))
