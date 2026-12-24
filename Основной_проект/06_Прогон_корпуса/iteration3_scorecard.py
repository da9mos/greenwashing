"""Company scorecard, preliminary greenwashing risk index, assurance trend, and rating validation."""

from __future__ import annotations

from collections import Counter
import csv
import math
from pathlib import Path
from typing import Any, Iterable

VALID_ASSURANCE_TYPES = frozenset({"professional", "public"})
VALID_ASSURANCE_STATUSES = frozenset({"yes", "no", "unknown"})
REJECTED_FACT_STATUSES = frozenset({"rejected", "invalid", "not_confirmed", "false", "deleted"})
DEFAULT_YEARS = (2023, 2024, 2025)
VALID_SCALE_MODES = frozenset({"none", "linear", "sqrt"})
EQUAL_WEIGHTS: dict[str, float] = {
    "contradiction_rate": 0.20,
    "declaration_rate": 0.20,
    "missed_goals_rate": 0.20,
    "external_facts_pressure": 0.20,
    "disclosure_and_assurance_flag": 0.20,
}
EXPERT_WEIGHTS: dict[str, float] = {
    "contradiction_rate": 0.30,
    "declaration_rate": 0.10,
    "missed_goals_rate": 0.30,
    "external_facts_pressure": 0.15,
    "disclosure_and_assurance_flag": 0.15,
}
APPROVED_INDEX_CONFIG: dict[str, Any] = {
    "variant": "E",
    "weights": EXPERT_WEIGHTS,
    "scale_mode": "sqrt",
}


def _clean(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _parse_int(value: Any, field: str) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    text = _clean(str(value)) if value is not None else ""
    if not text:
        raise ValueError(f"{field}: expected integer, got empty value")
    try:
        return int(text)
    except ValueError as exc:
        raise ValueError(f"{field}: expected integer, got {value!r}") from exc


def _read_semicolon_csv(path: str | Path) -> list[dict[str, str]]:
    csv_path = Path(path)
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=";")
        rows: list[dict[str, str]] = []
        for raw_row in reader:
            cleaned = {k: _clean(v) for k, v in raw_row.items() if k is not None}
            if any(cleaned.values()):
                rows.append(cleaned)
    return rows


def load_assurance(path: str | Path) -> list[dict[str, Any]]:
    """Load assurance.csv (UTF-8 BOM, ';' delimiter) into validated records."""
    rows = _read_semicolon_csv(path)
    records: list[dict[str, Any]] = []
    for row in rows:
        company_id = _clean(row.get("company_id"))
        if not company_id:
            raise ValueError("assurance: row is missing non-empty company_id")
        year = _parse_int(row.get("year"), "assurance.year")
        assurance_type = _clean(row.get("assurance_type")).lower()
        if assurance_type not in VALID_ASSURANCE_TYPES:
            raise ValueError(f"assurance: unexpected assurance_type {assurance_type!r} for {company_id}")
        status = _clean(row.get("status")).lower()
        if status not in VALID_ASSURANCE_STATUSES:
            raise ValueError(f"assurance: unexpected status {status!r} for {company_id}")
        records.append(
            {
                "company_id": company_id,
                "report_id": _clean(row.get("report_id")),
                "year": year,
                "assurance_type": assurance_type,
                "scope": _clean(row.get("scope")),
                "assurer": _clean(row.get("assurer")),
                "status": status,
                "source_url": _clean(row.get("source_url")),
                "locator": _clean(row.get("locator")),
                "note": _clean(row.get("note")),
            }
        )
    return records


def load_ratings(path: str | Path) -> list[dict[str, Any]]:
    """Load ratings.csv (UTF-8 BOM, ';' delimiter) into validated records."""
    rows = _read_semicolon_csv(path)
    records: list[dict[str, Any]] = []
    for row in rows:
        company_id = _clean(row.get("company_id"))
        if not company_id:
            raise ValueError("ratings: row is missing non-empty company_id")
        year = _parse_int(row.get("year"), "ratings.year")
        agency = _clean(row.get("agency"))
        if not agency:
            raise ValueError(f"ratings: row for {company_id} is missing non-empty agency")
        rating_raw = _clean(row.get("rating_raw"))
        if not rating_raw:
            raise ValueError(f"ratings: row for {company_id}/{agency} is missing non-empty rating_raw")
        ordinal_rank = _parse_int(row.get("ordinal_rank"), "ratings.ordinal_rank")
        records.append(
            {
                "company_id": company_id,
                "year": year,
                "agency": agency,
                "rating_raw": rating_raw,
                "ordinal_rank": ordinal_rank,
                "source_url": _clean(row.get("source_url")),
            }
        )
    return records


def _filter_company_rows(rows: Any, company_id: str) -> list[dict[str, Any]]:
    """Normalize dict/list inputs and keep rows for company_id (if company_id field is present)."""
    if rows is None:
        return []
    if isinstance(rows, dict):
        items: list[dict[str, Any]] = []
        for value in rows.values():
            if isinstance(value, dict):
                items.append(value)
            elif isinstance(value, list):
                items.extend(item for item in value if isinstance(item, dict))
    elif isinstance(rows, Iterable):
        items = [item for item in rows if isinstance(item, dict)]
    else:
        raise ValueError("Expected list or dict of records")

    filtered: list[dict[str, Any]] = []
    for item in items:
        row_company = _clean(item.get("company_id"))
        if row_company and row_company != company_id:
            continue
        filtered.append(item)
    return filtered


def _combine_year_assurance_statuses(statuses: list[str]) -> str:
    if "yes" in statuses:
        return "yes"
    if "no" in statuses:
        return "no"
    return "unknown"


def _evaluate_single_assurance_kind(
    records: list[dict[str, Any]],
    kind: str,
    ordered_years: tuple[int, ...],
) -> dict[str, Any]:
    year_buckets: dict[int, list[str]] = {y: [] for y in ordered_years}
    for row in records:
        row_kind = _clean(row.get("assurance_type")).lower()
        if row_kind != kind:
            continue
        year = _parse_int(row.get("year"), "assurance.year")
        if year not in year_buckets:
            continue
        status = _clean(row.get("status")).lower()
        if status not in VALID_ASSURANCE_STATUSES:
            raise ValueError(f"assurance: unexpected status {status!r}")
        year_buckets[year].append(status)

    by_year = {
        year: _combine_year_assurance_statuses(year_buckets[year])
        for year in ordered_years
    }
    known = [(year, by_year[year]) for year in ordered_years if by_year[year] in ("yes", "no")]

    transitions: list[dict[str, Any]] = []
    regress = False
    improved = False
    for (y1, s1), (y2, s2) in zip(known, known[1:]):
        transitions.append(
            {
                "from_year": y1,
                "to_year": y2,
                "from_status": s1,
                "to_status": s2,
            }
        )
        if s1 == "yes" and s2 == "no":
            regress = True
        elif s1 == "no" and s2 == "yes":
            improved = True

    if not known:
        signal = "open"
        latest_year = None
        latest_status = "unknown"
    else:
        latest_year, latest_status = known[-1]
        if latest_status == "no" or regress:
            signal = "-"
        else:
            signal = "+"

    return {
        "by_year": by_year,
        "known_years": [y for y, _ in known],
        "latest_year": latest_year,
        "latest_status": latest_status,
        "transitions": transitions,
        "regress": regress,
        "improved": improved,
        "signal": signal,
    }


def evaluate_assurance_trend(
    records: Iterable[dict[str, Any]] | None,
    years: Iterable[int] = DEFAULT_YEARS,
) -> dict[str, Any]:
    """Evaluate professional and public assurance trends separately by year."""
    ordered_years = tuple(sorted({_parse_int(y, "years") for y in years}))
    rows = [row for row in (records or []) if isinstance(row, dict)]

    professional = _evaluate_single_assurance_kind(rows, "professional", ordered_years)
    public = _evaluate_single_assurance_kind(rows, "public", ordered_years)

    if professional["signal"] == "-":
        overall = "-"
    elif professional["signal"] == "+" or public["signal"] == "+":
        overall = "+"
    elif public["signal"] == "-":
        overall = "-"
    else:
        overall = "open"

    return {
        "years": ordered_years,
        "professional": professional,
        "public": public,
        "overall_signal": overall,
    }


def evaluate_rating_trend(
    records: Iterable[dict[str, Any]] | None,
    years: Iterable[int] | None = DEFAULT_YEARS,
) -> dict[str, Any]:
    """Evaluate ESG rating trends strictly within each individual agency."""
    rows = [row for row in (records or []) if isinstance(row, dict)]
    allowed_years = (
        frozenset(_parse_int(y, "years") for y in years)
        if years is not None
        else None
    )

    by_agency_year: dict[str, dict[int, dict[str, Any]]] = {}
    observed_years: set[int] = set()
    for row in rows:
        agency = _clean(row.get("agency"))
        if not agency:
            raise ValueError("ratings: record is missing non-empty agency")
        year = _parse_int(row.get("year"), "ratings.year")
        if allowed_years is not None and year not in allowed_years:
            continue
        ordinal_rank = _parse_int(row.get("ordinal_rank"), "ratings.ordinal_rank")
        rating_raw = _clean(row.get("rating_raw"))
        observed_years.add(year)
        by_agency_year.setdefault(agency, {})[year] = {
            "year": year,
            "rating_raw": rating_raw,
            "ordinal_rank": ordinal_rank,
            "source_url": _clean(row.get("source_url")),
        }

    agencies_summary: dict[str, dict[str, Any]] = {}
    for agency in sorted(by_agency_year):
        year_map = by_agency_year[agency]
        series = [year_map[y] for y in sorted(year_map)]
        points = len(series)

        transitions: list[dict[str, Any]] = []
        for prev, curr in zip(series, series[1:]):
            step_delta = curr["ordinal_rank"] - prev["ordinal_rank"]
            if step_delta < 0:
                direction = "regress"
            elif step_delta > 0:
                direction = "upgrade"
            else:
                direction = "stable"
            transitions.append(
                {
                    "from_year": prev["year"],
                    "to_year": curr["year"],
                    "from_rating": prev["rating_raw"],
                    "to_rating": curr["rating_raw"],
                    "from_rank": prev["ordinal_rank"],
                    "to_rank": curr["ordinal_rank"],
                    "delta": step_delta,
                    "direction": direction,
                }
            )

        if points < 2:
            delta = None
            status = "open"
        else:
            delta = series[-1]["ordinal_rank"] - series[0]["ordinal_rank"]
            if delta < 0:
                status = "regress"
            elif delta > 0:
                status = "upgrade"
            else:
                status = "stable"

        agencies_summary[agency] = {
            "by_year": {item["year"]: item for item in series},
            "series": series,
            "points": points,
            "first_rank": series[0]["ordinal_rank"] if series else None,
            "last_rank": series[-1]["ordinal_rank"] if series else None,
            "delta": delta,
            "transitions": transitions,
            "status": status,
        }

    statuses = {info["status"] for info in agencies_summary.values()}
    has_regress = "regress" in statuses
    has_upgrade = "upgrade" in statuses
    has_stable = "stable" in statuses

    if has_regress and not has_upgrade:
        overall_signal = "regress"
    elif has_upgrade and not has_regress:
        overall_signal = "upgrade"
    elif has_stable and not has_regress and not has_upgrade:
        overall_signal = "stable"
    else:
        overall_signal = "open"

    report_years = (
        tuple(sorted(allowed_years))
        if allowed_years is not None
        else tuple(sorted(observed_years))
    )

    return {
        "years": report_years,
        "agencies": agencies_summary,
        "external_rating_signal": overall_signal,
        "conflicting_agencies": has_regress and has_upgrade,
    }


def _is_self_reported_fact(fact: dict[str, Any]) -> bool:
    source_type = _clean(fact.get("source_type")).lower()
    independence = _clean(fact.get("independence")).lower()
    return source_type in ("company_report", "self_reported") or independence == "company_self_report"


def _is_rejected_fact(fact: dict[str, Any]) -> bool:
    return _clean(fact.get("fact_status")).lower() in REJECTED_FACT_STATUSES


def _compute_external_facts_component(
    external_facts: Any,
    company_id: str,
    *,
    headcount: float | None = None,
    reference_headcount: float | None = None,
    scale_mode: str = "none",
) -> dict[str, Any]:
    mode = _clean(scale_mode).lower() or "none"
    if mode not in VALID_SCALE_MODES:
        raise ValueError(f"Unsupported scale_mode {scale_mode!r}; expected one of {sorted(VALID_SCALE_MODES)}")
    if external_facts is None:
        return {
            "value": None,
            "raw_value": None,
            "scale_mode": mode,
            "scale_factor": None,
            "numerator": 0,
            "denominator": 0,
            "open_count": 1,
            "raw_count": 0,
            "self_reported_count": 0,
            "duplicates_removed": 0,
        }

    rows = _filter_company_rows(external_facts, company_id)
    self_reported_count = 0
    raw_count = 0
    seen_fact_ids: set[str] = set()
    seen_event_keys: set[tuple[str, str, str, str]] = set()
    unique_count = 0

    for fact in rows:
        if _is_rejected_fact(fact):
            continue
        if _is_self_reported_fact(fact):
            self_reported_count += 1
            continue

        raw_count += 1
        fact_id = _clean(fact.get("fact_id"))
        if fact_id and fact_id in seen_fact_ids:
            continue

        cid = _clean(fact.get("company_id")) or company_id
        event_date = _clean(fact.get("event_date") or fact.get("event_period"))
        source_type = _clean(fact.get("source_type")).lower()
        locator = _clean(fact.get("locator"))
        has_event_signature = bool(locator or (event_date and source_type))
        event_key = (cid, event_date, source_type, locator)

        if has_event_signature and event_key in seen_event_keys:
            continue

        if fact_id:
            seen_fact_ids.add(fact_id)
        if has_event_signature:
            seen_event_keys.add(event_key)
        unique_count += 1

    raw_value = min(1.0, unique_count / 5.0)
    if (
        mode == "none"
        or headcount is None
        or reference_headcount is None
        or headcount <= 0
        or reference_headcount <= 0
    ):
        scale_factor = 1.0
        scaled_value = raw_value
    elif mode == "linear":
        scale_factor = float(reference_headcount) / float(headcount)
        scaled_value = min(1.0, (unique_count / 5.0) * scale_factor)
    else:
        scale_factor = math.sqrt(float(reference_headcount) / float(headcount))
        scaled_value = min(1.0, (unique_count / 5.0) * scale_factor)

    return {
        "value": scaled_value,
        "raw_value": raw_value,
        "scale_mode": mode,
        "scale_factor": scale_factor,
        "numerator": unique_count,
        "denominator": 5,
        "open_count": 0,
        "raw_count": raw_count,
        "self_reported_count": self_reported_count,
        "duplicates_removed": raw_count - unique_count,
    }


def _compute_assurance_component(
    assurance_rows: Any,
    company_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    filtered = _filter_company_rows(assurance_rows, company_id)
    trend = evaluate_assurance_trend(filtered)
    prof = trend["professional"]
    pub = trend["public"]

    prof_signal = prof["signal"]
    pub_signal = pub["signal"]
    open_slots = sum(
        1
        for kind in (prof, pub)
        for status in kind["by_year"].values()
        if status == "unknown"
    )

    if assurance_rows is None or (prof_signal == "open" and pub_signal == "open"):
        value = None
        numerator: float = 0.0
        denominator = 0
    elif prof_signal == "+":
        # Professional assurance is present. Losing public assurance is a smaller but real minus.
        value = 0.25 if pub["regress"] else 0.0
        numerator = value
        denominator = 1
    elif prof["regress"]:
        value = 1.0
        numerator = 1.0
        denominator = 1
    elif pub_signal == "+":
        value = 0.5
        numerator = 0.5
        denominator = 1
    else:
        value = 1.0
        numerator = 1.0
        denominator = 1

    component = {
        "value": value,
        "numerator": numerator,
        "denominator": denominator,
        "open_count": open_slots,
    }
    return component, trend


def compute_company_scorecard(
    company_id: str,
    *,
    predictions: Any = None,
    dynamics_rows: Any = None,
    external_facts: Any = None,
    assurance_rows: Any = None,
    rating_rows: Any = None,
    min_verified_claims: int = 3,
    weights: dict[str, float] | None = None,
    headcount: float | None = None,
    reference_headcount: float | None = None,
    scale_mode: str = "none",
) -> dict[str, Any]:
    """Compute preliminary company risk scorecard with sufficiency rules and no rating leakage."""
    if not _clean(company_id):
        raise ValueError("company_id must be non-empty")

    pred_rows = _filter_company_rows(predictions, company_id)
    label_counts = Counter(_clean(row.get("label")) for row in pred_rows)
    supported_count = label_counts["supported"]
    contradicted_count = label_counts["contradicted"]
    declarative_count = label_counts["declarative"]
    total_claims = len(pred_rows)
    categorical_claims = supported_count + contradicted_count + declarative_count
    verified_claims = supported_count + contradicted_count
    open_claims = total_claims - categorical_claims

    contradiction_component = {
        "value": (contradicted_count / verified_claims) if verified_claims > 0 else None,
        "numerator": contradicted_count,
        "denominator": verified_claims,
        "open_count": open_claims,
    }
    declaration_component = {
        "value": (declarative_count / total_claims) if total_claims > 0 else None,
        "numerator": declarative_count,
        "denominator": total_claims,
        "open_count": open_claims,
    }

    dyn_rows = _filter_company_rows(dynamics_rows, company_id)
    dyn_counts = Counter(_clean(row.get("status")).lower() for row in dyn_rows)
    achieved_goals = dyn_counts["achieved"]
    missed_goals = dyn_counts["missed"]
    closed_goals = achieved_goals + missed_goals
    open_goals = len(dyn_rows) - closed_goals
    missed_goals_component = {
        "value": (missed_goals / closed_goals) if closed_goals > 0 else None,
        "numerator": missed_goals,
        "denominator": closed_goals,
        "open_count": open_goals,
    }

    external_component = _compute_external_facts_component(
        external_facts,
        company_id,
        headcount=headcount,
        reference_headcount=reference_headcount,
        scale_mode=scale_mode,
    )
    assurance_component, assurance_trend = _compute_assurance_component(assurance_rows, company_id)

    components = {
        "contradiction_rate": contradiction_component,
        "declaration_rate": declaration_component,
        "missed_goals_rate": missed_goals_component,
        "external_facts_pressure": external_component,
        "disclosure_and_assurance_flag": assurance_component,
    }

    weight_map = dict(weights) if weights is not None else dict(EQUAL_WEIGHTS)
    available_items = [
        (key, comp["value"], float(weight_map.get(key, 0.0)))
        for key, comp in components.items()
        if comp["value"] is not None
    ]
    available_components = len(available_items)
    sufficient = available_components >= 3 and verified_claims >= min_verified_claims

    if sufficient:
        total_weight = sum(w for _, _, w in available_items)
        if total_weight > 0.0:
            index_score: float | None = sum(val * w for _, val, w in available_items) / total_weight
            status = "ok"
        else:
            index_score = None
            status = "insufficient_data"
    else:
        index_score = None
        status = "insufficient_data"

    # External ratings are strictly kept out of index_score to prevent target leakage.
    filtered_ratings = _filter_company_rows(rating_rows, company_id)
    rating_trend = evaluate_rating_trend(filtered_ratings)

    return {
        "company_id": company_id,
        "status": status,
        "index_score": index_score,
        "available_components": available_components,
        "min_components_required": 3,
        "verified_claims": verified_claims,
        "min_verified_claims": min_verified_claims,
        "coverage": {
            "total_claims": total_claims,
            "categorical_claims": categorical_claims,
            "verified_claims": verified_claims,
            "open_claims": open_claims,
            "supported": supported_count,
            "contradicted": contradicted_count,
            "declarative": declarative_count,
        },
        "components": components,
        "weights_used": weight_map,
        "scale_mode": external_component["scale_mode"],
        "assurance_trend": assurance_trend,
        "external_validation": {
            **rating_trend,
            "included_in_index": False,
        },
    }


def _average_ranks(values: list[float]) -> list[float]:
    n = len(values)
    indexed = sorted(enumerate(values), key=lambda item: item[1])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg_rank
        i = j + 1
    return ranks


def _extract_numeric_pairs(xs: Iterable[Any], ys: Iterable[Any]) -> list[tuple[float, float]]:
    x_list = list(xs)
    y_list = list(ys)
    if len(x_list) != len(y_list):
        raise ValueError("xs and ys must have equal length")

    pairs: list[tuple[float, float]] = []
    for x, y in zip(x_list, y_list):
        if x is None or y is None:
            continue
        xf = float(x)
        yf = float(y)
        if math.isnan(xf) or math.isnan(yf):
            continue
        pairs.append((xf, yf))
    return pairs


def spearman_rank_correlation(xs: Iterable[Any], ys: Iterable[Any]) -> float | None:
    """Compute Spearman rank correlation with average tie-breaking in pure Python."""
    pairs = _extract_numeric_pairs(xs, ys)
    n = len(pairs)
    if n < 3:
        return None

    x_vals = [p[0] for p in pairs]
    y_vals = [p[1] for p in pairs]
    rx = _average_ranks(x_vals)
    ry = _average_ranks(y_vals)

    mean_x = sum(rx) / n
    mean_y = sum(ry) / n
    dx = [val - mean_x for val in rx]
    dy = [val - mean_y for val in ry]

    sxx = sum(val * val for val in dx)
    syy = sum(val * val for val in dy)
    if sxx == 0.0 or syy == 0.0:
        return None

    corr = sum(a * b for a, b in zip(dx, dy)) / math.sqrt(sxx * syy)
    return max(-1.0, min(1.0, corr))


def kendall_tau_b(xs: Iterable[Any], ys: Iterable[Any]) -> float | None:
    """Compute Kendall's tau-b rank correlation with tie correction in pure Python."""
    pairs = _extract_numeric_pairs(xs, ys)
    n = len(pairs)
    if n < 3:
        return None

    x_vals = [p[0] for p in pairs]
    y_vals = [p[1] for p in pairs]

    concordant = 0
    discordant = 0
    for i in range(n):
        xi, yi = x_vals[i], y_vals[i]
        for j in range(i + 1, n):
            dx = x_vals[j] - xi
            dy = y_vals[j] - yi
            prod = dx * dy
            if prod > 0:
                concordant += 1
            elif prod < 0:
                discordant += 1

    n0 = n * (n - 1) / 2.0
    n1 = sum(count * (count - 1) / 2.0 for count in Counter(x_vals).values())
    n2 = sum(count * (count - 1) / 2.0 for count in Counter(y_vals).values())

    denom_x = n0 - n1
    denom_y = n0 - n2
    if denom_x <= 0.0 or denom_y <= 0.0:
        return None

    tau = (concordant - discordant) / math.sqrt(denom_x * denom_y)
    return max(-1.0, min(1.0, tau))


def validate_index_against_ratings(
    scorecards: Iterable[dict[str, Any]],
    rating_rows: Iterable[dict[str, Any]],
    *,
    agency: str,
    year: int | None = None,
) -> dict[str, Any]:
    """Validate index_score against ordinal_rank within a single rating agency."""
    target_agency = _clean(agency)
    if not target_agency:
        raise ValueError("agency must be non-empty")

    ratings_by_company: dict[str, dict[int, dict[str, Any]]] = {}
    for row in rating_rows:
        if not isinstance(row, dict) or _clean(row.get("agency")) != target_agency:
            continue
        cid = _clean(row.get("company_id"))
        if not cid:
            continue
        row_year = _parse_int(row.get("year"), "ratings.year")
        if year is not None and row_year != year:
            continue
        ratings_by_company.setdefault(cid, {})[row_year] = {
            "year": row_year,
            "ordinal_rank": _parse_int(row.get("ordinal_rank"), "ratings.ordinal_rank"),
            "rating_raw": _clean(row.get("rating_raw")),
        }

    matched: list[dict[str, Any]] = []
    xs: list[float] = []
    ys: list[int] = []
    for card in scorecards:
        if not isinstance(card, dict):
            continue
        cid = _clean(card.get("company_id"))
        score = card.get("index_score")
        if not cid or score is None or cid not in ratings_by_company:
            continue
        year_map = ratings_by_company[cid]
        chosen_year = year if year is not None else max(year_map)
        rating_entry = year_map[chosen_year]
        xs.append(float(score))
        ys.append(rating_entry["ordinal_rank"])
        matched.append(
            {
                "company_id": cid,
                "index_score": float(score),
                "year": chosen_year,
                "ordinal_rank": rating_entry["ordinal_rank"],
                "rating_raw": rating_entry["rating_raw"],
            }
        )

    return {
        "agency": target_agency,
        "year": year,
        "n": len(matched),
        "spearman": spearman_rank_correlation(xs, ys),
        "kendall_tau_b": kendall_tau_b(xs, ys),
        "pairs": matched,
    }
