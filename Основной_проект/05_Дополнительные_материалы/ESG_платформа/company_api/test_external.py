"""Checks for public register identity, report-level assurance and sector routing."""
import hashlib
import json
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import evidence as e
import flow_external as ext

TITLE = 'Свидетельство об общественном заверении отчета Компании «Пример» за 2024 год'
TEXT = 'Отчет об устойчивом развитии ПАО «Пример» за 2024 год прошел процедуру общественного заверения в Совете РСПП.'
PDF = '/files/rspp.ru/upload/one.pdf'


def directory(path=PDF):
    return ('var REG = { C: ["ПАО «Пример»"] }; RSPP_SD_DATA.FILES = '
            + json.dumps({'t:'+TITLE:path})+';').encode()


def fetch(url, **kwargs):
    host = urlsplit(url).hostname
    if url == ext.REGISTER:
        return directory(), 'application/javascript', url
    if url == 'https://rspp.ru'+PDF:
        return b'%PDF-test','application/pdf',url
    if host == 'bo.nalog.gov.ru':
        return b'{"content":[],"totalElements":0}', 'application/json', url
    if host == 'rpn.gov.ru':
        return 'Ничего не найдено'.encode(), 'text/html', url
    if host == 'legalacts.ru':
        return 'Найдено всего 0 документов'.encode(), 'text/html', url
    if host == 'www.interfax.ru':
        return 'Поиск по новостям. Ничего не найдено.'.encode(), 'text/html', url
    raise AssertionError('Unexpected URL '+url)


class ExternalTest(unittest.TestCase):
    def test_metadata_or_listing_without_document_is_not_assurance(self):
        with patch.object(e, 'fetch_public', side_effect=[(directory(), 'application/javascript', ext.REGISTER),
                                                        ValueError('Источник ответил HTTP 403')]):
            jobs, docs = e.industry_registry('пример', {2024}, lambda *_: None)
        self.assertEqual(jobs[1][0]['status'], 'blocked')
        self.assertIn('403', jobs[1][0]['outcome_note'])
        self.assertFalse(e.public_assurance([], docs))
        self.assertFalse(ext.register(directory('/files/rspp.ru/../../a.pdf'), 'пример', {2024})[1])
        self.assertFalse(ext.register(directory(), 'пример', {2023})[1])

    def test_exact_issuer_year_and_type_required_for_certificate(self):
        for wrong in (TEXT.replace('ПАО «Пример»','ПАО «Пример Сервис»'), TEXT.replace('2024', '2023'),
                      TEXT.replace('прошел', 'не прошел')):
            with patch.object(ext,'certificate_text',return_value=wrong):
                self.assertIsNone(ext.certificate(b'%PDF-1', 'application/pdf', 'https://rspp.ru/1', TITLE, 2024))

    def test_research_distinguishes_report_assurance_from_claim_proof(self):
        rows = [dict(id=str(year), year=year, topic='выбросы', block='E') for year in (2023,2024)]
        rows.append(dict(id='g',year=2024,topic='совет директоров',block='G'))
        with patch.object(e,'fetch_public',side_effect=fetch), patch.object(ext,'certificate_text',return_value=TEXT):
            queries, docs, jobs = e.research(rows, 'пример', lambda *_:None)
        self.assertTrue(all(q['status']=='completed' for q in jobs))
        self.assertTrue(all(q.get('scope')!='assurance' for q in queries['2023']))
        self.assertEqual(sum(q['scope']=='assurance' for q in queries['2024']), 1)
        self.assertTrue(all(v['searched_at']<=w['searched_at'] for v,w in zip(queries['g'],queries['g'][1:])))
        self.assertEqual({q['stage'] for q in jobs if q['scope']=='topic'}, {'regulators','media'})
        self.assertTrue(any(q['stage']=='courts' and q['category']=='court_cases' for q in queries['g']))
        self.assertFalse(any(s.get('official_statistics') for s in docs.values()))
        report=dict(company='Пример',year=2024,report_type='ОУР',report_id='TEST-2024-ОУР')
        result,=e.public_assurance([report], docs)
        self.assertEqual(result['status'],'yes')
        self.assertIn(result['quote'],TEXT)
        self.assertEqual(docs[result['source_id']]['pdf_sha256'],hashlib.sha256(b'%PDF-test').hexdigest())
        self.assertEqual(e.public_assurance([dict(report,report_type='ИО')],docs)[0]['status'],'unknown')

    def test_fns_ambiguity_and_incomplete_search_are_never_resolved(self):
        url='https://bo.nalog.gov.ru/advanced-search/organizations/search?query=test'
        row=dict(id=9,shortName='ПАО "<strong>Пример</strong>"',statusCode='ACTIVE')
        with self.assertRaises(ValueError):
            e.listing(url, dict(content=[row],totalElements=2), 'пример')
        self.assertFalse(e.listing(url,dict(content=[row,dict(row,id=10)],totalElements=2),'пример'))
        page=dict(content=[row],totalElements=1)
        hit,=e.listing(url,page,'пример')
        self.assertTrue(ext.same_issuer('ПАО «Пример»', page, hit))
        self.assertFalse(ext.same_issuer('ООО «Пример»', page, hit))

    def test_regulator_search_form_only_is_not_a_completed_query(self):
        with self.assertRaises(ValueError):
            e.listing('https://rpn.gov.ru/search/',e.Page('Поиск по сайту. Поиск по запросу: Искать'), 'пример')

class RegistryPagesTest(unittest.TestCase):
    def test_second_page_can_disprove_unique_match(self):
        job = dict(tool_ref='https://bo.nalog.gov.ru/advanced-search/organizations/search?size=1',
                   searched_at='2026-12-28T00:00:00Z')
        row = dict(id=1, shortName='ПАО «Пример»', statusCode='ACTIVE')
        first = dict(content=[row], totalElements=2, totalPages=2, number=0, size=1)
        second = dict(first, number=1, content=[dict(row, id=2)])
        with patch.object(e, 'read_public', return_value=(second, 'later', None)):
            full = e.complete_issuer_search(job, first)
        self.assertEqual(len(full['content']), 2)
        self.assertEqual(len(job['result_pages']), 2)
        self.assertEqual(e.listing(job['tool_ref'], full, 'пример'), [])
        for bad in [dict(second, totalElements=3), dict(second, content=[row]), first]:
            with patch.object(e, 'read_public', return_value=(bad, 'later', None)), self.assertRaises(ValueError):
                e.complete_issuer_search(job, first)

    def test_issuer_terms_never_relax_card_matching(self):
        company = 'первая нефтяная компания'
        self.assertEqual(e.issuer_terms(company), 'первая нефтяная')
        self.assertEqual(e.issuer_terms('первая компания'), 'первая компания')
        row = dict(id=1, shortName='ПАО «Первая нефтяная»', statusCode='ACTIVE')
        self.assertEqual(e.listing('https://bo.nalog.gov.ru/advanced-search/organizations/search',
                                   dict(content=[row], totalElements=1), company), [])

    def test_certificate_links_preserve_encoding_and_escape_spaces(self):
        path = '/files/rspp.ru/Отчёт 2024%20г.pdf'
        _, certs = ext.register(directory(path), 'пример', {2024})
        url = certs[0][2]
        self.assertTrue(url.isascii())
        self.assertNotIn(' ', url)
        self.assertNotIn('%2520', url)

    def test_mixed_name_uses_distinctive_token_and_full_card(self):
        issuer = 'эл5 энерго'
        self.assertEqual(e.issuer_terms(issuer), 'эл5')
        self.assertEqual(e.issuer_terms('восток 2024'), 'восток 2024')
        url = 'https://bo.nalog.gov.ru/advanced-search/organizations/search?query=test'
        other = dict(id=1, shortName='ООО «ЭЛ5 Финанс»', statusCode='ACTIVE')
        exact = dict(id=2, shortName='ПАО «<strong>ЭЛ5</strong>-Энерго»', statusCode='ACTIVE')
        self.assertEqual(e.listing(url, dict(content=[other], totalElements=1), issuer), [])
        self.assertEqual(e.listing(url, dict(content=[other, exact], totalElements=2), issuer),
                         ['https://bo.nalog.gov.ru/nbo/organizations/2'])
