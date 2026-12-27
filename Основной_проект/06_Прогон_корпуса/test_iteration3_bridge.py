"""Unit and integration tests for iteration3_bridge.py."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import iteration3_acceptance  # noqa: E402
import iteration3_bridge  # noqa: E402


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


def _write_csv(path: Path, header: list[str], rows: list[list[str]]) -> Path:
    lines = [";".join(header)]
    for row in rows:
        lines.append(";".join(row))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return path


class Iteration3BridgeTests(unittest.TestCase):
    def test_pr18_contradiction_chmf_2023_012_from_company_report_fact(self):
        claim = {
            "claim_id": "CHMF-2023-012",
            "company_id": "CHMF",
            "report_id": "CHMF-2023-ОУР",
            "page": 45,
            "type": "обязательство",
            "quantitative": True,
            "quote": "Цель: достичь 0 смертельных случаев на производстве к 2025 году.",
        }
        external_facts = {
            "F-CHMF-001": {
                "fact_id": "F-CHMF-001",
                "company_id": "CHMF",
                "legal_entity": "ПАО Северсталь",
                "inn": "3528000597",
                "event_date": "2024-12-31",
                "event_period": "2024",
                "publication_date": "2025-04-01",
                "source_type": "company_report",
                "publisher": "ПАО Северсталь",
                "source_url": "https://example.org/chmf-2024-our.pdf",
                "locator": "p52, таблица травматизма",
                "excerpt": "В 2024 году на предприятиях группы зафиксировано 3 смертельных случая.",
                "fact_status": "verified",
            }
        }
        claim_links = {
            "CHMF-2023-012": [
                {
                    "claim_id": "CHMF-2023-012",
                    "fact_id": "F-CHMF-001",
                    "relation": "contradicts",
                    "reason": "В 2024 году зафиксированы 3 смертельных случая при цели 0.",
                }
            ]
        }

        result = iteration3_bridge.evaluate_claim_hybrid(
            claim,
            external_facts=external_facts,
            claim_links=claim_links,
        )
        self.assertEqual(result["label"], "contradicted")
        self.assertEqual(result["raw_status"], "false")
        self.assertEqual(result["source_layer"], "local_facts")
        self.assertTrue(result["pdf_raster_required"])
        self.assertFalse(result["needs_web_search"])
        self.assertEqual(
            result["evidence"],
            [{"source": "https://example.org/chmf-2024-our.pdf", "locator": "p52, таблица травматизма"}],
        )

    def test_self_confirmation_prohibited_for_company_report_supports(self):
        claim = {
            "claim_id": "NORN-2024-001",
            "company_id": "NORN",
            "report_id": "NORN-2024-ОУР",
            "page": 18,
            "type": "результат",
            "quantitative": True,
            "quote": "Выбросы SO2 снизились на 20% в 2024 году.",
        }
        external_facts = {
            "F-NORN-SELF": {
                "fact_id": "F-NORN-SELF",
                "source_type": "company_report",
                "publisher": "ПАО ГМК Норильский никель",
                "source_url": "https://example.org/norn-2024-our.pdf",
                "locator": "p18",
                "excerpt": "Выбросы SO2 снизились на 20%.",
                "fact_status": "verified",
            }
        }
        claim_links = {
            "NORN-2024-001": [
                {
                    "claim_id": "NORN-2024-001",
                    "fact_id": "F-NORN-SELF",
                    "relation": "supports",
                    "reason": "Повтор данных самого отчёта компании.",
                }
            ]
        }

        result = iteration3_bridge.evaluate_claim_hybrid(
            claim,
            external_facts=external_facts,
            claim_links=claim_links,
        )
        self.assertEqual(result["label"], "not_researched")
        self.assertEqual(result["raw_status"], "not_researched")
        self.assertTrue(result["needs_web_search"])

    def test_independent_external_fact_supports(self):
        claim = {
            "claim_id": "RUAL-2024-003",
            "company_id": "RUAL",
            "report_id": "RUAL-2024-ОУР",
            "page": 22,
            "type": "результат",
            "quantitative": True,
            "quote": "Отчётность о выбросах парниковых газов прошла независимое заверение.",
        }
        external_facts = {
            "F-RUAL-IND": {
                "fact_id": "F-RUAL-IND",
                "source_type": "assurance_statement",
                "publisher": "Независимый аудитор",
                "source_url": "https://example.org/rusal-assurance-2024.pdf",
                "locator": "раздел 2, стр. 3",
                "excerpt": "Подтверждены показатели Scope 1 и Scope 2 за 2024 год.",
                "fact_status": "verified",
            }
        }
        claim_links = {
            "RUAL-2024-003": [
                {
                    "claim_id": "RUAL-2024-003",
                    "fact_id": "F-RUAL-IND",
                    "relation": "supports",
                    "reason": "Независимое аудиторское заключение подтверждает раскрытие.",
                }
            ]
        }

        result = iteration3_bridge.evaluate_claim_hybrid(
            claim,
            external_facts=external_facts,
            claim_links=claim_links,
        )
        self.assertEqual(result["label"], "supported")
        self.assertEqual(result["raw_status"], "true")
        self.assertEqual(result["source_layer"], "local_facts")
        self.assertFalse(result["pdf_raster_required"])
        self.assertFalse(result["needs_web_search"])

    def test_dynamics_achieved_and_missed(self):
        claim_ok = {
            "claim_id": "PHOR-2023-004",
            "report_id": "PHOR-2023-ОУР",
            "page": 12,
            "type": "обязательство",
            "quantitative": True,
            "quote": "Снизить удельное водопотребление к 2024 году на 5%.",
        }
        claim_fail = {
            "claim_id": "TATN-2023-007",
            "report_id": "TATN-2023-ОУР",
            "page": 31,
            "type": "обязательство",
            "quantitative": True,
            "quote": "Довести утилизацию ПНГ до 98% к 2024 году.",
        }
        dynamics = {
            "PHOR-2023-004": {
                "claim_id": "PHOR-2023-004",
                "status": "achieved",
                "reason": "Фактическое снижение составило 6.4% по сопоставимой базе.",
                "source_url": "https://example.org/phor-2024.pdf",
                "locator": "p19",
            },
            "TATN-2023-007": {
                "claim_id": "TATN-2023-007",
                "status": "missed",
                "reason": "Фактический уровень составил 95.1% при пороге 98%.",
                "source_url": "https://example.org/tatn-2024.pdf",
                "locator": "p40",
            },
        }

        res_ok = iteration3_bridge.evaluate_claim_hybrid(claim_ok, dynamics=dynamics)
        self.assertEqual(res_ok["label"], "supported")
        self.assertEqual(res_ok["raw_status"], "true")
        self.assertEqual(res_ok["source_layer"], "local_dynamics")
        self.assertFalse(res_ok["needs_web_search"])

        res_fail = iteration3_bridge.evaluate_claim_hybrid(claim_fail, dynamics=dynamics)
        self.assertEqual(res_fail["label"], "contradicted")
        self.assertEqual(res_fail["raw_status"], "false")
        self.assertEqual(res_fail["source_layer"], "local_dynamics")
        self.assertTrue(res_fail["pdf_raster_required"])
        self.assertFalse(res_fail["needs_web_search"])

    def test_pure_declaration_filtered_while_verifiable_declarations_kept(self):
        pure_decl = {
            "claim_id": "GAZP-2024-001",
            "report_id": "GAZP-2024-ОУР",
            "page": 5,
            "type": "декларация",
            "quantitative": False,
            "quote": "Мы привержены принципам устойчивого развития.",
        }
        practice_decl = {
            "claim_id": "GAZP-2024-002",
            "report_id": "GAZP-2024-ОУР",
            "page": 14,
            "type": "декларация",
            "quantitative": False,
            "quote": "Экологическая политика компании распространяется на всех подрядчиков.",
            "decision": {"iteration3": {"basis": "practice", "reason": "Проверяемый охват политики"}},
        }
        incident_decl = {
            "claim_id": "GAZP-2024-003",
            "report_id": "GAZP-2024-ОУР",
            "page": 29,
            "type": "декларация",
            "quantitative": False,
            "quote": "За 2024 год существенных аварий на объектах не допущено.",
            "decision": {"iteration3": {"basis": "incident", "reason": "Утверждение об отсутствии аварий"}},
        }
        assurance_decl = {
            "claim_id": "GAZP-2024-004",
            "report_id": "GAZP-2024-ОУР",
            "page": 80,
            "type": "декларация",
            "quantitative": False,
            "quote": "Отчёт прошёл общественное заверение РСПП.",
            "decision": {"iteration3": {"basis": "assurance", "reason": "Заявлено общественное заверение"}},
        }

        self.assertTrue(iteration3_bridge.is_pure_declaration(pure_decl))
        self.assertFalse(iteration3_bridge.is_pure_declaration(practice_decl))
        self.assertFalse(iteration3_bridge.is_pure_declaration(incident_decl))
        self.assertFalse(iteration3_bridge.is_pure_declaration(assurance_decl))

        pure_res = iteration3_bridge.evaluate_claim_hybrid(pure_decl)
        self.assertEqual(pure_res["label"], "declarative")
        self.assertEqual(pure_res["raw_status"], "declarative_pre_filter")
        self.assertFalse(pure_res["needs_web_search"])
        self.assertEqual(pure_res["evidence"], [{"source": "GAZP-2024-ОУР", "locator": "p5"}])

        practice_res = iteration3_bridge.evaluate_claim_hybrid(practice_decl)
        self.assertEqual(practice_res["label"], "not_researched")
        self.assertTrue(practice_res["needs_web_search"])

    def test_web_factcheck_priority_and_mapping(self):
        decl = {"claim_id": "C-DECL", "type": "декларация", "quantitative": False}
        non_decl = {"claim_id": "C-RES", "type": "результат", "quantitative": True}

        self.assertEqual(iteration3_bridge.map_verdict_to_tz_class("true"), ("supported", "verified_true"))
        self.assertEqual(iteration3_bridge.map_verdict_to_tz_class("false"), ("contradicted", "verified_false"))
        self.assertEqual(iteration3_bridge.map_verdict_to_tz_class("partial"), ("partial", "open_partial"))
        self.assertEqual(
            iteration3_bridge.map_verdict_to_tz_class("insufficient_evidence"),
            ("insufficient_evidence", "open_insufficient_evidence"),
        )
        self.assertEqual(
            iteration3_bridge.map_verdict_to_tz_class("not_verifiable", decl),
            ("insufficient_evidence", "open_insufficient_evidence"),
        )
        self.assertEqual(
            iteration3_bridge.map_verdict_to_tz_class("not_verifiable", non_decl),
            ("insufficient_evidence", "open_insufficient_evidence"),
        )
        self.assertEqual(iteration3_bridge.map_verdict_to_tz_class("not_due"), ("not_due", "open_not_due"))
        self.assertEqual(
            iteration3_bridge.map_verdict_to_tz_class("not_researched"),
            ("not_researched", "open_not_researched"),
        )

        wf_result = iteration3_bridge.evaluate_claim_hybrid(
            non_decl,
            web_factcheck={
                "verdict": "false",
                "reason": "Найдено постановление Росприроднадзора о штрафе за 2024 год.",
                "evidence": [{"source": "https://rpn.gov.ru/case/1", "locator": "постановление #1"}],
                "search_log_ref": "logs/search_001.json",
                "review_level": "text_layer",
            },
        )
        self.assertEqual(wf_result["label"], "contradicted")
        self.assertEqual(wf_result["raw_status"], "false")
        self.assertTrue(wf_result["pdf_raster_required"])
        self.assertFalse(wf_result["needs_web_search"])
        self.assertEqual(wf_result["search_log_ref"], "logs/search_001.json")

    def test_context_facts_attached_when_web_search_needed(self):
        claim = {
            "claim_id": "ROSN-2024-010",
            "report_id": "ROSN-2024-ОУР",
            "page": 60,
            "type": "результат",
            "quantitative": True,
            "quote": "Объём разливов нефти снизился на 12%.",
        }
        external_facts = {
            "F-CTX-1": {
                "fact_id": "F-CTX-1",
                "source_type": "media",
                "source_url": "https://example.org/news",
                "locator": "абзац 2",
                "excerpt": "Инцидент в дочернем обществе за иной период.",
            }
        }
        claim_links = {
            "ROSN-2024-010": [
                {
                    "claim_id": "ROSN-2024-010",
                    "fact_id": "F-CTX-1",
                    "relation": "context",
                    "reason": "Тематическая подсказка для проверки периметра.",
                }
            ]
        }

        result = iteration3_bridge.evaluate_claim_hybrid(
            claim,
            external_facts=external_facts,
            claim_links=claim_links,
        )
        self.assertEqual(result["label"], "not_researched")
        self.assertTrue(result["needs_web_search"])
        self.assertEqual(len(result["context_facts"]), 1)
        self.assertEqual(result["context_facts"][0]["fact_id"], "F-CTX-1")

    def test_csv_loaders_utf8_bom_and_semicolon(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            facts_path = _write_csv(
                root / "external_facts.csv",
                [
                    "fact_id", "company_id", "legal_entity", "inn", "event_date", "event_period",
                    "publication_date", "source_type", "publisher", "source_url", "locator", "excerpt", "fact_status",
                ],
                [
                    [
                        "F-1", "CHMF", "ПАО Северсталь", "3528000597", "2024-12-31", "2024",
                        "2025-03-01", "company_report", "Северсталь", "https://example.org/chmf.pdf",
                        "p52", "3 смертельных случая", "verified",
                    ]
                ],
            )
            links_path = _write_csv(
                root / "claim_fact_links.csv",
                ["claim_id", "fact_id", "relation", "reason"],
                [["CHMF-2023-012", "F-1", "contradicts", "Противоречие по числу смертельных случаев"]],
            )
            dyn_path = _write_csv(
                root / "dynamics.csv",
                ["claim_id", "status", "reason", "source_url", "locator"],
                [["PHOR-2023-004", "achieved", "Цель достигнута", "https://example.org/phor.pdf", "p10"]],
            )

            facts = iteration3_bridge.load_external_facts(facts_path)
            links = iteration3_bridge.load_claim_fact_links(links_path)
            dynamics = iteration3_bridge.load_dynamics_verdicts(dyn_path)

            self.assertIn("F-1", facts)
            self.assertEqual(facts["F-1"]["locator"], "p52")
            self.assertEqual(links["CHMF-2023-012"][0]["relation"], "contradicts")
            self.assertEqual(dynamics["PHOR-2023-004"]["status"], "achieved")

    def test_acceptance_validator_compatibility_and_cli(self):
        companies = iteration3_acceptance.PILOT_COMPANIES
        registry = {f"{company}-2024-ОУР": (company, 120) for company in companies}

        claims = []
        gold = []
        external_facts = {
            "F-CONTR": {
                "fact_id": "F-CONTR",
                "source_type": "company_report",
                "source_url": "https://example.org/chmf-2024.pdf",
                "locator": "p52",
                "excerpt": "3 смертельных случая в 2024 году",
                "fact_status": "verified",
            },
            "F-SUP": {
                "fact_id": "F-SUP",
                "source_type": "regulator_notice",
                "source_url": "https://example.org/rpn-ok.pdf",
                "locator": "стр. 1",
                "excerpt": "Подтверждение отсутствия превышений",
                "fact_status": "verified",
            },
        }
        claim_links = {}
        dynamics = {}
        web_factchecks = {}

        for idx, company in enumerate(companies):
            claim_id = f"{company}-2024-001"
            if idx % 3 == 0:
                claim = {
                    "claim_id": claim_id,
                    "company_id": company,
                    "report_id": f"{company}-2024-ОУР",
                    "page": 10 + idx,
                    "type": "результат",
                    "quantitative": True,
                    "quote": f"Показатель выбросов {company} подтверждён в 2024 году.",
                }
                claim_links[claim_id] = [
                    {"claim_id": claim_id, "fact_id": "F-SUP", "relation": "supports", "reason": "Регулятор"}
                ]
                gold_label = "supported"
            elif idx % 3 == 1:
                claim = {
                    "claim_id": claim_id,
                    "company_id": company,
                    "report_id": f"{company}-2024-ОУР",
                    "page": 10 + idx,
                    "type": "декларация",
                    "quantitative": False,
                    "quote": f"{company} стремится к лидерству в области ESG.",
                }
                gold_label = "declarative"
            else:
                claim = {
                    "claim_id": claim_id,
                    "company_id": company,
                    "report_id": f"{company}-2024-ОУР",
                    "page": 10 + idx,
                    "type": "обязательство",
                    "quantitative": True,
                    "quote": f"Цель {company}: 0 смертельных случаев к 2025 году.",
                }
                claim_links[claim_id] = [
                    {"claim_id": claim_id, "fact_id": "F-CONTR", "relation": "contradicts", "reason": "3 случая"}
                ]
                gold_label = "contradicted"

            claims.append(claim)
            gold.append({
                "claim_id": claim["claim_id"],
                "company_id": claim["company_id"],
                "report_id": claim["report_id"],
                "page": claim["page"],
                "quote": claim["quote"],
                "annotations": [
                    {"annotator_id": "a", "label": gold_label},
                    {"annotator_id": "b", "label": gold_label},
                ],
                "gold_label": gold_label,
                "gold_reason": "Согласовано двумя экспертами.",
                "evidence": [{"source": "fixture.csv", "locator": f"row {idx + 1}"}],
            })

        # Add one open researched claim to verify RESEARCHED_OPEN compatibility too.
        open_claim = {
            "claim_id": "SIBR-2024-099",
            "company_id": "SIBR",
            "report_id": "SIBR-2024-ОУР",
            "page": 77,
            "type": "результат",
            "quantitative": True,
            "quote": "Переработка вторичного сырья увеличилась.",
        }
        claims.append(open_claim)
        web_factchecks["SIBR-2024-099"] = {
            "verdict": "insufficient_evidence",
            "reason": "Публичных сопоставимых данных недостаточно.",
            "evidence": [{"source": "logs/sibr.json", "locator": "query 1"}],
            "search_log_ref": "logs/sibr.json",
        }

        predictions, stats = iteration3_bridge.evaluate_claims_batch(
            claims,
            external_facts=external_facts,
            claim_links=claim_links,
            dynamics=dynamics,
            web_factchecks=web_factchecks,
        )
        self.assertEqual(stats["total_claims"], 10)
        self.assertEqual(stats["closed_locally"], 6)
        self.assertEqual(stats["declarative_filtered"], 3)
        self.assertEqual(stats["closed_by_web_factcheck"], 1)
        self.assertEqual(stats["needs_web_search"], 0)
        self.assertEqual(stats["pdf_raster_required"], 3)

        submission = {
            "annotation_protocol": PROTOCOL,
            "gold": gold,
            "predictions": predictions,
            "pilot": {
                "claims": claims,
                "companies": [
                    {
                        "company_id": company,
                        "inventory_ref": "inventory.json",
                        "run_log_ref": "run.json",
                        "index_ref": "index.json",
                    }
                    for company in companies
                ],
                "case": {
                    "claim_id": claims[2]["claim_id"],
                    "explanation": "Локальное противоречие по цели травматизма.",
                    "review_ref": "review.json",
                },
            },
        }

        report = iteration3_acceptance.evaluate(submission, registry)
        self.assertTrue(report["provisional_metrics_ready"])
        self.assertTrue(report["pilot_structurally_ready"])
        self.assertTrue(report["pilot"]["traceable_contradiction_case_present"])
        self.assertEqual(report["pilot"]["companies_ready"], len(companies))
        self.assertEqual(report["strict_all_gold"]["macro_f1"], 1.0)

        # Verify CLI end-to-end execution with JSON and CSV inputs.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claims_file = root / "claims.json"
            claims_file.write_text(json.dumps({"claims": claims[:3]}, ensure_ascii=False), encoding="utf-8")
            facts_file = _write_csv(
                root / "external_facts.csv",
                ["fact_id", "source_type", "source_url", "locator", "excerpt", "fact_status"],
                [
                    ["F-SUP", "regulator_notice", "https://example.org/rpn-ok.pdf", "стр. 1", "OK", "verified"],
                    ["F-CONTR", "company_report", "https://example.org/chmf-2024.pdf", "p52", "3", "verified"],
                ],
            )
            links_file = _write_csv(
                root / "claim_fact_links.csv",
                ["claim_id", "fact_id", "relation", "reason"],
                [
                    [claims[0]["claim_id"], "F-SUP", "supports", "Подтверждено"],
                    [claims[2]["claim_id"], "F-CONTR", "contradicts", "Опровергнуто"],
                ],
            )
            out_file = root / "predictions.json"

            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                exit_code = iteration3_bridge.main([
                    str(claims_file),
                    "--external-facts", str(facts_file),
                    "--claim-links", str(links_file),
                    "-o", str(out_file),
                ])

            self.assertEqual(exit_code, 0)
            cli_stats = json.loads(stdout.getvalue())
            self.assertEqual(cli_stats["closed_locally"], 2)
            self.assertEqual(cli_stats["declarative_filtered"], 1)
            written_preds = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(len(written_preds), 3)
            self.assertEqual([p["label"] for p in written_preds], ["supported", "declarative", "contradicted"])

    def test_isae3000_requires_exact_claim_and_audited_indicator(self):
        assured_claim = {
            "claim_id": "SIBR-2024-010",
            "company_id": "SIBR",
            "report_id": "SIBR-2024-ИО",
            "page": 88,
            "type": "результат",
            "quantitative": True,
            "quote": "Объём обучения сотрудников в 2024 году составил 5,3 млн человеко-часов.",
        }
        unassured_claim = {
            "claim_id": "ROSN-2025-001",
            "company_id": "ROSN",
            "report_id": "ROSN-2025-ИО",
            "page": 18,
            "type": "результат",
            "quantitative": True,
            "quote": "Выполнено 120 тыс. часов обучения в 2025 году.",
        }
        assurance_rows = [
            {
                "company_id": "SIBR",
                "report_id": "SIBR-2024-ИО",
                "year": 2024,
                "assurance_type": "professional",
                "assurer": "АО «Кэпт»",
                "status": "yes",
                "locator": "p210",
            },
            {
                "company_id": "ROSN",
                "report_id": "ROSN-2025-ИО",
                "year": 2025,
                "assurance_type": "professional",
                "assurer": "",
                "status": "no",
                "locator": "p68",
            },
        ]
        web_insuff = {"verdict": "insufficient_evidence", "reason": "Внешний пресс-релиз не найден."}

        assured_claim.update(year=2024, pdf="https://example.org/SIBR.pdf#page=88",
                             metric="Объём обучения", perimeter="сотрудников",
                             value="5,3", unit="млн человеко-часов")

        def evaluate(claim, opinion, verdict=web_insuff):
            return iteration3_bridge.evaluate_claim_hybrid(
                claim, web_factcheck=verdict, assurance_rows=[opinion]
            )

        self.assertEqual(evaluate(assured_claim, assurance_rows[0])["label"], "insufficient_evidence")
        opinion = dict(assurance_rows[0], claim_id=assured_claim["claim_id"],
                       claim_pdf=assured_claim["pdf"], verified_quote=assured_claim["quote"],
                       source_url="https://example.org/SIBR.pdf#page=210", scope_verified=True,
                       scope_quote="Объём обучения сотрудников, млн человеко-часов.",
                       metric="Объём обучения", perimeter="сотрудников", value="5,3", unit="млн человеко-часов")
        for delta in [{"type": "обязательство"}, {"type": "декларация"}, {"quantitative": False},
                      {"perimeter": "подрядчиков"}, {"unit": "тыс. человеко-часов"},
                      {"value": "5,32"}, {"year": 2025}, {"report_id": "SIBR-2024-ОУР"},
                      {"pdf": "https://example.org/other.pdf#page=88"}]:
            with self.subTest(claim=delta):
                self.assertEqual(evaluate(dict(assured_claim, **delta), opinion)["label"], "insufficient_evidence")
        for delta in [{"claim_id": "other"}, {"assurance_type": "public"}, {"scope_verified": False},
                      {"status": "unknown"}, {"scope_quote": "Объём обучения подрядчиков, млн человеко-часов."},
                      {"locator": ""}, {"source_url": "https://example.org/SIBR.pdf#page=12"}]:
            with self.subTest(opinion=delta):
                self.assertEqual(evaluate(assured_claim, dict(opinion, **delta))["label"], "insufficient_evidence")
        for verdict in ("partial", "not_due", "false"):
            self.assertEqual(evaluate(assured_claim, opinion, {"verdict": verdict})["raw_status"], verdict)
        res_assured = evaluate(assured_claim, opinion)
        self.assertEqual(res_assured["label"], "supported")
        self.assertEqual(res_assured["source_layer"], "assured_primary_report")

        res_unassured = iteration3_bridge.evaluate_claim_hybrid(
            unassured_claim, web_factcheck=web_insuff, assurance_rows=assurance_rows
        )
        self.assertEqual(res_unassured["label"], "insufficient_evidence")
        self.assertEqual(res_unassured["source_layer"], "web_factcheck")


if __name__ == "__main__":
    unittest.main()
