import unittest

from iteration3_acceptance import CLASSES, PILOT_COMPANIES, cohen_kappa, evaluate


PROTOCOL = {
    "annotators": [
        {"annotator_id": "a", "name": "Reviewer A", "labels_ref": "labels-a.json"},
        {"annotator_id": "b", "name": "Reviewer B", "labels_ref": "labels-b.json"},
    ],
    "sample_ref": "sample.json",
    "codebook_ref": "codebook.md",
    "prediction_ref": "predictions.json",
    "adjudication_ref": "adjudication.json",
    "independent": True,
    "blinded_to_each_other_and_model": True,
}
EVIDENCE = [{"source": "fixture/record.json", "locator": "record 4"}]
REGISTRY = {f"{company}-2024-ОУР": (company, 100) for company in PILOT_COMPANIES}


def claim(number, company_id="NORN"):
    return {
        "claim_id": f"{company_id}-{number}",
        "company_id": company_id,
        "report_id": f"{company_id}-2024-ОУР",
        "page": 10,
        "quote": f"Synthetic fixture {number}",
    }


def gold_row(item, label):
    return {
        **item,
        "annotations": [{"annotator_id": reviewer, "label": label} for reviewer in ("a", "b")],
        "gold_label": label,
        "gold_reason": "Fixture adjudication.",
        "evidence": EVIDENCE,
    }


def prediction(item, label):
    return {"claim_id": item["claim_id"], "label": label, "reason": "Fixture reasoning.", "evidence": EVIDENCE}


class Iteration3AcceptanceTests(unittest.TestCase):
    def test_legacy_uncertainty_is_not_a_class_or_a_finished_search_if_blocked(self):
        rows = [gold_row(claim(i), label) for i, label in enumerate(CLASSES)]
        preds = [prediction(rows[i], value) for i, value in enumerate(
            ['insufficient_evidence', 'not_verifiable', 'not_verifiable'])]
        preds[-1]['research_status'] = 'blocked'
        report = evaluate({'annotation_protocol': PROTOCOL, 'gold': rows, 'predictions': preds}, REGISTRY)
        self.assertEqual(report['gold_prediction_counts'], {'insufficient_evidence': 2, 'not_researched': 1})
        self.assertEqual(preds[1]['label'], 'not_verifiable')

    def test_empty_submission_does_not_create_coverage_or_metrics(self):
        report = evaluate({}, REGISTRY)
        self.assertEqual(report["common_gold_rows"], 0)
        self.assertIsNone(report["cohen_kappa"])
        self.assertIsNone(report["strict_all_gold"]["macro_f1"])
        self.assertEqual(report["pilot"]["companies_ready"], 0)
        self.assertFalse(report["pilot_structurally_ready"])

    def test_kappa_uses_preadjudication_labels_and_common_pairs(self):
        rows = [gold_row(claim(number), label) for number, label in enumerate(CLASSES)]
        rows[0]["annotations"][1]["label"] = "declarative"
        rows[0]["adjudicator_id"] = "c"
        rows[1]["annotations"].reverse()
        report = evaluate({"annotation_protocol": PROTOCOL, "gold": rows}, REGISTRY)
        self.assertAlmostEqual(report["cohen_kappa"], 0.5)
        self.assertEqual(report["pre_adjudication_disagreements"], 1)
        self.assertIsNone(cohen_kappa(["supported"] * 2, ["supported"] * 2))
        with self.assertRaisesRegex(ValueError, "adjudicator_id"):
            del rows[0]["adjudicator_id"]
            evaluate({"gold": rows}, REGISTRY)

    def test_abstention_and_missing_count_against_recall(self):
        labels = ["supported", "declarative", "contradicted", "contradicted", "contradicted"]
        rows = [gold_row(claim(number), label) for number, label in enumerate(labels)]
        preds = [prediction(rows[i], label) for i, label in enumerate(
            ["supported", "declarative", "contradicted", "insufficient_evidence"])]
        report = evaluate({"annotation_protocol": PROTOCOL, "gold": rows, "predictions": preds}, REGISTRY)
        self.assertEqual(report["gold_prediction_counts"]["missing"], 1)
        self.assertEqual(report["gold_prediction_counts"]["insufficient_evidence"], 1)
        self.assertAlmostEqual(report["gold_prediction_coverage"], 3 / 5)
        strict = report["strict_all_gold"]
        self.assertAlmostEqual(strict["macro_f1"], 5 / 6)
        self.assertEqual(strict["by_class"]["contradicted"]["precision"], 1)
        self.assertAlmostEqual(strict["by_class"]["contradicted"]["recall"], 1 / 3)
        self.assertEqual(report["categorical_only_diagnostic"]["macro_f1"], 1)
        self.assertFalse(report["provisional_metrics_ready"])

    def test_false_positive_and_undefined_precision(self):
        rows = [gold_row(claim(number), label) for number, label in enumerate(CLASSES)]
        preds = [prediction(row, "contradicted") for row in rows]
        result = evaluate({"gold": rows, "predictions": preds}, REGISTRY)["strict_all_gold"]["by_class"]
        self.assertAlmostEqual(result["contradicted"]["precision"], 1 / 3)
        self.assertEqual(result["contradicted"]["fp"], 2)
        self.assertIsNone(result["supported"]["precision"])

    def test_final_metrics_require_thresholds_and_sample_size(self):
        rows = [gold_row(claim(i), CLASSES[i % 3]) for i in range(150)]
        preds = [prediction(row, row["gold_label"]) for row in rows]
        binary = {"gold": rows, "predictions": preds, "annotation_protocol": PROTOCOL}
        self.assertTrue(evaluate(binary, REGISTRY)["final_tz_metrics_gate_passed"])
        self.assertFalse(evaluate({**binary, "gold": rows[:-1], "predictions": preds[:-1]},
                                  REGISTRY)["final_tz_metrics_gate_passed"])
        for i, row in enumerate(preds):
            if i % 3 == 2:
                row["label"] = "abstain"
        self.assertFalse(evaluate(binary, REGISTRY)["final_tz_metrics_gate_passed"])

    def test_nine_company_pilot_and_open_result(self):
        claims = [claim(i, company) for i, company in enumerate(PILOT_COMPANIES)]
        companies = [
            {"company_id": company, "inventory_ref": "inventory.json", "run_log_ref": "run.json",
             "index_ref": "index.json"}
            for company in PILOT_COMPANIES
        ]
        rows = [gold_row(claims[i], label) for i, label in enumerate(CLASSES)]
        preds = [prediction(item, CLASSES[i % 3]) for i, item in enumerate(claims)]
        open_claim = claim(99)
        claims.append(open_claim)
        preds.append(prediction(open_claim, "insufficient_evidence"))
        pilot = {"claims": claims, "companies": companies, "case": {
            "claim_id": claims[2]["claim_id"], "explanation": "Fixture case.", "review_ref": "review.json"
        }}
        submission = {"gold": rows, "predictions": preds, "annotation_protocol": PROTOCOL, "pilot": pilot}
        report = evaluate(submission, REGISTRY)
        self.assertTrue(report["pilot_structurally_ready"])
        self.assertEqual(report["pilot"]["companies"]["NORN"]["categorical"], 1)
        self.assertEqual(report["pilot"]["companies"]["NORN"]["researched_open"], 1)
        self.assertFalse(report["final_tz_metrics_gate_passed"])
        preds[-1]["label"] = "not_researched"
        report = evaluate(submission, REGISTRY)
        self.assertFalse(report["pilot_structurally_ready"])
        self.assertEqual(report["pilot"]["companies_ready"], 8)

    def test_invalid_claim_links_and_mismatched_reviewers(self):
        row = gold_row(claim(1), "supported")
        for document, message in (
            ({"gold": [row, row]}, "duplicate claim_id"),
            ({"gold": [{**row, "page": 101}]}, "does not match"),
            ({"gold": [row], "pilot": {"claims": [{**claim(1), "quote": "Changed."}]}}, "provenance differs"),
            ({"predictions": [prediction(claim(2), "abstain")]}, "unknown claim_id"),
            ({"gold": [row], "predictions": [{**prediction(row, "supported"), "evidence": []}]},
             "at least one source"),
            ({"annotation_protocol": PROTOCOL, "gold": [{**row, "annotations": [
                {"annotator_id": "a", "label": "supported"}, {"annotator_id": "c", "label": "supported"}
            ]}]}, "pair differs"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                evaluate(document, REGISTRY)


if __name__ == "__main__":
    unittest.main()
