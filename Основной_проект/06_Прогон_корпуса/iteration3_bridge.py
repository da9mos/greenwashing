"""Hybrid bridge connecting local team evidence tables, pre-filtering, and TZ classification."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from functools import lru_cache
import importlib.util
import json
import re
from urllib.parse import urlsplit
from pathlib import Path
from typing import Any

VALID_LINK_RELATIONS = frozenset({"supports", "contradicts", "context"})
VALID_DYNAMICS_STATUSES = frozenset({"achieved", "missed", "open", "not_due"})
VERIFIABLE_BASES = frozenset({"indicator", "target", "practice", "incident", "assurance"})
REJECTED_FACT_STATUSES = frozenset({"rejected", "invalid", "not_confirmed", "false", "deleted"})

ACCEPTANCE_CLASSES = ("supported", "declarative", "contradicted")
ACCEPTANCE_RESEARCHED_OPEN = ("partial", "insufficient_evidence", "not_due")

RAW_VERDICT_MAP: dict[str, tuple[str, str]] = {
    "true": ("supported", "verified_true"),
    "false": ("contradicted", "verified_false"),
    "partial": ("partial", "open_partial"),
    "insufficient_evidence": ("insufficient_evidence", "open_insufficient_evidence"),
    "not_due": ("not_due", "open_not_due"),
    "not_researched": ("not_researched", "open_not_researched"),
}


def _clean(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _read_semicolon_csv(path: str | Path) -> tuple[list[str], list[dict[str, str]]]:
    csv_path = Path(path)
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=";")
        fieldnames = list(reader.fieldnames or [])
        rows: list[dict[str, str]] = []
        for raw_row in reader:
            cleaned = {k: _clean(v) for k, v in raw_row.items() if k is not None}
            if any(cleaned.values()):
                rows.append(cleaned)
    return fieldnames, rows


def load_external_facts(path: str | Path) -> dict[str, dict[str, str]]:
    """Load external_facts.csv (UTF-8 BOM, ';' delimiter) indexed by fact_id."""
    _, rows = _read_semicolon_csv(path)
    facts: dict[str, dict[str, str]] = {}
    for row in rows:
        fact_id = _clean(row.get("fact_id"))
        if not fact_id:
            raise ValueError("external_facts: row is missing non-empty fact_id")
        if fact_id in facts:
            raise ValueError(f"external_facts: duplicate fact_id {fact_id!r}")
        facts[fact_id] = row
    return facts


def load_claim_fact_links(path: str | Path) -> dict[str, list[dict[str, str]]]:
    """Load claim_fact_links.csv (UTF-8 BOM, ';' delimiter) grouped by claim_id."""
    fieldnames, rows = _read_semicolon_csv(path)
    id_column = "claim_id" if "claim_id" in fieldnames or not fieldnames else "atomic_claim_id"
    links: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        claim_id = _clean(row.get(id_column) or row.get("claim_id") or row.get("atomic_claim_id"))
        fact_id = _clean(row.get("fact_id"))
        relation = _clean(row.get("relation"))
        if not claim_id:
            raise ValueError("claim_fact_links: row is missing non-empty claim_id")
        if not fact_id:
            raise ValueError(f"claim_fact_links: {claim_id} is missing non-empty fact_id")
        if relation not in VALID_LINK_RELATIONS:
            raise ValueError(f"claim_fact_links: unexpected relation {relation!r} for {claim_id}")
        normalized = dict(row)
        normalized["claim_id"] = claim_id
        normalized["fact_id"] = fact_id
        normalized["relation"] = relation
        links.setdefault(claim_id, []).append(normalized)
    return links


def load_dynamics_verdicts(path: str | Path) -> dict[str, dict[str, str]]:
    """Load dynamics.csv / goals.csv (UTF-8 BOM, ';' delimiter) indexed by claim_id."""
    _, rows = _read_semicolon_csv(path)
    verdicts: dict[str, dict[str, str]] = {}
    for row in rows:
        claim_id = _clean(row.get("claim_id"))
        status = _clean(row.get("status"))
        if not claim_id:
            raise ValueError("dynamics: row is missing non-empty claim_id")
        if status not in VALID_DYNAMICS_STATUSES:
            raise ValueError(f"dynamics: unexpected status {status!r} for {claim_id}")
        if claim_id in verdicts:
            raise ValueError(f"dynamics: duplicate claim_id {claim_id!r}")
        verdicts[claim_id] = row
    return verdicts


def _claim_type(claim: dict[str, Any]) -> str:
    return _clean(claim.get("type") or claim.get("claim_type"))


def _claim_id(claim: dict[str, Any]) -> str:
    cid = _clean(claim.get("claim_id") or claim.get("id"))
    if not cid:
        raise ValueError("claim is missing non-empty claim_id / id")
    return cid


def _claim_page_locator(claim: dict[str, Any]) -> str:
    page = claim.get("page")
    if page is None:
        page = claim.get("pdf_page")
    if isinstance(page, int) and not isinstance(page, bool) and page >= 1:
        return f"p{page}"
    page_str = _clean(str(page)) if page is not None else ""
    if page_str:
        return page_str if page_str.startswith("p") else f"p{page_str}"
    return "report"


def is_pure_declaration(claim: dict[str, Any]) -> bool:
    """Return True if claim is an unverified general declaration eligible for pre-filtering."""
    if _claim_type(claim) != "декларация":
        return False
    if bool(claim.get("quantitative")):
        return False

    decision = claim.get("decision")
    iter3 = decision.get("iteration3") if isinstance(decision, dict) else None
    basis = _clean(iter3.get("basis")) if isinstance(iter3, dict) else ""

    if basis:
        return basis not in VERIFIABLE_BASES

    has_policy_or_doc = any(
        bool(_clean(claim.get(key)) if isinstance(claim.get(key), str) else claim.get(key))
        for key in ("policy", "policy_document", "document", "document_ref", "verifiable_policy")
    )
    if not has_policy_or_doc and isinstance(claim.get("evidence"), list):
        has_policy_or_doc = any(
            isinstance(item, dict) and _clean(item.get("role")) in ("policy", "document")
            for item in claim["evidence"]
        )
    return not has_policy_or_doc


def map_verdict_to_tz_class(raw_status: str, claim: dict[str, Any] | None = None) -> tuple[str, str]:
    """Map detailed factcheck verdict to (acceptance_label, detailed_tz_reason_code)."""
    status = _clean(raw_status)
    if status == "not_verifiable":
        status = "insufficient_evidence"
    if status in RAW_VERDICT_MAP:
        return RAW_VERDICT_MAP[status]
    raise ValueError(f"Unsupported raw_status: {raw_status!r}")


def _is_valid_fact(fact: dict[str, Any] | None) -> bool:
    if not isinstance(fact, dict):
        return False
    fact_status = _clean(fact.get("fact_status")).lower()
    if fact_status in REJECTED_FACT_STATUSES:
        return False
    has_source_or_locator = bool(_clean(fact.get("source_url")) or _clean(fact.get("locator")))
    if not has_source_or_locator:
        has_source_or_locator = bool(_clean(fact.get("report_id")) and _clean(str(fact.get("page") or "")))
    return has_source_or_locator


def _is_independent_fact(fact: dict[str, Any]) -> bool:
    source_type = _clean(fact.get("source_type")).lower()
    independence = _clean(fact.get("independence")).lower()
    if source_type in ("company_report", "self_reported"):
        return False
    if independence == "company_self_report":
        return False
    return True


def _fact_to_evidence(fact: dict[str, Any]) -> dict[str, str]:
    source = (
        _clean(fact.get("source_url"))
        or _clean(fact.get("publisher"))
        or _clean(fact.get("source_title"))
        or _clean(fact.get("report_id"))
        or _clean(fact.get("fact_id"))
        or "external_facts"
    )
    page_val = _clean(str(fact.get("page") or ""))
    locator = (
        _clean(fact.get("locator"))
        or (f"p{page_val}" if page_val else "")
        or _clean(fact.get("case_or_order_id"))
        or _clean(fact.get("event_date"))
        or _clean(fact.get("event_period"))
        or _clean(fact.get("fact_id"))
        or "record"
    )
    return {"source": source, "locator": locator}


def _dynamics_to_evidence(dyn: dict[str, Any], claim: dict[str, Any]) -> dict[str, str]:
    source = (
        _clean(dyn.get("source_url"))
        or _clean(claim.get("report_id"))
        or "dynamics"
    )
    locator = (
        _clean(dyn.get("locator"))
        or _claim_page_locator(claim)
    )
    return {"source": source, "locator": locator}


def _normalize_dynamics_rows(dynamics: dict[str, Any] | None, claim_id: str) -> list[dict[str, Any]]:
    if not dynamics or claim_id not in dynamics:
        return []
    entry = dynamics[claim_id]
    if isinstance(entry, dict):
        return [entry]
    if isinstance(entry, list):
        return [row for row in entry if isinstance(row, dict)]
    return []


def _extract_web_evidence(wf: dict[str, Any]) -> list[dict[str, str]]:
    raw_evidence = wf.get("evidence")
    sources_by_id = {}
    if isinstance(wf.get("sources"), list):
        for src in wf["sources"]:
            if isinstance(src, dict) and _clean(src.get("id")):
                sources_by_id[_clean(src["id"])] = src

    normalized: list[dict[str, str]] = []
    if isinstance(raw_evidence, list):
        for item in raw_evidence:
            if not isinstance(item, dict):
                continue
            source = _clean(item.get("source"))
            locator = _clean(item.get("locator"))
            if not source and _clean(item.get("source_id")) in sources_by_id:
                src_obj = sources_by_id[_clean(item["source_id"])]
                source = _clean(src_obj.get("url")) or _clean(src_obj.get("publisher")) or _clean(src_obj.get("title"))
            if not locator:
                locator = _clean(item.get("quote"))[:120] or _clean(item.get("id"))
            if source and locator:
                normalized.append({"source": source, "locator": locator})

    if not normalized and sources_by_id:
        for src_id, src_obj in sources_by_id.items():
            source = _clean(src_obj.get("url")) or _clean(src_obj.get("publisher"))
            locator = _clean(src_obj.get("title")) or _clean(src_obj.get("accessed_at")) or src_id
            if source and locator:
                normalized.append({"source": source, "locator": locator})

    if not normalized and _clean(wf.get("search_log_ref")):
        normalized.append({"source": _clean(wf["search_log_ref"]), "locator": "search_log"})
    return normalized


def _join_reasons(*parts: str) -> str:
    unique: list[str] = []
    for part in parts:
        cleaned = _clean(part)
        if cleaned and cleaned not in unique:
            unique.append(cleaned)
    return "; ".join(unique)


@lru_cache(maxsize=1)
def _fact_contract():
    path = Path(__file__).resolve().parents[1] / "03_Фактчекинг/Агент/factcheck.py"
    spec = importlib.util.spec_from_file_location("bridge_fact_contract", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _find_professional_assurance(
    claim: dict[str, Any],
    assurance_rows: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    """An assurance opinion covers named indicators, not all claims in a report."""
    if (_claim_type(claim) != "результат" or claim.get("quantitative") is not True
            or not _clean(claim.get("report_id")) or not _clean(claim.get("company_id"))
            or not claim.get("year")):
        return None
    quote = _clean(claim.get("quote") or claim.get("statement"))
    source = urlsplit(_clean(claim.get("pdf")))
    if source.scheme != "https" or not source.hostname or not re.fullmatch(r"page=[1-9]\d*", source.fragment):
        return None
    for row in assurance_rows or []:
        if (not isinstance(row, dict) or row.get("assurance_type") != "professional"
                or row.get("status") != "yes" or row.get("scope_verified") is not True
                or row.get("claim_id") != _claim_id(claim)
                or row.get("report_id") != claim["report_id"]
                or row.get("company_id") != claim["company_id"]
                or str(row.get("year")) != str(claim["year"])
                or row.get("claim_pdf") != claim["pdf"] or row.get("verified_quote") != quote):
            continue
        # Each reviewed entry is tied to a specific edition, page and literal assertion.
        if any(not _clean(claim.get(key)) or claim[key] != row.get(key)
               for key in ("metric", "unit", "perimeter", "value")):
            continue
        scope = _clean(row.get("scope_quote"))
        if (not all(row[k] in scope for k in ("metric", "unit", "perimeter"))
                or row["metric"] not in quote or not re.search(r"\d", row["value"])
                or not re.search(r"(?<![\d.,])" + re.escape(row["value"]) + r"(?!\d|[.,]\d)", quote)):
            continue
        locator = _clean(row.get("locator"))
        if re.fullmatch(r"p[1-9]\d*", locator) and row.get("source_url") == (
                source._replace(fragment="page=" + locator[1:]).geturl()):
            return row
    return None


def evaluate_claim_hybrid(
    claim: dict[str, Any],
    *,
    external_facts: dict[str, dict[str, Any]] | None = None,
    claim_links: dict[str, list[dict[str, Any]]] | None = None,
    dynamics: dict[str, Any] | None = None,
    web_factcheck: dict[str, Any] | None = None,
    assurance_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Evaluate a claim through local facts, dynamics, web factcheck, and pre-filtering."""
    cid = _claim_id(claim)
    wf = None
    if isinstance(web_factcheck, dict):
        wf = (
            web_factcheck["result"]
            if isinstance(web_factcheck.get("result"), dict) and "verdict" not in web_factcheck
            else web_factcheck
        )
        if wf.get("review_status") == "pending_review" or wf.get("research_status") in {"pending_review", "returned"}:
            return {"claim_id": cid, "label": "not_researched", "raw_status": wf.get("review_status") or wf["research_status"],
                    "tz_code": "open_not_researched", "reason": "Проверка противоречия ещё не завершена.",
                    "source_layer": "manual_review", "pdf_raster_required": True,
                    "needs_web_search": wf.get("research_status") == "returned", "evidence": []}
        # Preserve the legacy flat CSV format, but require the review for native ledger packets.
        packet = wf.get("packet") or wf.get("assessment")
        if wf.get("schema_version") == "esg-factcheck-1.0":
            packet = wf
        detail = packet if isinstance(packet, dict) else wf
        state = next((s for s in (wf.get("research_status"), detail.get("research_status"))
                      if s in {"partial", "blocked", "not_researched"}), None)
        if state:
            return {"claim_id": cid, "label": "not_researched", "raw_status": state,
                    "tz_code": "open_not_researched", "reason": detail.get("reason") or "Поиск не завершён.",
                    "source_layer": "web_factcheck", "pdf_raster_required": False,
                    "needs_web_search": True, "evidence": []}
        if isinstance(packet, dict):
            if (wf.get("status") or wf.get("research_status")) != "complete":
                wf = None
            else:
                contract = _fact_contract()
                plan = {"source_sha256": packet["source_sha256"], **contract.research_policy(),
                        "claims": [{"id": packet["claim_id"], "original": claim,
                                    "quote": claim.get("quote") or claim.get("statement") or packet["quote"]}]}
                contract.validate(packet, plan)
                contract.require_final(packet, wf.get("human_review"))
                wf = packet
    facts_map = external_facts or {}
    links = (claim_links or {}).get(cid, [])
    dyn_rows = _normalize_dynamics_rows(dynamics, cid)

    # Priority 1: Contradiction from local facts or dynamics.
    contradict_evidence: list[dict[str, str]] = []
    contradict_reasons: list[str] = []
    has_local_fact_contradiction = False
    for link in links:
        if _clean(link.get("relation")) != "contradicts":
            continue
        fact = facts_map.get(_clean(link.get("fact_id")))
        if not _is_valid_fact(fact):
            continue
        has_local_fact_contradiction = True
        contradict_evidence.append(_fact_to_evidence(fact))
        contradict_reasons.append(
            _clean(link.get("reason")) or _clean(fact.get("excerpt")) or f"Contradicted by {fact.get('fact_id')}"
        )

    missed_dyn = [row for row in dyn_rows if _clean(row.get("status")) == "missed"]
    for row in missed_dyn:
        contradict_evidence.append(_dynamics_to_evidence(row, claim))
        contradict_reasons.append(_clean(row.get("reason")) or "Goal/dynamics marked as missed")

    if contradict_evidence:
        source_layer = "local_facts" if has_local_fact_contradiction else "local_dynamics"
        return {
            "claim_id": cid,
            "label": "contradicted",
            "raw_status": "false",
            "tz_code": "verified_false",
            "reason": _join_reasons(*contradict_reasons) or "Local contradiction detected.",
            "source_layer": source_layer,
            "pdf_raster_required": True,
            "needs_web_search": False,
            "evidence": contradict_evidence,
        }

    # Priority 2: Support from independent local facts (never company_report) or achieved dynamics.
    support_evidence: list[dict[str, str]] = []
    support_reasons: list[str] = []
    has_local_fact_support = False
    for link in links:
        if _clean(link.get("relation")) != "supports":
            continue
        fact = facts_map.get(_clean(link.get("fact_id")))
        if not _is_valid_fact(fact) or not _is_independent_fact(fact):
            continue
        has_local_fact_support = True
        support_evidence.append(_fact_to_evidence(fact))
        support_reasons.append(
            _clean(link.get("reason")) or _clean(fact.get("excerpt")) or f"Supported by {fact.get('fact_id')}"
        )

    achieved_dyn = [row for row in dyn_rows if _clean(row.get("status")) == "achieved"]
    for row in achieved_dyn:
        support_evidence.append(_dynamics_to_evidence(row, claim))
        support_reasons.append(_clean(row.get("reason")) or "Goal/dynamics marked as achieved")

    if support_evidence:
        source_layer = "local_facts" if has_local_fact_support else "local_dynamics"
        return {
            "claim_id": cid,
            "label": "supported",
            "raw_status": "true",
            "tz_code": "verified_true",
            "reason": _join_reasons(*support_reasons) or "Supported by independent local evidence.",
            "source_layer": source_layer,
            "pdf_raster_required": False,
            "needs_web_search": False,
            "evidence": support_evidence,
        }

    # Priority 3: Existing web_factcheck verdict.
    if wf:
        raw_status = _clean(wf.get("verdict") or wf.get("raw_status") or wf.get("status"))
        if raw_status:
            label, tz_code = map_verdict_to_tz_class(raw_status, claim)
            search_log_ref = _clean(wf.get("search_log_ref") or web_factcheck.get("search_log_ref"))
            evidence = _extract_web_evidence({**wf, "search_log_ref": search_log_ref})
            review_level = _clean(
                wf.get("review_level")
                or (wf.get("source_review") or {}).get("review_level")
                or (wf.get("source_review") or {}).get("method")
            )
            pdf_raster_required = bool(wf.get("pdf_raster_required")) or (
                label == "contradicted" and review_level == "text_layer"
            )
            if label == "insufficient_evidence" and not is_pure_declaration(claim):
                prof_assurance = _find_professional_assurance(claim, assurance_rows)
                if prof_assurance is not None:
                    evidence.append({"source": prof_assurance["source_url"], "locator": prof_assurance["locator"]})
                    return {
                        "claim_id": cid,
                        "label": "supported",
                        "raw_status": "true",
                        "tz_code": "verified_true",
                        "reason": (
                            f"В перечне заключения, с. {prof_assurance['locator'][1:]}, указан "
                            f"{prof_assurance['metric']} ({prof_assurance['perimeter']}, {prof_assurance['unit']}). "
                            f"Значение в отчёте {claim['value']}. Уверенность ограниченная."
                        ),
                        "source_layer": "assured_primary_report",
                        "pdf_raster_required": False,
                        "needs_web_search": False,
                        "evidence": evidence,
                    }
            result: dict[str, Any] = {
                "claim_id": cid,
                "label": label,
                "raw_status": raw_status,
                "tz_code": tz_code,
                "reason": _clean(wf.get("reason")) or f"Web factcheck verdict: {raw_status}",
                "source_layer": "web_factcheck",
                "pdf_raster_required": pdf_raster_required,
                "needs_web_search": label == "not_researched",
                "evidence": evidence,
            }
            if search_log_ref:
                result["search_log_ref"] = search_log_ref
            return result

    # Priority 4: Pre-filter pure declaration before spending web search.
    if is_pure_declaration(claim):
        source = _clean(claim.get("report_id")) or "report"
        locator = _claim_page_locator(claim)
        return {
            "claim_id": cid,
            "label": "declarative",
            "raw_status": "declarative_pre_filter",
            "tz_code": "non_verifiable_declaration",
            "reason": "Чистая декларация без проверяемых показателей, целей, практик, инцидентов или заверения.",
            "source_layer": "pre_filter",
            "pdf_raster_required": False,
            "needs_web_search": False,
            "evidence": [{"source": source, "locator": locator}],
        }

    # Priority 5: Requires web search, attaching local context hints.
    context_facts: list[dict[str, Any]] = []
    for link in links:
        if _clean(link.get("relation")) != "context":
            continue
        fact_id = _clean(link.get("fact_id"))
        fact = facts_map.get(fact_id)
        entry: dict[str, Any] = {
            "fact_id": fact_id,
            "relation": "context",
            "reason": _clean(link.get("reason")),
        }
        if isinstance(fact, dict):
            entry["fact"] = fact
        context_facts.append(entry)

    return {
        "claim_id": cid,
        "label": "not_researched",
        "raw_status": "not_researched",
        "tz_code": "open_not_researched",
        "reason": "Требуется внешний веб-поиск: локальных подтверждений или противоречий недостаточно.",
        "source_layer": "none",
        "pdf_raster_required": False,
        "needs_web_search": True,
        "evidence": [],
        "context_facts": context_facts,
    }


def to_acceptance_prediction(eval_result: dict[str, Any]) -> dict[str, Any]:
    """Convert evaluate_claim_hybrid output to iteration3_acceptance.py prediction format."""
    claim_id = _clean(eval_result.get("claim_id"))
    label = _clean(eval_result.get("label"))
    if label == "not_verifiable":
        label, _ = map_verdict_to_tz_class(label)
    reason = _clean(eval_result.get("reason"))
    raw_status = _clean(eval_result.get("raw_status"))
    source_layer = _clean(eval_result.get("source_layer")) or "unknown"
    pdf_raster_required = bool(eval_result.get("pdf_raster_required", False))
    search_log_ref = _clean(eval_result.get("search_log_ref"))

    if not claim_id:
        raise ValueError("prediction requires non-empty claim_id")
    if not label:
        raise ValueError(f"{claim_id}: prediction requires non-empty label")
    if not reason:
        raise ValueError(f"{claim_id}: prediction requires non-empty reason")

    evidence_items: list[dict[str, str]] = []
    for item in eval_result.get("evidence") or []:
        if not isinstance(item, dict):
            continue
        src = _clean(item.get("source"))
        loc = _clean(item.get("locator"))
        if src and loc:
            evidence_items.append({"source": src, "locator": loc})

    if label in (*ACCEPTANCE_CLASSES, *ACCEPTANCE_RESEARCHED_OPEN) and not evidence_items:
        if search_log_ref:
            evidence_items.append({"source": search_log_ref, "locator": "search_log"})
        else:
            raise ValueError(f"{claim_id}: label {label!r} requires at least one evidence source and locator")

    prediction: dict[str, Any] = {
        "claim_id": claim_id,
        "label": label,
        "reason": reason,
        "raw_status": raw_status or label,
        "source_layer": source_layer,
        "pdf_raster_required": pdf_raster_required,
    }
    if evidence_items:
        prediction["evidence"] = evidence_items
    if search_log_ref:
        prediction["search_log_ref"] = search_log_ref
    return prediction


def _load_claims_json(path: str | Path) -> list[dict[str, Any]]:
    raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        claims = raw.get("claims")
        if claims is None:
            claims = raw.get("rows")
        if isinstance(claims, list):
            return claims
    raise ValueError(f"Unsupported claims JSON structure in {path}")


def _load_web_factchecks_json(path: str | Path) -> dict[str, dict[str, Any]]:
    raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if isinstance(raw, dict):
        if "claims" in raw and isinstance(raw["claims"], list):
            return {
                _clean(row.get("claim_id") or row.get("id")): row
                for row in raw["claims"]
                if isinstance(row, dict) and _clean(row.get("claim_id") or row.get("id"))
            }
        return raw
    if isinstance(raw, list):
        return {
            _clean(row.get("claim_id") or row.get("id")): row
            for row in raw
            if isinstance(row, dict) and _clean(row.get("claim_id") or row.get("id"))
        }
    raise ValueError(f"Unsupported web factchecks JSON structure in {path}")


def evaluate_claims_batch(
    claims: list[dict[str, Any]],
    *,
    external_facts: dict[str, dict[str, Any]] | None = None,
    claim_links: dict[str, list[dict[str, Any]]] | None = None,
    dynamics: dict[str, Any] | None = None,
    web_factchecks: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run hybrid evaluation over a list of claims and return (predictions, stats)."""
    wf_map = web_factchecks or {}
    predictions: list[dict[str, Any]] = []
    closed_locally = 0
    closed_by_web = 0
    declarative_filtered = 0
    needs_web_search = 0
    pdf_raster_required = 0

    for claim in claims:
        cid = _claim_id(claim)
        eval_result = evaluate_claim_hybrid(
            claim,
            external_facts=external_facts,
            claim_links=claim_links,
            dynamics=dynamics,
            web_factcheck=wf_map.get(cid),
        )
        prediction = to_acceptance_prediction(eval_result)
        predictions.append(prediction)

        layer = eval_result["source_layer"]
        if layer in ("local_facts", "local_dynamics"):
            closed_locally += 1
        elif layer == "web_factcheck" and not eval_result["needs_web_search"]:
            closed_by_web += 1
        if eval_result["raw_status"] == "declarative_pre_filter" or eval_result["label"] == "declarative":
            declarative_filtered += 1
        if eval_result["needs_web_search"]:
            needs_web_search += 1
        if eval_result["pdf_raster_required"]:
            pdf_raster_required += 1

    stats = {
        "total_claims": len(claims),
        "closed_locally": closed_locally,
        "closed_by_web_factcheck": closed_by_web,
        "declarative_filtered": declarative_filtered,
        "needs_web_search": needs_web_search,
        "pdf_raster_required": pdf_raster_required,
        "by_label": dict(sorted(Counter(p["label"] for p in predictions).items())),
    }
    return predictions, stats


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for hybrid batch evaluation."""
    parser = argparse.ArgumentParser(description="Hybrid bridge from local tables to iteration 3 predictions.")
    parser.add_argument("claims", type=Path, help="Path to claims.json")
    parser.add_argument("--external-facts", type=Path, help="Path to external_facts.csv")
    parser.add_argument("--claim-links", type=Path, help="Path to claim_fact_links.csv")
    parser.add_argument("--dynamics", type=Path, help="Path to dynamics.csv or goals.csv")
    parser.add_argument("--web-factchecks", type=Path, help="Path to saved web_factchecks.json")
    parser.add_argument("-o", "--output", type=Path, help="Output path for predictions.json")
    args = parser.parse_args(argv)

    claims = _load_claims_json(args.claims)
    external_facts = load_external_facts(args.external_facts) if args.external_facts else None
    claim_links = load_claim_fact_links(args.claim_links) if args.claim_links else None
    dynamics = load_dynamics_verdicts(args.dynamics) if args.dynamics else None
    web_factchecks = _load_web_factchecks_json(args.web_factchecks) if args.web_factchecks else None

    predictions, stats = evaluate_claims_batch(
        claims,
        external_facts=external_facts,
        claim_links=claim_links,
        dynamics=dynamics,
        web_factchecks=web_factchecks,
    )

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(predictions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
