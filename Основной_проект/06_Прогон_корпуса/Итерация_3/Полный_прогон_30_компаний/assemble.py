"""Пересборка Варианта E из сохранённых доказательств и базы de3dd29."""

import csv
import json
import sys
import re
from collections import Counter, defaultdict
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
COMPONENTS = (
    "contradiction_rate", "declaration_rate", "missed_goals_rate",
    "external_facts_pressure", "disclosure_and_assurance_flag",
)


def read_csv(path, delimiter=";"):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, delimiter=delimiter))


def write_csv(name, rows, fields=None):
    with (HERE / name).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields or list(rows[0]), delimiter=";", lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: round(value, 9) if isinstance(value, float) else value
                          for key, value in row.items()} for row in rows)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def registry_quote(text):
    return " ".join(text.translate(str.maketrans("\uf0b7\uf06e\uf0a7", "•••")).split())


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


def new_claims(evidence):
    all_claims = load_claims()
    journals = {
        company: read_json(REGISTRY / "Журналы" / f"{company}.json")
        for company in EXPECTED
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
        elif row["Общая проверка"] == "Общая декларация":
            raw, basis, url = "declarative_pre_filter", "declaration", source_ref
            reason = row["Комментарий"]
        else:
            raw, url = "insufficient_evidence", ""
            basis = "archived_search" if archived.get("searches") else "pending_search"
            reason = row["Комментарий"] or archived["reason"]
        output = dict(zip(FACT_FIELDS, (
            company, original["year"], row["№"], quote, source_ref, row["E/S/G"],
            row["Общая проверка"], raw, CLASSES.get(raw, "declarative"), basis, url, reason,
        ), strict=True))
        result.append(dict(output, claim_id=claim_id, cohort="новый"))
        trace.append({
            "company_id": company, "year": original["year"], "row_num": row["№"],
            "claim_id": claim_id, "report_id": report_id, "raw_status": raw,
            "journal": original["journal"], "archived_search_count": len(archived.get("searches", ())),
            "search_ids": "|".join(archived.get("searches", ())),
            "source_review": original.get("source_review", ""),
        })
    return result, trace


def legacy_claims(registry):
    """Пилот хранит ID. Номер строки контрольной тройки не является ID реестра."""
    for row in read_csv(PILOT / "Пилот_295_полный_прогон.csv"):
        yield dict(row, cohort="пилот", raw_status=row["new_raw_status"], claim_text=row["quote"],
                   basis=row["basis"] or row["source_layer"],
                   rationale=row["reason"], evidence_url=row["evidence_source"])
    by_source = defaultdict(list)
    for item in registry.values():
        by_source[item["code"], str(item["year"]), item["pdf"], registry_quote(item["quote"])].append(item["id"])
    for path in sorted(CONTROL.glob("factcheck_*.csv")):
        for row in read_csv(path):
            key = row["company_id"], row["year"], row["source_ref"], registry_quote(row["claim_text"])
            ids = by_source[key]
            if len(ids) != 1:
                raise ValueError(f"{key[:3]}: найдено {len(ids)} строк реестра")
            yield dict(row, cohort="контроль", claim_id=ids[0])


def read_unique(name):
    rows = read_csv(HERE / name)
    result = {row["claim_id"]: row for row in rows}
    if len(rows) != len(result):
        raise ValueError(f"{name}: повтор ID")
    return result


def quantitative(text):
    # В основном реестре нет числового флага. Исключаем отдельно стоящие годы.
    return bool(re.search(r"(?<!\w)\d", re.sub(r"(?<!\d)(?:19|20)\d{2}(?!\d)", "", text)))


def check_scope(original, numeric, opinions, entry):
    """Сверка по конкретной строке заключения, независимо от наличия аудита отчёта."""
    cid = original["id"]
    report = original["source"].split(",", 1)[0]
    if (entry["original_quote"] != original["quote"] or entry["claim_pdf"] != original["pdf"]
            or entry["report_id"] != report or report not in opinions):
        raise ValueError(f"{cid}: исходное заявление или заключение изменилось")
    if (not re.fullmatch(r"p[1-9]\d*", entry["locator"])
            or entry["source_url"] != entry["claim_pdf"].split("#")[0] + "#page=" + entry["locator"][1:]
            or not entry["note"]):
        raise ValueError(f"{cid}: нет проверяемой страницы заключения")
    if entry["verified_quote"] != entry["original_quote"]:
        # Сноска из PDF иногда склеена с числом. Не допускаем иных правок проверяемого текста.
        number = entry["value"]
        footnote = entry.get("footnote", "")
        if (not re.fullmatch(r"\d{1,2}", footnote) or not entry["note"]
                or entry["original_quote"].replace(number + footnote, number, 1) != entry["verified_quote"]):
            raise ValueError(f"{cid}: недопустимая правка исходной цитаты")
    if entry["scope_status"] in {"outside", "partial", "unit_mismatch"}:
        return entry["note"]
    if entry["scope_status"] != "matched":
        raise ValueError(f"{cid}: неизвестный итог проверки охвата")
    claim = dict(id=cid, company_id=original["code"], year=original["year"], report_id=report,
                 type=original["kind"], quantitative=numeric, pdf=original["pdf"],
                 quote=entry["verified_quote"], **{k: entry[k] for k in ("metric", "unit", "perimeter", "value")})
    verdict = bridge.evaluate_claim_hybrid(
        claim, web_factcheck={"verdict": "insufficient_evidence"},
        assurance_rows=[dict(opinions[report], **entry, scope_verified=True)])
    if verdict["source_layer"] != "assured_primary_report":
        raise ValueError(f"{cid}: утверждение не прошло проверку охвата")
    return verdict["reason"] + " " + entry["note"]


def evaluate_claims(assurance, evidence):
    registry_rows = read_json(REGISTRY / "Реестр.json")
    registry = {r["id"]: r for r in registry_rows}
    fresh, trace = new_claims(evidence)
    all_rows = [*legacy_claims(registry), *fresh]
    by_id = {r["claim_id"]: r for r in all_rows}
    if len(registry) != len(registry_rows) or len(registry) != 1874 or len(by_id) != len(all_rows) or by_id.keys() - registry.keys():
        raise ValueError("Потеря, дублирование или незарегистрированная строка в карте решений")
    reviewed = read_unique("Разбор_сигналов.csv")
    entries = read_unique("Проверка_охвата.csv")
    if reviewed.keys() != {r["claim_id"] for r in all_rows if r["tz_class"] == "contradicted"}:
        raise ValueError("Не все исходные сигналы рассмотрены ровно один раз")
    if entries.keys() - {r["claim_id"] for r in all_rows if r["basis"] == "assured_primary_report"}:
        raise ValueError("В таблице охвата лишние ID")
    opinions = {r["report_id"]: r for r in assurance
                if r["assurance_type"] == "professional" and r["status"] == "yes"}
    archive = {r["claim_id"]: r["has_number"] == "да"
               for r in read_csv(PILOT / "Архивные_заявления_9_компаний.csv")}
    decisions, signals, events = [], [], set()
    for cid, original in registry.items():
        company = original["code"]
        year = original["year"]
        row = by_id.get(cid)
        numeric = archive.get(cid, quantitative(original["quote"]))
        decision = dict(company_id=company, year=year, claim_id=cid, report_id=original["source"].split(",")[0],
                        source_ref=original["pdf"], kind=original["kind"], esg_block=original["theme"],
                        quantitative=int(numeric), included=int(row is not None), original_id="", cohort="",
                        previous_status="", previous_class="", previous_basis="", raw_status="", tz_class="", basis="",
                        signal="", event_id="", reason="", verified_quote="", evidence_url="",
                        company=original["company"], quote=registry_quote(original["quote"]), supporting_fact="",
                        model_confidence=original.get("model_confidence", ""))
        decisions.append(decision)
        if row is None:
            if original["origin"] == "register" and company == "GAZP":
                decision["reason"] = "Пересказ Газпрома из расширенного реестра, вне пилота с проверенными цитатами."
            elif original["origin"] == "local":
                decision["reason"] = "Дополнительная строка реестра вне зафиксированной выборки пилота 9 компаний."
            else:
                raise ValueError(f"{cid}: неизвестная причина исключения")
            continue
        if company != row["company_id"] or year != int(row["year"]) or original["theme"] != row["esg_block"]:
            raise ValueError(f"{cid}: разошлись компания, год или тема")
        row["previous_class"] = row["tz_class"]
        old_id = f"{company}-{year}-{int(row['row_num']):03}" if "row_num" in row else cid
        decision.update(original_id=old_id, cohort=row["cohort"], previous_status=row["raw_status"],
                        previous_class=row["tz_class"], previous_basis=row["basis"])
        if row["basis"] == "assured_primary_report":
            entry = entries.get(cid)
            if entry:
                reason = check_scope(original, numeric, opinions, entry)
                row.update(rationale=reason, claim_text=entry["verified_quote"], evidence_url=entry["source_url"])
                decision["verified_quote"] = entry["verified_quote"]
                if entry["scope_status"] != "matched":
                    row.update(raw_status="partial" if entry["scope_status"] == "partial" else "insufficient_evidence",
                               basis="scope_" + entry["scope_status"])
            else:
                if original["kind"] != "результат":
                    reason = "Заверение показателя не подтверждает обязательство или декларацию."
                elif not numeric:
                    reason = "Нет подтверждённого числового показателя с проверенным охватом."
                else:
                    reason = "Нет проверенной привязки к показателю, единице и периметру в заключении."
                row.update(raw_status="insufficient_evidence", basis="scope_unverified", rationale=reason, evidence_url="")
        if cid in reviewed:
            item = reviewed[cid]
            event = item["event_id"]
            code = item["raw_status"]
            if code not in {"false", "partial", "not_due", "insufficient_evidence"} or (
                    row["raw_status"] == "partial" and code != "partial"):
                raise ValueError(f"{cid}: недопустимый пересмотр")
            if code == "false":
                if not event or event in events or (item["signal"] == "missed_goal" and original["kind"] != "обязательство"):
                    raise ValueError(f"{cid}: повтор или неверная привязка события")
                events.add(event)
                signals.append(dict(cohort=row["cohort"], company_id=company, claim_ref=cid,
                                    claim_text=registry_quote(original["quote"]), source_ref=original["pdf"],
                                    evidence_url=item["check_url"], detail=item["detail"],
                                    signal=item["signal"], event_id=event))
            row.update(raw_status=code, basis=item["signal"], rationale=item["detail"], evidence_url=item["check_url"])
            decision.update(signal=item["signal"], event_id=event)
        row["tz_class"] = CLASSES.get(row["raw_status"], "declarative")
        if row["raw_status"] in CLASSES:
            decision["supporting_fact"] = row["rationale"]
        decision.update(raw_status=row["raw_status"], tz_class=row["tz_class"], basis=row["basis"],
                        reason=row["rationale"], evidence_url=row["evidence_url"])
    for item in trace:
        item["raw_status"] = by_id[item["claim_id"]]["raw_status"]
    for company in EXPECTED:
        chunk = [{key: r[key] for key in FACT_FIELDS} for r in fresh if r["company_id"] == company]
        write_csv(f"factcheck_{company}.csv", chunk, FACT_FIELDS)
    write_csv("Покрытие_поиска.csv", trace)
    write_csv("Карта_решений.csv", decisions)
    write_csv("Противоречия_30_компаний.csv", signals)
    return all_rows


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
    cards = {}
    table = []
    goals = goals + read_csv(PILOT / "dynamics.csv")
    events = events + read_csv(PILOT / "external_facts.csv")
    reviews = read_unique("Разбор_сигналов.csv")
    goal_ids = {goal.get("goal_id") or goal.get("claim_id"): goal for goal in goals}
    if len(goal_ids) != len(goals):
        raise ValueError("Повтор цели в расчёте C3")
    for item in reviews.values():
        event = item["event_id"]
        if item["signal"] == "missed_goal" and goal_ids.get(event, {}).get("status") != "missed":
            raise ValueError(f"{event}: не найдено сопоставимое невыполненное обязательство")
        if item["signal"] == "base_change":
            goal_ids[event]["status"] = "open"

    def run(company, reference, label="tz_class"):
        size = staff.get(company)
        observations = [event for event in events if event["company_id"] == company]
        return scorecard.compute_company_scorecard(
            company, predictions=[{"label": row[label]} for row in claims if row["company_id"] == company],
            dynamics_rows=goals, external_facts=observations if size and observations else None,
            assurance_rows=assurance, headcount=size, reference_headcount=reference,
            weights=scorecard.EXPERT_WEIGHTS, scale_mode="sqrt", min_verified_claims=3,
        )

    # Восстановление прежней версии для сравнения. Её агрегаты не участвуют в новом расчёте.
    previous = {}
    for row, index, c4, cohort, values in legacy_summary():
        company = row["Компания"]
        supported, contradicted = int(row["Подтверждено"]), int(row["Противоречит"])
        values[COMPONENTS[0]] = contradicted / (supported + contradicted)
        values[COMPONENTS[1]] = int(row["Декларативно"]) / int(row["Всего заявлений"])
        published = float(row[index]) if row[index] else None
        values[COMPONENTS[3]] = min(1, values[COMPONENTS[3]] * (observed_median / staff[company]) ** 0.5)
        weights = scorecard.EXPERT_WEIGHTS
        used = [k for k, v in values.items() if v is not None]
        old_score = (sum(values[k] * weights[k] for k in used) / sum(weights[k] for k in used)
                     if published is not None else None)
        previous[company] = (cohort, published, old_score)

    for company in [*previous, *EXPECTED]:
        if company in previous:
            cohort, published, old_score = previous[company]
        else:
            cohort, published = "новый", None
            old_score = run(company, observed_median, "previous_class")["index_score"]
        pilot = run(company, PILOT_MEDIAN)
        updated = run(company, observed_median)
        cov = updated["coverage"]
        components = updated["components"]
        c1, c2, c3, c4, c5 = [components[k]["value"] for k in COMPONENTS]
        first, second = pilot["index_score"], updated["index_score"]
        count = updated["available_components"]
        reasons = []
        if cov["verified_claims"] < updated["min_verified_claims"]:
            reasons.append(f"Проверено S+C {cov['verified_claims']} из необходимых 3")
        if count < updated["min_components_required"]:
            reasons.append(f"Доступно компонентов {count} из необходимых 3")
        missed = sum(r["company_id"] == company and r["basis"] == "missed_goal" for r in claims)
        table.append({
            "company_id": company, "cohort": cohort, "total_claims": cov["total_claims"],
            "supported": cov["supported"], "contradicted": cov["contradicted"],
            "declarative": cov["declarative"], "verified_claims": cov["verified_claims"],
            "status": updated["status"], "component_count": count,
            "h_avg": staff.get(company), "h_med_pilot": PILOT_MEDIAN,
            "h_med_30": full_median, "h_med_observed": observed_median, "n_headcount": len(staff),
            "C1": c1, "C2": c2, "C3": c3, "C4_raw": components[COMPONENTS[3]]["raw_value"],
            "C4_pilot": pilot["components"][COMPONENTS[3]]["value"], "C4_observed": c4, "C5": c5,
            "index_e_published": published, "index_e_pilot": first,
            "index_e_h_med_30": second if full_median else None,
            "index_e_observed": second, "index_e_previous": old_score,
            "reason": ". ".join(reasons), "missed_goals": missed,
            "fact_conflicts": cov["contradicted"] - missed,
        })
        cards[company] = (first, second)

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
        for agency in ("RAEX", "АКРА", "Эксперт РА"):
            for year in (2023, 2024, 2025, None):
                matched = scorecard.validate_index_against_ratings(
                    inputs, rating_rows, agency=agency, year=year,
                )
                correlation.append({
                    "series": agency, "year": year or "последняя из 2023-2025",
                    "index_basis": denominator, "n": matched["n"],
                    "companies": ",".join(item["company_id"] for item in matched["pairs"]),
                    "spearman": matched["spearman"] if matched["n"] >= 3 else None,
                    "kendall_tau_b": matched["kendall_tau_b"] if matched["n"] >= 3 else None,
                })
    write_csv("Корреляции_30_компаний.csv", correlation)
    return table


def classification_metrics(sample, reference, predictions):
    labels = ("supported", "contradicted", "declarative")
    codes = dict(zip(("подтверждено", "противоречит фактам", "декларативно"), labels, strict=True))
    if len({r["claim_id"] for r in sample}) != len(sample):
        raise ValueError("Повтор в контрольной выборке")
    matrix = Counter((codes[r[reference]], predictions[r["claim_id"]]) for r in sample)
    if not sample or any(pred not in labels for _, pred in matrix):
        raise ValueError("Неполная классификация")
    metrics = {"Accuracy": sum(matrix[k, k] for k in labels) / len(sample)}
    f1 = []
    for k in labels:
        actual = sum(matrix[k, j] for j in labels)
        predicted = sum(matrix[j, k] for j in labels)
        tp = matrix[k, k]
        metrics[f"Precision ({k})"] = tp / predicted if predicted else None
        metrics[f"Recall ({k})"] = tp / actual if actual else None
        metrics[f"F1 ({k})"] = 2 * tp / (actual + predicted) if actual + predicted else None
        f1.append(metrics[f"F1 ({k})"])
        metrics[f"Матрица ({k}), прогноз S/C/D"] = "/".join(str(matrix[k, j]) for j in labels)
    metrics["Macro-F1"] = sum(f1) / len(labels) if None not in f1 else None
    return metrics


def quality(claims, table):
    """Сравнение сохранённых решений, без восстановления предсказаний по эталонным меткам."""
    humans = ITERATION / "Материалы_Егора_Дровосекова"
    samples = [
        ("Модельная разметка 150", ITERATION / "Оценка_эталона_150" / "gold_150_v2.csv", "gold_label", 150),
        ("Одна человеческая оценка на строку, 80", humans / "Проверка_80_заявлений_люди.csv", "оценка_человека", 80),
        ("Большинство трёх людей, 30", humans / "Межэкспертная_каппа_3_человека_30.csv", "итог_люди_3", 30),
    ]
    output = []

    def record(section, group, key, value, note):
        output.append({"раздел": section, "срез": group, "показатель": key, "значение": value, "комментарий": note})

    for version, field in (("Текущая", "tz_class"), ("Архив 25451259", "previous_class")):
        predictions = {r["claim_id"]: r[field] for r in claims}
        for group, path, reference, expected in samples:
            sample = read_csv(path)
            if len(sample) != expected:
                raise ValueError(f"{path.name}: изменился объём выборки")
            for key, value in classification_metrics(sample, reference, predictions).items():
                record(version, group, key, value, "Диагностика. Независимая двойная разметка 150 строк отсутствует.")
    for theme in ["E", "S", "G", "Всего"]:
        rows = [r for r in claims if theme == "Всего" or r["esg_block"] == theme]
        counts = Counter(r["tz_class"] for r in rows)
        record("Корпус", theme, "Всего / S / C / D",
               f"{len(rows)} / {counts['supported']} / {counts['contradicted']} / {counts['declarative']}",
               "D включает неустановленные статусы. Подробности в Карта_решений.csv.")
    for code, n in sorted(Counter(r["raw_status"] for r in claims).items()):
        record("Корпус", "Статусы", code, n, "До приведения к трём классам.")
    for key in ("missed_goals", "fact_conflicts"):
        record("Корпус", "Класс C", key, sum(r[key] for r in table), "По отдельным заявлениям, повтор цели снят.")
    for field in ("index_e_observed", "index_e_previous"):
        values = [r[field] for r in table if r[field] is not None]
        record("Индекс", field, "Компаний с индексом", len(values), "Минимум три S+C и три доступных компонента.")
        record("Индекс", field, "Медиана", median(values) if values else None, "Только компании с индексом.")
    write_csv("Метрики_качества_и_статистика_30_компаний.csv", output)


def main():
    assurance = scorecard.load_assurance(HERE / "assurance_30_companies.csv")
    claims = evaluate_claims(assurance, read_unique("Доказательства_заявлений.csv"))
    table = build_summary(claims, read_csv(HERE / "headcount_30_companies.csv"), assurance,
                          read_csv(HERE / "Динамика_целей.csv"), read_csv(HERE / "Внешние_события.csv"),
                          scorecard.load_ratings(HERE / "ratings_30_companies.csv"))
    quality(claims, table)


if __name__ == "__main__":
    main()
