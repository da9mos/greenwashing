"""The review must address exactly the local documents the reviewer saw."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import flow_prepared as prepared


class PreparedTest(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name).resolve()
        self.job = self.home / ('b' * 32)
        self.job.mkdir()
        self.src = self.home / ('a' * 32)
        (self.src / 'pdf').mkdir(parents=True)
        self.review = self.src / 'session.json'
        self.review.write_text('{}')
        self.pdf = self.src / 'pdf' / 'CT-2025-ГО.pdf'
        self.pdf.write_bytes(b'%PDF-local')
        url = 'https://example.org/ct.pdf'
        entry = dict(company='Восток', company_id='CT', report_id=self.pdf.stem,
                     year=2025, report_type='ГО', physical_pages=1, pdf_source_url=url,
                     pdf_source_sha256=hashlib.sha256(self.pdf.read_bytes()).hexdigest())
        (self.src / 'reports.json').write_text(json.dumps([entry]))
        self.state = dict(status='prepared', query='Восток', omissions=['пропуск'],
                          reports=[dict(year=2025, type='ГО', title='ГО', url=url)],
                          input_signature=prepared.signature(self.src,'Восток',False,[]))
        self.save()

    def save(self):
        (self.src / 'state.json').write_text(json.dumps(self.state))

    def restore(self, name='Восток', registered=False, extra=()):
        with patch.object(prepared.discovery, '_target') as target:
            result = prepared.restore(self.review, self.job, name, registered, extra)
            if result is not None:
                target.assert_called_once_with('https://example.org/ct.pdf')
            return result

    def test_reuse_preserves_omissions_and_source(self):
        files, gaps = self.restore()
        self.assertEqual(gaps, ['пропуск'])
        dest = Path(files[0]['path'])
        self.assertEqual(dest.read_bytes(), self.pdf.read_bytes())
        self.assertFalse(dest.samefile(self.pdf))

    def test_changed_inputs_rejected(self):
        for args in [('Запад',), ('Восток', True), ('Восток', False, ['https://example.org/2.pdf'])]:
            with self.assertRaises(prepared.RunError):
                self.restore(*args)
        (self.src / 'reports.json').write_text('[]')
        with self.assertRaises(prepared.RunError):
            self.restore()

    def test_different_bytes_rejected(self):
        self.pdf.write_bytes(b'%PDF-changed')
        with self.assertRaises(prepared.RunError):
            self.restore()

    def test_missing_card_rejected(self):
        self.state['reports'] = []
        self.save()
        with self.assertRaises(prepared.RunError):
            self.restore()

    def test_old_and_standalone_reviews_discover_again(self):
        del self.state['input_signature']
        self.save()
        self.assertIsNone(self.restore())
        self.review = self.home / 'session.json'
        self.assertIsNone(self.restore())
