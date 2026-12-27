"""Only synthetic labels. Exercise the same CLI that reads two independent returns."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import human_acceptance as h


class HumanAcceptanceTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ids = [r['claim_id'] for r in h.read_csv(h.HERE/'Вход_150_слепая_разметка.csv')]
        for person in (1, 2):
            self.write(str(person), ['claim_id', *(f'human{person}_{k}' for k in ('label','reason','rule_code'))],
                       [[key, h.CLASSES[(i + (person == 2 and i == 0)) % 3], 'test', 'R1']
                        for i,key in enumerate(self.ids)])
        self.write('predictions', h.PREDICTION_FIELDS,
                   [[key, h.LABELS[i % 3], 'test', f'test/{i}', 'same'] for i,key in enumerate(self.ids)])

    def write(self, filename, fields, rows):
        with (self.root/filename).open('w', newline='', encoding='utf8') as fp:
            writer = csv.writer(fp, delimiter=';')
            writer.writerow(fields)
            writer.writerows(rows)

    def evaluate(self, dest, *extra):
        with patch('sys.argv', ['human_acceptance', str(self.root/'1'), str(self.root/'2'),
                                '--out', str(self.root/dest), *map(str, extra)]):
            h.main()
        return json.loads((self.root/dest/'human_agreement.json').read_text())

    def test_dispute_must_be_resolved_before_scoring(self):
        first = self.evaluate('pending')
        self.assertTrue(first['kappa_threshold_passed'])
        self.assertEqual(first['pending_disputes'],1)
        self.assertFalse(first['ready_for_scoring'])
        with self.assertRaises(ValueError):
            self.evaluate('blocked', '--predictions', self.root/'predictions')
        rows = h.read_csv(self.root/'pending/human_arbitration.csv')
        rows[0].update(final_label=h.CLASSES[0], final_reason='test', reviewer='reviewer', reviewed_at='2026-12-28')
        self.write('final',rows[0], [r.values() for r in rows])
        result = self.evaluate('complete','--arbitration',self.root/'final','--predictions',self.root/'predictions')
        self.assertEqual(result['kappa'],first['kappa'])
        self.assertEqual(result['classification']['macro_f1'],1)
        self.assertEqual(result['classification']['by_class']['contradicted']['support'],50)
        rows[0]['human1_label']=h.CLASSES[2]
        self.write('edited',rows[0], [r.values() for r in rows])
        with self.assertRaises(ValueError):
            self.evaluate('bad','--arbitration',self.root/'edited')

    def test_single_or_missing_answer_does_not_count(self):
        self.assertFalse(h.resolve(['a'],{'a':(h.CLASSES[1],'test','R1')},{'a':('','','')},{}))
        rows=h.read_csv(self.root/'1')
        self.write('1',rows[0],[r.values() for r in rows[:-1]])
        with self.assertRaises(ValueError):
            self.evaluate('bad')
