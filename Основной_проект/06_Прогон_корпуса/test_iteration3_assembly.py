"""Regression checks for the public 30-company release, no API or PDF downloads."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent / "Итерация_3" / "Полный_прогон_30_компаний"
SPEC = importlib.util.spec_from_file_location("iteration3_assembly", ROOT / "assemble.py")
assembly = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(assembly)


class AssemblyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.decisions = assembly.read_unique("Карта_решений.csv")
        cls.analysis = [r for r in cls.decisions.values() if r["included"] == "1"]
        cls.summary = assembly.read_csv(ROOT / "Сводка_30_компаний.csv")

    def test_rebuild_matches_every_release_file(self):
        write = assembly.write_csv
        with tempfile.TemporaryDirectory() as out:
            def compare(name, rows, fields=None):
                target = Path(out) / name
                write(target, rows, fields)
                self.assertEqual(target.read_bytes(), (ROOT / name).read_bytes(), name)
            with patch.object(assembly, "write_csv", side_effect=compare):
                assembly.main()

    def test_decisions_cover_registry(self):
        registry = assembly.read_json(assembly.REGISTRY / "Реестр.json")
        self.assertEqual(set(self.decisions), {r["id"] for r in registry})
        self.assertEqual((len(registry), len(self.analysis)), (1874, 1281))
        for row in self.decisions.values():
            if row["included"] == "0":
                self.assertTrue(row["reason"])
                self.assertFalse(row["tz_class"])
        self.assertEqual(self.decisions["TRNF-2023-ИО-d66b4c1e035df8"]["original_id"], "TRNF-2023-021")

    def test_release_dataset_has_sources_for_each_conclusion(self):
        self.assertEqual(len(self.analysis),1281)
        for row in self.analysis:
            self.assertTrue(row['company'] and row['quote'] and row['source_ref'])
            if row['raw_status'] in ('true','false'):
                self.assertTrue(row['supporting_fact'])
                self.assertEqual(urlsplit(row['evidence_url']).scheme,'https')
            else:
                self.assertFalse(row['supporting_fact'])

    def test_review_and_deduplication(self):
        self.assertEqual(sum(r["previous_class"] == "contradicted" for r in self.analysis), 21)
        self.assertFalse(any(r["previous_status"] == "partial" and r["tz_class"] == "contradicted"
                             for r in self.analysis))
        for cid in ("MAGN-2024-002", "MAGN-2024-007", "SIBR-2024-008", "TATN-2023-013"):
            self.assertEqual(self.decisions[cid]["tz_class"], "declarative")
        confirmed = [r for r in self.analysis if r["tz_class"] == "contradicted"]
        self.assertEqual(len({r["event_id"] for r in confirmed}), len(confirmed))
        self.assertEqual(sum(r["event_id"] == "URCH-G04" for r in confirmed), 1)

    def test_scope_and_footnote(self):
        for cid in ("URKA-2025-ОУР-986998b33803fd", "URKA-2024-ОУР-6aa1328a8a4d1b", "CHMF-2023-001"):
            self.assertEqual(self.decisions[cid]["raw_status"], "insufficient_evidence")
        employees = self.decisions["URKA-2025-ОУР-74df7a574d8f56"]
        self.assertEqual(employees["basis"], "assured_primary_report")
        self.assertIn("0,503.", employees["verified_quote"])
        self.assertTrue(employees["evidence_url"].endswith("#page=97"))
        for r in self.analysis:
            if r["basis"] == "assured_primary_report":
                self.assertEqual((r["kind"], r["quantitative"]), ("результат", "1"))

    def test_index_from_current_claims(self):
        self.assertEqual(len({r["company_id"] for r in self.summary}), 30)
        for row in self.summary:
            claims = [r for r in self.analysis if r["company_id"] == row["company_id"]]
            for label in ("supported", "contradicted", "declarative"):
                self.assertEqual(int(row[label]), sum(r["tz_class"] == label for r in claims))
            self.assertEqual(int(row["contradicted"]), int(row["missed_goals"]) + int(row["fact_conflicts"]))
            values = [row[k] for k in ("C1", "C2", "C3", "C4_observed", "C5")]
            used = [(float(v), w) for v, w in zip(values, (.3, .1, .3, .15, .15)) if v]
            self.assertEqual(len(used), int(row["component_count"]))
            if int(row["verified_claims"]) < 3 or len(used) < 3:
                self.assertTrue(row["reason"])
                self.assertFalse(row["index_e_observed"])
            else:
                score = sum(v * w for v, w in used) / sum(w for _, w in used)
                self.assertAlmostEqual(float(row["index_e_observed"]), score, places=8)

    def test_source_types_and_ratings(self):
        for row in assembly.read_csv(ROOT / "Внешние_события.csv"):
            self.assertTrue(row["event_date"] and row["date_precision"])
            self.assertTrue(urlsplit(row["source_url"]).hostname)
            self.assertNotIn(row["source_type"], ("", "external"))
        ratings = assembly.read_csv(ROOT / "Корреляции_30_компаний.csv")
        self.assertTrue({"RAEX", "АКРА", "Эксперт РА"}.issubset({r["series"] for r in ratings}))
        for row in ratings:
            if int(row["n"]) < 3:
                self.assertFalse(row["spearman"] or row["kendall_tau_b"])


if __name__ == "__main__":
    unittest.main()
