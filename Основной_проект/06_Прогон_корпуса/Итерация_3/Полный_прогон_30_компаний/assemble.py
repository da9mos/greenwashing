"""Пересборка Варианта E из сохранённых доказательств и базы de3dd29."""

import csv
import json
import sys
from collections import Counter
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
ITERATION = HERE.parent
CORPUS = ITERATION.parent
REGISTRY = CORPUS.parent / "04_Итоги_проверки" / "Реестры"
PILOT = ITERATION / "Пилот_9_компаний"
CONTROL = ITERATION / "Контрольный_прогон_3_компании"
sys.path.insert(0, str(CORPUS))

import iteration3_bridge as bridge
import iteration3_scorecard as scorecard


EXPECTED = dict(zip(
    "NVTK PLZL URKA URCH ALRS PIGM AKRN MTLR SGZH IRKN SHLZ MINV NLMK RASP RVDK SVEZ TRMK MVDK".split(),
    (68, 63, 62, 61, 54, 52, 50, 49, 48, 47, 47, 45, 43, 40, 39, 38, 32, 27),
    strict=True,
))
PILOT_MEDIAN = 68592
CLASSES = {"true": "supported", "false": "contradicted"}
RAW_STATUSES = set(CLASSES) | {
    "partial", "insufficient_evidence", "not_due", "not_verifiable", "declarative_pre_filter",
}
FACT_FIELDS = (
    "company_id", "year", "row_num", "claim_text", "source_ref", "esg_block",
    "old_status", "raw_status", "tz_class", "basis", "evidence_url", "rationale",
)
DASHES = str.maketrans("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-------")
COMPONENTS = (
    "contradiction_rate", "declaration_rate", "missed_goals_rate",
    "external_facts_pressure", "disclosure_and_assurance_flag",
)


def read_csv(path, delimiter=";"):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, delimiter=delimiter))


def write_csv(name, rows, fields=None):
    with (HERE / name).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields or list(rows[0]), delimiter=";")
        writer.writeheader()
        writer.writerows({key: "\n".join(line.rstrip() for line in value.translate(DASHES).split("\n"))
                          if isinstance(value, str) else
                          round(value, 9) if isinstance(value, float) else value
                          for key, value in row.items()} for row in rows)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def registry_quote(text):
    return " ".join(text.translate(str.maketrans("\uf0b7\uf06e", "••")).split())


def load_claims():
    summary = [row for row in read_csv(REGISTRY / "Сводка.csv", ",") if row["Код"] in EXPECTED]
    registry = {}
    for row in read_json(REGISTRY / "Реестр.json"):
        if row["code"] not in EXPECTED:
            continue
        key = (row["code"], row["year"], registry_quote(row["quote"]), row["pdf"])
        registry.setdefault(key, []).append(row)
    all_rows = []
    for year_row in summary:
        company, year = year_row["Код"], year_row["Год"]
        rows = read_csv(REGISTRY / year_row["Компания"] / "CSV" / f"{year}.csv", ",")
        if len(rows) != int(year_row["Заявлений"]):
            raise ValueError(f"{company}/{year}: число строк отличается от сводки")
        for row in rows:
            key = (company, int(year), registry_quote(row["Заявление"]), row["Источник заявления"])
            all_rows.append((row, registry[key].pop(0)))
    if any(registry.values()) or Counter(r["code"] for _, r in all_rows) != EXPECTED:
        raise ValueError("Состав годовых CSV отличается от реестра или заданного охвата")
    return all_rows


def evaluate_claims(assurance, evidence):
    all_claims = load_claims()
    journals = {
        company: read_json(REGISTRY / "Журналы" / f"{company}.json")
        for company in EXPECTED
    }
    assurance_by_report = {
        row["report_id"]: row for row in assurance
        if row["assurance_type"] == "professional" and row["status"] == "yes"
    }
    claim_ids = {row["id"] for _, row in all_claims}
    if evidence.keys() - claim_ids:
        raise ValueError(f"Доказательства вне охвата: {evidence.keys() - claim_ids}")
    result, trace = [], []
    for row, original in all_claims:
        company, claim_id = original["code"], original["id"]
        report_id = original["source"].split(",", 1)[0]
        journal = journals[company]
        archived = journal["claims"][claim_id]
        source_ref = row["Источник заявления"]
        quote = row["Заявление"]
        assessment = evidence.get(claim_id)
        if assessment:
            raw, basis = assessment["raw_status"], assessment["basis"]
            url, reason = assessment["evidence_url"], assessment["rationale"]
            if raw not in RAW_STATUSES or assessment["report_id"] != report_id:
                raise ValueError(f"{claim_id}: неверный статус или идентификатор отчёта")
            if raw in CLASSES and not url.startswith("https://"):
                raise ValueError(f"{claim_id}: категорический вывод без ссылки")
            if basis == "assured_primary_report":
                if report_id not in assurance_by_report:
                    raise ValueError(f"{claim_id}: неверная привязка заверения")
                accepted = bridge.evaluate_claim_hybrid(
                    {"id": claim_id, "company_id": company, "report_id": report_id,
                     "year": original["year"], "quote": quote, "type": "результат",
                     "quantitative": True},
                    web_factcheck={"verdict": "insufficient_evidence"},
                    assurance_rows=[assurance_by_report[report_id]],
                )
                if accepted["source_layer"] != basis or accepted["raw_status"] != raw:
                    raise ValueError(f"{claim_id}: правило заверения не сработало")
        elif row["Общая проверка"] == "Общая декларация":
            raw, basis, url = "declarative_pre_filter", "declaration", source_ref
            reason = row["Комментарий"]
        else:
            raw, url = "insufficient_evidence", ""
            basis = "archived_search" if archived.get("searches") else "pending_search"
            reason = row["Комментарий"] or archived["reason"]
            if report_id in assurance_by_report:
                reason += " Точный охват этого тезиса заключением аудитора не установлен."
        output = dict(zip(FACT_FIELDS, (
            company, original["year"], row["№"], quote, source_ref, row["E/S/G"],
            row["Общая проверка"], raw, CLASSES.get(raw, "declarative"), basis, url, reason,
        ), strict=True))
        result.append(output)
        trace.append({
            "company_id": company, "year": original["year"], "row_num": row["№"],
            "claim_id": claim_id, "report_id": report_id, "raw_status": raw,
            "journal": original["journal"], "archived_search_count": len(archived.get("searches", ())),
            "search_ids": "|".join(archived.get("searches", ())),
            "source_review": original.get("source_review", ""),
        })
    for company in EXPECTED:
        write_csv(f"factcheck_{company}.csv", [r for r in result if r["company_id"] == company], FACT_FIELDS)
    write_csv("Покрытие_поиска.csv", trace)
    return result


def legacy_summary():
    names = ("C1 (противоречия)", "C2 (декларации)", "C3 (цели)",
             "C4 (исх. N/5)", "C5 (аудит)")
    tables = [
        (PILOT / "Сводка_9_компаний_полный_прогон.csv", "Индекс E (эксп. корень)", "C4_sqrt (корень)", "пилот"),
        (CONTROL / "Сводка_3_новых_компаний.csv", "Индекс E (офиц.)", "C4 (корень)", "контроль"),
    ]
    for path, index, c4, group in tables:
        for row in read_csv(path):
            yield row, index, c4, group, {
                key: float(row[name]) if row[name] else None
                for key, name in zip(COMPONENTS, names, strict=True)
            }


def build_summary(claims, headcount, assurance, goals, events, rating_rows):
    staff = {row["company_id"]: float(row["h_avg"]) for row in headcount if row["h_avg"]}
    observed_median = median(staff.values())
    full_median = observed_median if len(staff) == 30 else None
    predictions = [{"company_id": r["company_id"], "label": r["tz_class"]} for r in claims]
    cards = {}
    table = []

    def run(company, reference):
        size = staff.get(company)
        observed_events = [event for event in events if event["company_id"] == company]
        return scorecard.compute_company_scorecard(
            company, predictions=predictions, dynamics_rows=goals,
            external_facts=observed_events if size and observed_events else None,
            assurance_rows=assurance, headcount=size, reference_headcount=reference,
            weights=scorecard.EXPERT_WEIGHTS, scale_mode="sqrt", min_verified_claims=3,
        )

    def scaled_legacy(company, components, reference):
        # C1, C2, C3 и C5 берутся из опубликованного среза. Меняется только масштаб C4.
        n = round(5 * components["external_facts_pressure"])
        external = [{"company_id": company, "fact_id": str(i)} for i in range(n)]
        return scorecard._compute_external_facts_component(
            external, company, headcount=staff[company], reference_headcount=reference,
            scale_mode="sqrt",
        )["value"]

    def weighted(components):
        weights = scorecard.EXPERT_WEIGHTS
        observed = {key: value for key, value in components.items() if value is not None}
        return sum(observed[k] * weights[k] for k in observed) / sum(weights[k] for k in observed)

    def add(company, cohort, coverage, components, c4_pilot, c4_observed, first, second, published=None):
        table.append({
            "company_id": company, "cohort": cohort, "total_claims": coverage["total_claims"],
            "supported": coverage["supported"], "contradicted": coverage["contradicted"],
            "declarative": coverage["declarative"],
            "verified_claims": coverage["supported"] + coverage["contradicted"],
            "status": "ok" if first is not None else "insufficient_data",
            "component_count": sum(value is not None for value in (
                components[COMPONENTS[0]], components[COMPONENTS[1]],
                components[COMPONENTS[2]], c4_pilot, components[COMPONENTS[4]])),
            "h_avg": staff.get(company), "h_med_pilot": PILOT_MEDIAN,
            "h_med_30": full_median, "h_med_observed": observed_median, "n_headcount": len(staff),
            "C1": components[COMPONENTS[0]], "C2": components[COMPONENTS[1]],
            "C3": components[COMPONENTS[2]], "C4_raw": components[COMPONENTS[3]],
            "C4_pilot": c4_pilot, "C4_observed": c4_observed, "C5": components[COMPONENTS[4]],
            "index_e_published": published, "index_e_pilot": first,
            "index_e_h_med_30": second if full_median else None,
            "index_e_observed": second,
        })
        cards[company] = (first, second)

    for row, index, c4, cohort, components in legacy_summary():
        company = row["Компания"]
        coverage = {key: int(row[column]) for key, column in (
            ("total_claims", "Всего заявлений"), ("supported", "Подтверждено"),
            ("contradicted", "Противоречит"), ("declarative", "Декларативно"),
        )}
        components[COMPONENTS[0]] = coverage["contradicted"] / (coverage["supported"] + coverage["contradicted"])
        components[COMPONENTS[1]] = coverage["declarative"] / coverage["total_claims"]
        pilot = scaled_legacy(company, components, PILOT_MEDIAN)
        scaled = scaled_legacy(company, components, observed_median)
        published = float(row[index]) if row[index] else None
        first = weighted({**components, COMPONENTS[3]: pilot}) if published is not None else None
        second = weighted({**components, COMPONENTS[3]: scaled}) if published is not None else None
        if first is not None and (round(first, 3) != published or round(pilot, 3) != float(row[c4])):
            raise ValueError(f"{company}: расчёт отличается от опубликованного")
        add(company, cohort, coverage, components, pilot, scaled, first, second, published)

    for company in EXPECTED:
        pilot = run(company, PILOT_MEDIAN)
        updated = run(company, observed_median)
        components = {key: item["value"] for key, item in pilot["components"].items()}
        external = pilot["components"][COMPONENTS[3]]
        event_rows = [event for event in events if event["company_id"] == company]
        components[COMPONENTS[3]] = scorecard._compute_external_facts_component(
            event_rows or None, company,
        )["raw_value"]
        add(company, "новый", pilot["coverage"], components, external["value"],
            updated["components"][COMPONENTS[3]]["value"], pilot["index_score"], updated["index_score"])

    if len(table) != 30 or sum(r["total_claims"] for r in table) != 1281:
        raise ValueError("Ожидалось 30 компаний и 1 281 заявление")
    write_csv("Сводка_30_компаний.csv", table)
    comparable = [(cid, first, second) for cid, (first, second) in cards.items()
                  if first is not None and second is not None]
    basis = "h_med_30" if full_median else "h_med_observed"
    correlation = [{
        "series": "устойчивость рангов", "year": "", "index_basis": basis,
        "n": len(comparable), "companies": ",".join(cid for cid, _, _ in comparable),
        "spearman": scorecard.spearman_rank_correlation(
            [first for _, first, _ in comparable], [second for _, _, second in comparable]),
        "kendall_tau_b": scorecard.kendall_tau_b(
            [first for _, first, _ in comparable], [second for _, _, second in comparable]),
    }]
    for position, denominator in enumerate(("h_med_pilot", basis)):
        inputs = [{"company_id": cid, "index_score": values[position]} for cid, values in cards.items()]
        for agency in ("RAEX", "АКРА"):
            for year in (2023, 2024, 2025, None):
                matched = scorecard.validate_index_against_ratings(
                    inputs, rating_rows, agency=agency, year=year,
                )
                correlation.append({
                    "series": agency, "year": year or "последняя из 2023-2025",
                    "index_basis": denominator, "n": matched["n"],
                    "companies": ",".join(item["company_id"] for item in matched["pairs"]),
                    "spearman": matched["spearman"], "kendall_tau_b": matched["kendall_tau_b"],
                })
    write_csv("Корреляции_30_компаний.csv", correlation)


def export_contradictions(claims, evidence):
    rows = []
    for row in read_csv(PILOT / "Пилот_295_полный_прогон.csv"):
        if row["tz_class"] == "contradicted":
            rows.append(dict(
                cohort="пилот", company_id=row["company_id"], claim_ref=row["claim_id"],
                claim_text=row["quote"], source_ref=f"{row['report_id']}, с. {row['page']}",
                evidence_url=row["evidence_source"], detail=row["reason"],
            ))
    for path in sorted(CONTROL.glob("factcheck_*.csv")):
        for row in read_csv(path):
            if row["tz_class"] == "contradicted":
                rows.append(dict(
                    cohort="контроль", company_id=row["company_id"],
                    claim_ref=f"{row['company_id']}-{row['year']}-{int(row['row_num']):03d}",
                    claim_text=row["claim_text"], source_ref=row["source_ref"],
                    evidence_url=row["evidence_url"], detail=row["rationale"],
                ))
    ids = {x["claim_id"]: (x["company_id"], x["year"], x["row_num"]) for x in
           read_csv(HERE / "Покрытие_поиска.csv")}
    new = {(str(row["company_id"]), str(row["year"]), str(row["row_num"])): row for row in claims}
    for claim_id, item in evidence.items():
        if item["raw_status"] == "false":
            row = new[ids[claim_id]]
            rows.append(dict(
                cohort="новый", company_id=row["company_id"], claim_ref=claim_id,
                claim_text=row["claim_text"], source_ref=row["source_ref"],
                evidence_url=row["evidence_url"], detail=row["rationale"],
            ))
    write_csv("Противоречия_30_компаний.csv", rows)


def main():
    assurance = scorecard.load_assurance(HERE / "assurance_30_companies.csv")
    evidence_rows = read_csv(HERE / "Доказательства_заявлений.csv")
    evidence = {row["claim_id"]: row for row in evidence_rows}
    if len(evidence) != len(evidence_rows):
        raise ValueError("Дубли в таблице новых доказательств")
    claims = evaluate_claims(assurance, evidence)
    export_contradictions(claims, evidence)
    build_summary(claims, read_csv(HERE / "headcount_30_companies.csv"), assurance,
                  read_csv(HERE / "Динамика_целей.csv"), read_csv(HERE / "Внешние_события.csv"),
                  scorecard.load_ratings(HERE / "ratings_30_companies.csv"))


if __name__ == "__main__":
    main()
