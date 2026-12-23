"""Audit an iteration 3 submission from saved data, without model or network calls."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path

from iteration3_scope import PILOT_COMPANIES

CLASSES = ("supported", "declarative", "contradicted")
RESEARCHED_OPEN = ("partial", "insufficient_evidence", "not_due")
ABSTENTIONS = (*RESEARCHED_OPEN, "not_researched", "abstain")
DEFAULT_REGISTRY = Path(__file__).resolve().parents[1] / "00_Отчёты" / "Реестр_отчётов.csv"


def object_value(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"{field}: expected an object")
    return value


def array(value, field):
    if not isinstance(value, list):
        raise ValueError(f"{field}: expected an array")
    return value


def required_text(record, field):
    value = record.get(field)
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field}: expected nonempty text without surrounding whitespace")
    return value


def choice(record, field, options):
    value = required_text(record, field)
    if value not in options:
        raise ValueError(f"{field}: unexpected value {value!r}")
    return value


def by_id(rows, field, key="claim_id"):
    indexed = {}
    for row in array(rows, field):
        item = object_value(row, field)
        item_id = required_text(item, key)
        if item_id in indexed:
            raise ValueError(f"{field}: duplicate {key} {item_id}")
        indexed[item_id] = item
    return indexed


def validate_evidence(row):
    records = array(row.get("evidence"), "evidence")
    if not records:
        raise ValueError("evidence: at least one source with a locator is required")
    for record in records:
        source = object_value(record, "evidence")
        required_text(source, "source")
        required_text(source, "locator")


def validate_claim(claim, registry):
    claim_id = required_text(claim, "claim_id")
    report_id = required_text(claim, "report_id")
    company_id = required_text(claim, "company_id")
    quote = required_text(claim, "quote")
    page = claim.get("page")
    if type(page) is not int or page < 1:
        raise ValueError(f"{claim_id}: page must be a positive physical page number")
    if report_id not in registry:
        raise ValueError(f"{claim_id}: unregistered report {report_id}")
    owner, pages = registry[report_id]
    if owner != company_id or page > pages:
        raise ValueError(f"{claim_id}: company or page does not match the report registry")
    return company_id, report_id, page, quote


def validate_protocol(protocol):
    if protocol is None:
        return []
    protocol = object_value(protocol, "annotation_protocol")
    reviewers = by_id(protocol.get("annotators"), "annotators", "annotator_id")
    if len(reviewers) != 2:
        raise ValueError("annotation_protocol: expected two distinct human annotator IDs")
    names = {required_text(row, "name").casefold() for row in reviewers.values()}
    if len(names) != 2:
        raise ValueError("annotation_protocol: expected two distinct human annotator names")
    for row in reviewers.values():
        required_text(row, "labels_ref")
    for field in ("sample_ref", "codebook_ref", "prediction_ref", "adjudication_ref"):
        required_text(protocol, field)
    return list(reviewers)


def collect_gold(gold, registry, annotation_order):
    claims = {}
    annotations_a, annotations_b, reference = [], [], []
    order = annotation_order
    for claim_id, row in gold.items():
        claims[claim_id] = validate_claim(row, registry)
        annotations = by_id(row.get("annotations"), "annotations", "annotator_id")
        if len(annotations) != 2:
            raise ValueError(f"{claim_id}: expected two independent labels")
        order = order or list(annotations)
        if annotations.keys() != set(order):
            raise ValueError(f"{claim_id}: human annotator pair differs across the gold sample")
        first, second = [choice(annotations[key], "label", CLASSES) for key in order]
        gold_label = choice(row, "gold_label", CLASSES)
        if first != second or gold_label != first:
            required_text(row, "adjudicator_id")
        required_text(row, "gold_reason")
        validate_evidence(row)
        annotations_a.append(first)
        annotations_b.append(second)
        reference.append(gold_label)
    return claims, annotations_a, annotations_b, reference


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def cohen_kappa(first, second):
    if not first:
        return None
    n = len(first)
    counts_a, counts_b = Counter(first), Counter(second)
    expected_numerator = sum(counts_a[label] * counts_b[label] for label in CLASSES)
    observed_matches = sum(a == b for a, b in zip(first, second))
    return ratio(n * observed_matches - expected_numerator, n * n - expected_numerator)


def classification_metrics(reference, predictions):
    pairs = Counter(zip(reference, predictions))
    by_class = {}
    for label in CLASSES:
        tp = pairs[label, label]
        support = reference.count(label)
        predicted = predictions.count(label)
        by_class[label] = {
            "support": support,
            "predicted": predicted,
            "tp": tp,
            "fp": predicted - tp,
            "fn": support - tp,
            "precision": ratio(tp, predicted),
            "recall": ratio(tp, support),
            "f1": ratio(2 * tp, support + predicted) if support + predicted else 0.0,
        }
    return {
        "denominator": len(reference),
        "class_order": CLASSES,
        "macro_f1": sum(row["f1"] for row in by_class.values()) / len(CLASSES) if reference else None,
        "by_class": by_class,
    }


def collect_predictions(rows, claims):
    for claim_id, row in rows.items():
        if claim_id not in claims:
            raise ValueError(f"predictions: unknown claim_id {claim_id}")
        label = choice(row, "label", (*CLASSES, *ABSTENTIONS))
        required_text(row, "reason")
        if label in (*CLASSES, *RESEARCHED_OPEN):
            validate_evidence(row)


def pilot_readiness(pilot, claims, predictions):
    companies = by_id(pilot.get("companies", []), "pilot.companies", "company_id")
    metrics = {}
    for company_id in PILOT_COMPANIES:
        company = companies.get(company_id, {})
        claim_ids = sorted(claim_id for claim_id in claims if claims[claim_id][0] == company_id)
        statuses = {claim_id: predictions.get(claim_id, {}).get("label", "missing") for claim_id in claim_ids}
        counts = Counter(statuses.values())
        categorical = sum(counts[label] for label in CLASSES)
        open_researched = sum(counts[label] for label in RESEARCHED_OPEN)
        completed = categorical + open_researched
        refs = all(isinstance(company.get(key), str) and company[key].strip()
                   for key in ("inventory_ref", "run_log_ref", "index_ref"))
        metrics[company_id] = {
            "in_scope": len(claim_ids),
            "status_counts": dict(sorted(counts.items())),
            "workflow_completed": completed,
            "categorical": categorical,
            "researched_open": open_researched,
            "incomplete_claim_ids": [key for key, label in statuses.items()
                                     if label not in (*CLASSES, *RESEARCHED_OPEN)],
            "references_present": refs,
            "ready": bool(company and refs and categorical and completed == len(claim_ids)),
        }
    case = pilot.get("case")
    case_ready = False
    if case is not None:
        case = object_value(case, "pilot.case")
        claim_id = required_text(case, "claim_id")
        required_text(case, "explanation")
        required_text(case, "review_ref")
        if claim_id not in claims:
            raise ValueError(f"pilot.case: unknown pilot claim_id {claim_id}")
        case_ready = predictions.get(claim_id, {}).get("label") == "contradicted"
    return {
        "required_company_ids": PILOT_COMPANIES,
        "companies": metrics,
        "companies_ready": sum(row["ready"] for row in metrics.values()),
        "traceable_contradiction_case_present": case_ready,
    }


def evaluate(submission, registry):
    submission = object_value(submission, "submission")
    protocol = submission.get("annotation_protocol")
    order = validate_protocol(protocol)
    protocol_declared = bool(order and protocol.get("independent") is True
                             and protocol.get("blinded_to_each_other_and_model") is True)
    gold = by_id(submission.get("gold", []), "gold")
    claims, a, b, reference = collect_gold(gold, registry, order)
    pilot = object_value(submission.get("pilot", {}), "pilot")
    pilot_rows = by_id(pilot.get("claims", []), "pilot.claims")
    pilot_claims = {key: validate_claim(row, registry) for key, row in pilot_rows.items()}
    for key in claims.keys() & pilot_claims.keys():
        if claims[key] != pilot_claims[key]:
            raise ValueError(f"{key}: claim provenance differs between gold and pilot")
    predictions = by_id(submission.get("predictions", []), "predictions")
    for key, row in predictions.items():
        if row.get("research_status") in {"partial", "blocked", "not_researched", "pending_review", "returned"}:
            predictions[key] = {**row, "label": "not_researched"}
        elif row.get("label") == "not_verifiable":
            predictions[key] = {**row, "label": "insufficient_evidence"}
    collect_predictions(predictions, claims | pilot_claims)
    predicted_labels = [predictions.get(key, {}).get("label", "missing") for key in gold]
    compared = [(actual, predicted) for actual, predicted in zip(reference, predicted_labels)
                if predicted in CLASSES]
    kappa = cohen_kappa(a, b)
    strict = classification_metrics(reference, predicted_labels)
    compared_only = classification_metrics([actual for actual, _ in compared],
                                           [predicted for _, predicted in compared])
    all_classes_present = set(reference) == set(CLASSES)
    first_metrics = (protocol_declared and kappa is not None and all_classes_present and
                     bool(compared) and "missing" not in predicted_labels)
    pilot_report = pilot_readiness(pilot, pilot_claims, predictions)
    return {
        "audit_scope": "Structural checks of supplied records and declared provenance. "
                       "Human independence, cited evidence, completeness and index calculation need review.",
        "annotation_protocol_declared": protocol_declared,
        "common_gold_rows": len(gold),
        "pre_adjudication_disagreements": sum(first != second for first, second in zip(a, b)),
        "cohen_kappa": kappa,
        "gold_prediction_counts": dict(sorted(Counter(predicted_labels).items())),
        "gold_noncategorical_predictions": {key: label for key, label in zip(gold, predicted_labels)
                                            if label not in CLASSES},
        "gold_prediction_coverage": ratio(len(compared), len(gold)),
        "strict_all_gold": strict,
        "categorical_only_diagnostic": compared_only,
        "provisional_metrics_ready": first_metrics,
        "final_tz_metrics_gate_passed": (first_metrics and len(gold) >= 150 and kappa >= 0.6
                                         and strict["macro_f1"] >= 0.70),
        "pilot": pilot_report,
        "pilot_structurally_ready": (first_metrics and pilot_report["companies_ready"] == len(PILOT_COMPANIES)
                                     and pilot_report["traceable_contradiction_case_present"]),
    }


def no_duplicate_keys(pairs):
    record = {}
    for key, value in pairs:
        if key in record:
            raise ValueError(f"duplicate JSON key {key!r}")
        record[key] = value
    return record


def load_registry(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter=";"))
    reports = by_id(rows, "report registry", "report_id")
    return {key: (required_text(row, "company_id"), int(required_text(row, "physical_pages")))
            for key, row in reports.items()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("submission", type=Path)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    args = parser.parse_args(argv)
    try:
        raw = args.submission.read_bytes()
        submission = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=no_duplicate_keys)
        report = evaluate(submission, load_registry(args.registry))
        report["submission_sha256"] = sha256(raw).hexdigest()
        status = 0 if report["pilot_structurally_ready"] else 1
    except (OSError, ValueError, csv.Error) as error:
        report = {"error": str(error)}
        status = 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
