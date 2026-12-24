"""Unit tests for iteration3_scorecard.py."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import iteration3_scorecard as sc  # noqa: E402


def _write_csv(path: Path, header: list[str], rows: list[list[str]]) -> Path:
    lines = [";".join(header)]
    for row in rows:
        lines.append(";".join(row))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return path


class Iteration3ScorecardTests(unittest.TestCase):
    def test_load_assurance_and_ratings_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            assurance_path = _write_csv(
                tmp_dir / "assurance.csv",
                [
                    "company_id",
                    "report_id",
                    "year",
                    "assurance_type",
                    "scope",
                    "assurer",
                    "status",
                    "source_url",
                    "locator",
                    "note",
                ],
                [
                    [
                        "CHMF",
                        "CHMF-2024-OUR",
                        "2024",
                        "professional",
                        "GHG",
                        "TSRT",
                        "yes",
                        "https://example.org/chmf-2024",
                        "p102",
                        "Limited assurance",
                    ],
                    [
                        "CHMF",
                        "CHMF-2025-OUR",
                        "2025",
                        "professional",
                        "GHG",
                        "",
                        "no",
                        "https://example.org/chmf-2025",
                        "p10",
                        "No assurance statement",
                    ],
                ],
            )
            ratings_path = _write_csv(
                tmp_dir / "ratings.csv",
                ["company_id", "year", "agency", "rating_raw", "ordinal_rank", "source_url"],
                [
                    ["CHMF", "2023", "AKRA", "AA", "5", "https://example.org/akra-2023"],
                    ["CHMF", "2024", "AKRA", "A", "4", "https://example.org/akra-2024"],
                ],
            )

            assurance_rows = sc.load_assurance(assurance_path)
            rating_rows = sc.load_ratings(ratings_path)

            self.assertEqual(len(assurance_rows), 2)
            self.assertEqual(assurance_rows[0]["year"], 2024)
            self.assertEqual(assurance_rows[1]["status"], "no")

            self.assertEqual(len(rating_rows), 2)
            self.assertEqual(rating_rows[0]["ordinal_rank"], 5)
            self.assertEqual(rating_rows[1]["agency"], "AKRA")

    def test_evaluate_assurance_trend_regress_split_and_open(self):
        records = [
            {"year": 2023, "assurance_type": "professional", "status": "yes"},
            {"year": 2024, "assurance_type": "professional", "status": "yes"},
            {"year": 2025, "assurance_type": "professional", "status": "no"},
            {"year": 2023, "assurance_type": "public", "status": "no"},
            {"year": 2024, "assurance_type": "public", "status": "yes"},
            {"year": 2025, "assurance_type": "public", "status": "yes"},
        ]
        trend = sc.evaluate_assurance_trend(records)

        prof = trend["professional"]
        self.assertTrue(prof["regress"])
        self.assertFalse(prof["improved"])
        self.assertEqual(prof["signal"], "-")
        self.assertEqual(prof["by_year"], {2023: "yes", 2024: "yes", 2025: "no"})

        pub = trend["public"]
        self.assertFalse(pub["regress"])
        self.assertTrue(pub["improved"])
        self.assertEqual(pub["signal"], "+")
        self.assertEqual(pub["by_year"], {2023: "no", 2024: "yes", 2025: "yes"})

        empty_trend = sc.evaluate_assurance_trend(
            [{"year": 2024, "assurance_type": "professional", "status": "unknown"}]
        )
        self.assertEqual(empty_trend["professional"]["signal"], "open")
        self.assertEqual(empty_trend["public"]["signal"], "open")
        self.assertEqual(empty_trend["overall_signal"], "open")

    def test_evaluate_rating_trend_regress_and_no_cross_agency_mixing(self):
        records = [
            {"company_id": "LKOH", "year": 2023, "agency": "AKRA", "rating_raw": "AA", "ordinal_rank": 5},
            {"company_id": "LKOH", "year": 2024, "agency": "AKRA", "rating_raw": "A", "ordinal_rank": 4},
            {"company_id": "LKOH", "year": 2025, "agency": "AKRA", "rating_raw": "B", "ordinal_rank": 1},
        ]
        trend = sc.evaluate_rating_trend(records)
        akra = trend["agencies"]["AKRA"]
        self.assertEqual(akra["status"], "regress")
        self.assertEqual(akra["delta"], -4)
        self.assertEqual(len(akra["transitions"]), 2)
        self.assertEqual(akra["transitions"][0]["direction"], "regress")
        self.assertEqual(trend["external_rating_signal"], "regress")

        # Two different agencies with 1 point each must never be mixed into a cross-agency delta.
        cross_agency = [
            {"company_id": "GAZP", "year": 2023, "agency": "AKRA", "rating_raw": "AA", "ordinal_rank": 5},
            {"company_id": "GAZP", "year": 2025, "agency": "Expert RA", "rating_raw": "B", "ordinal_rank": 1},
        ]
        cross_trend = sc.evaluate_rating_trend(cross_agency)
        self.assertEqual(cross_trend["agencies"]["AKRA"]["status"], "open")
        self.assertEqual(cross_trend["agencies"]["Expert RA"]["status"], "open")
        self.assertEqual(cross_trend["external_rating_signal"], "open")

    def test_evaluate_rating_trend_upgrade_stable_and_conflict(self):
        mixed = [
            {"year": 2023, "agency": "AKRA", "rating_raw": "AA", "ordinal_rank": 5},
            {"year": 2025, "agency": "AKRA", "rating_raw": "A", "ordinal_rank": 4},
            {"year": 2023, "agency": "Expert RA", "rating_raw": "BB", "ordinal_rank": 2},
            {"year": 2025, "agency": "Expert RA", "rating_raw": "A", "ordinal_rank": 4},
        ]
        mixed_trend = sc.evaluate_rating_trend(mixed)
        self.assertEqual(mixed_trend["agencies"]["AKRA"]["status"], "regress")
        self.assertEqual(mixed_trend["agencies"]["Expert RA"]["status"], "upgrade")
        self.assertTrue(mixed_trend["conflicting_agencies"])
        self.assertEqual(mixed_trend["external_rating_signal"], "open")

        stable = [
            {"year": 2023, "agency": "AKRA", "rating_raw": "A", "ordinal_rank": 4},
            {"year": 2024, "agency": "AKRA", "rating_raw": "A", "ordinal_rank": 4},
        ]
        self.assertEqual(sc.evaluate_rating_trend(stable)["external_rating_signal"], "stable")

    def test_compute_company_scorecard_no_rating_leakage(self):
        predictions = [
            {"company_id": "CHMF", "claim_id": "C1", "label": "supported"},
            {"company_id": "CHMF", "claim_id": "C2", "label": "supported"},
            {"company_id": "CHMF", "claim_id": "C3", "label": "contradicted"},
            {"company_id": "CHMF", "claim_id": "C4", "label": "declarative"},
            {"company_id": "CHMF", "claim_id": "C5", "label": "insufficient_evidence"},
        ]
        dynamics = [
            {"company_id": "CHMF", "claim_id": "C1", "status": "achieved"},
            {"company_id": "CHMF", "claim_id": "C3", "status": "missed"},
            {"company_id": "CHMF", "claim_id": "C6", "status": "not_due"},
        ]
        external_facts = [
            {
                "fact_id": "F1",
                "company_id": "CHMF",
                "event_date": "2024-06-10",
                "source_type": "regulator",
                "locator": "order-101",
            },
            {
                "fact_id": "F2",
                "company_id": "CHMF",
                "event_date": "2024-07-01",
                "source_type": "court",
                "locator": "case-202",
            },
        ]
        assurance = [
            {"company_id": "CHMF", "year": 2024, "assurance_type": "professional", "status": "no"},
            {"company_id": "CHMF", "year": 2024, "assurance_type": "public", "status": "yes"},
        ]
        ratings_bad = [
            {"company_id": "CHMF", "year": 2023, "agency": "AKRA", "rating_raw": "AA", "ordinal_rank": 5},
            {"company_id": "CHMF", "year": 2025, "agency": "AKRA", "rating_raw": "B", "ordinal_rank": 1},
        ]
        ratings_good = [
            {"company_id": "CHMF", "year": 2023, "agency": "AKRA", "rating_raw": "B", "ordinal_rank": 1},
            {"company_id": "CHMF", "year": 2025, "agency": "AKRA", "rating_raw": "AA", "ordinal_rank": 5},
        ]

        card_bad = sc.compute_company_scorecard(
            "CHMF",
            predictions=predictions,
            dynamics_rows=dynamics,
            external_facts=external_facts,
            assurance_rows=assurance,
            rating_rows=ratings_bad,
        )
        card_good = sc.compute_company_scorecard(
            "CHMF",
            predictions=predictions,
            dynamics_rows=dynamics,
            external_facts=external_facts,
            assurance_rows=assurance,
            rating_rows=ratings_good,
        )
        card_none = sc.compute_company_scorecard(
            "CHMF",
            predictions=predictions,
            dynamics_rows=dynamics,
            external_facts=external_facts,
            assurance_rows=assurance,
            rating_rows=None,
        )

        self.assertEqual(card_bad["status"], "ok")
        self.assertIsNotNone(card_bad["index_score"])
        self.assertEqual(card_bad["index_score"], card_good["index_score"])
        self.assertEqual(card_bad["index_score"], card_none["index_score"])
        self.assertEqual(card_bad["components"], card_good["components"])

        self.assertEqual(card_bad["external_validation"]["external_rating_signal"], "regress")
        self.assertEqual(card_good["external_validation"]["external_rating_signal"], "upgrade")
        self.assertFalse(card_bad["external_validation"]["included_in_index"])

        # Check individual component values:
        # contradiction: 1 / 3, declaration: 1 / 5, missed_goals: 1 / 2, external: 2 / 5, assurance: 0.5
        expected = ((1 / 3) + (1 / 5) + (1 / 2) + (2 / 5) + 0.5) / 5.0
        self.assertAlmostEqual(card_bad["index_score"], expected, places=9)

    def test_compute_company_scorecard_sufficiency_and_deduplication(self):
        # Insufficient verified claims (< 3).
        low_coverage = sc.compute_company_scorecard(
            "RUAL",
            predictions=[
                {"claim_id": "R1", "label": "supported"},
                {"claim_id": "R2", "label": "contradicted"},
                {"claim_id": "R3", "label": "declarative"},
            ],
            dynamics_rows=[{"claim_id": "R1", "status": "achieved"}],
            external_facts=[],
            assurance_rows=[{"year": 2024, "assurance_type": "professional", "status": "yes"}],
        )
        self.assertEqual(low_coverage["status"], "insufficient_data")
        self.assertIsNone(low_coverage["index_score"])
        self.assertEqual(low_coverage["verified_claims"], 2)

        # Fewer than 3 components available.
        few_components = sc.compute_company_scorecard(
            "RUAL",
            predictions=[
                {"claim_id": "R1", "label": "supported"},
                {"claim_id": "R2", "label": "supported"},
                {"claim_id": "R3", "label": "supported"},
            ],
        )
        self.assertEqual(few_components["status"], "insufficient_data")
        self.assertIsNone(few_components["index_score"])
        self.assertEqual(few_components["available_components"], 2)

        # Deduplication of external facts + exclusion of company_report.
        facts = {
            "F1": {
                "fact_id": "F1",
                "company_id": "RUAL",
                "event_date": "2024-05-01",
                "source_type": "media",
                "locator": "news-77",
            },
            "F2": {
                "fact_id": "F2",
                "company_id": "RUAL",
                "event_date": "2024-05-01",
                "source_type": "media",
                "locator": "news-77",
            },
            "F3": {
                "fact_id": "F3",
                "company_id": "RUAL",
                "event_date": "2024-08-12",
                "source_type": "court",
                "locator": "case-88",
            },
            "F4": {
                "fact_id": "F4",
                "company_id": "RUAL",
                "event_date": "2024-09-01",
                "source_type": "company_report",
                "locator": "p15",
            },
        }
        dedup_card = sc.compute_company_scorecard(
            "RUAL",
            predictions=[
                {"claim_id": "R1", "label": "supported"},
                {"claim_id": "R2", "label": "supported"},
                {"claim_id": "R3", "label": "supported"},
            ],
            external_facts=facts,
            assurance_rows=[
                {"year": 2023, "assurance_type": "professional", "status": "yes"},
                {"year": 2024, "assurance_type": "professional", "status": "no"},
            ],
        )
        ext = dedup_card["components"]["external_facts_pressure"]
        self.assertEqual(ext["numerator"], 2)
        self.assertEqual(ext["raw_count"], 3)
        self.assertEqual(ext["self_reported_count"], 1)
        self.assertEqual(ext["duplicates_removed"], 1)
        self.assertAlmostEqual(ext["value"], 2 / 5.0)
        self.assertEqual(dedup_card["components"]["disclosure_and_assurance_flag"]["value"], 1.0)
        self.assertEqual(dedup_card["status"], "ok")

    def test_spearman_and_kendall_correlations(self):
        # Perfect negative correlation (higher risk index -> lower ESG rating rank).
        risk = [0.1, 0.3, 0.6, 0.9]
        rank_desc = [5, 4, 2, 1]
        self.assertAlmostEqual(sc.spearman_rank_correlation(risk, rank_desc), -1.0, places=9)
        self.assertAlmostEqual(sc.kendall_tau_b(risk, rank_desc), -1.0, places=9)

        # Perfect positive correlation.
        rank_asc = [1, 2, 4, 5]
        self.assertAlmostEqual(sc.spearman_rank_correlation(risk, rank_asc), 1.0, places=9)
        self.assertAlmostEqual(sc.kendall_tau_b(risk, rank_asc), 1.0, places=9)

        # Ties handled consistently.
        tied_x = [0.2, 0.2, 0.5, 0.8]
        tied_y = [4, 4, 3, 1]
        self.assertAlmostEqual(sc.spearman_rank_correlation(tied_x, tied_y), -1.0, places=9)
        self.assertAlmostEqual(sc.kendall_tau_b(tied_x, tied_y), -1.0, places=9)

        # Fewer than 3 pairs or zero variance -> None.
        self.assertIsNone(sc.spearman_rank_correlation([0.1, 0.2], [5, 4]))
        self.assertIsNone(sc.kendall_tau_b([0.1, 0.2], [5, 4]))
        self.assertIsNone(sc.spearman_rank_correlation([0.5, 0.5, 0.5], [1, 2, 3]))
        self.assertIsNone(sc.kendall_tau_b([0.1, 0.2, 0.3], [4, 4, 4]))

        # Agency-scoped validation helper.
        cards = [
            {"company_id": "A", "index_score": 0.1},
            {"company_id": "B", "index_score": 0.4},
            {"company_id": "C", "index_score": 0.8},
        ]
        ratings = [
            {"company_id": "A", "year": 2025, "agency": "AKRA", "rating_raw": "AA", "ordinal_rank": 5},
            {"company_id": "B", "year": 2025, "agency": "AKRA", "rating_raw": "A", "ordinal_rank": 4},
            {"company_id": "C", "year": 2025, "agency": "AKRA", "rating_raw": "B", "ordinal_rank": 1},
            {"company_id": "A", "year": 2025, "agency": "Expert RA", "rating_raw": "B", "ordinal_rank": 1},
        ]
        val = sc.validate_index_against_ratings(cards, ratings, agency="AKRA", year=2025)
        self.assertEqual(val["n"], 3)
        self.assertAlmostEqual(val["spearman"], -1.0, places=9)
        self.assertAlmostEqual(val["kendall_tau_b"], -1.0, places=9)

    def test_variant_e_expert_weights_and_sqrt_scale_mode(self):
        # Verify Variant E (EXPERT_WEIGHTS + sqrt headcount scaling) on GAZP-like and SIBR-like profiles.
        predictions = [
            {"company_id": "GAZP", "claim_id": f"G{i}", "label": "supported"} for i in range(24)
        ] + [
            {"company_id": "GAZP", "claim_id": f"D{i}", "label": "declarative"} for i in range(15)
        ]
        dynamics = [
            {"company_id": "GAZP", "claim_id": "G1", "status": "achieved"},
        ]
        external_facts = [
            {"fact_id": f"F{i}", "company_id": "GAZP", "event_date": f"2024-0{i}-01", "source_type": "regulator", "locator": f"doc-{i}"}
            for i in range(1, 5)
        ]
        assurance = [
            {"company_id": "GAZP", "year": 2023, "assurance_type": "professional", "status": "yes"},
            {"company_id": "GAZP", "year": 2024, "assurance_type": "professional", "status": "yes"},
            {"company_id": "GAZP", "year": 2025, "assurance_type": "professional", "status": "yes"},
        ]

        card_e = sc.compute_company_scorecard(
            "GAZP",
            predictions=predictions,
            dynamics_rows=dynamics,
            external_facts=external_facts,
            assurance_rows=assurance,
            weights=sc.EXPERT_WEIGHTS,
            headcount=499833,
            reference_headcount=68592,
            scale_mode="sqrt",
        )
        self.assertEqual(card_e["status"], "ok")
        self.assertEqual(card_e["scale_mode"], "sqrt")
        c4_sqrt = card_e["components"]["external_facts_pressure"]["value"]
        self.assertAlmostEqual(c4_sqrt, (4 / 5.0) * (68592 / 499833) ** 0.5, places=6)
        expected_e = 0.10 * (15 / 39.0) + 0.15 * c4_sqrt
        self.assertAlmostEqual(card_e["index_score"], expected_e, places=6)

        # Linear mode gives a much sharper reduction on the same giant company.
        card_d = sc.compute_company_scorecard(
            "GAZP",
            predictions=predictions,
            dynamics_rows=dynamics,
            external_facts=external_facts,
            assurance_rows=assurance,
            weights=sc.EXPERT_WEIGHTS,
            headcount=499833,
            reference_headcount=68592,
            scale_mode="linear",
        )
        self.assertLess(card_d["components"]["external_facts_pressure"]["value"], c4_sqrt)
        self.assertLess(card_d["index_score"], card_e["index_score"])


if __name__ == "__main__":
    unittest.main()

