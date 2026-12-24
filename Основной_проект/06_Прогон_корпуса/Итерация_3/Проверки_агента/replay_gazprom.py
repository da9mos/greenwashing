"""Воспроизведение контрольной выборки из шести цитат Газпрома по сохранённым архивным записям.

Запуск из корня клона репозитория:
python -X utf8 -B "Основной_проект/06_Прогон_корпуса/Итерация_3/Проверки_агента/replay_gazprom.py" --output "rerun_gazprom"
"""

import argparse
from collections import Counter
import csv
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


YEARS = ("2023", "2024", "2025")
REPORT_IDS = ("GAZP-2023-ЭО", "GAZP-2024-ОУР", "GAZP-2025-ОУР")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def require(condition, context):
    if not condition:
        raise ValueError(context)


def invoke(command):
    result = subprocess.run([str(x) for x in command], capture_output=True, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(f"{result.args}: {result.stdout} {result.stderr}")
    return result.stdout


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.reader(stream, delimiter=";"))


def _rel_or_str(value, root):
    if not isinstance(value, Path):
        return value
    try:
        return str(value.relative_to(root))
    except ValueError:
        return str(value)


def replay_factcheck(factcheck, published, root, output):
    reports = {}
    operations = []

    def cli(*args):
        response = json.loads(invoke([sys.executable, "-X", "utf8", "-B", factcheck, *args]))
        operations.append({
            "command": args[0],
            "arguments": [_rel_or_str(v, root) for v in args[1:]],
            "result": response if args[0] != "next" else {"queued": len(response)},
        })
        return response

    for year, report_id in zip(YEARS, REPORT_IDS):
        original = published / year
        year_output = output / "factcheck" / year
        run = year_output / "run"
        manifest = read(original / "run" / "manifest.json")
        for field in ("input.json", "plan.json", "prompt.md"):
            require(file_hash(original / "run" / field) == manifest["files"][field], field)
        require(file_hash(original / "run" / "manifest.json") ==
                (original / "run" / "manifest.sha256").read_text(encoding="utf-8").strip(), "manifest SHA")
        require(file_hash(original / "input.json") == manifest["files"]["input.json"], f"{year} input SHA")
        # Replay the frozen policy. New prepare runs require evidence absent from the archive.
        (run / "results").mkdir(parents=True)
        for name in ("input.json", "plan.json", "prompt.md", "manifest.json", "manifest.sha256"):
            shutil.copyfile(original / "run" / name, run / name)
        cli("next", run)
        paths = sorted((original / "responses").glob("*.json"))
        for response in paths:
            checkpoint = original / "run" / "results" / response.name
            require(file_hash(checkpoint) == checkpoint.with_suffix(".sha256").read_text().strip(),
                    f"{checkpoint.name} stored SHA")
            require(read(response) == read(checkpoint), f"{response.name} response differs from checkpoint")
            cli("ingest", run, response)
            require(file_hash(run / "results" / checkpoint.name) == file_hash(checkpoint),
                    f"{checkpoint.name} replay SHA")
        require(not cli("next", run), f"{year} unfinished")
        check = cli("check", run)
        require(check["total"] == check["valid_checkpoints"], f"{year} incomplete checkpoints")
        target = year_output / "export"
        cli("export", run, target)
        original_export = original / ("export_r3" if year == "2023" else "export_r2")
        for name in ("claims.json", "summary.json"):
            require(file_hash(target / name) == file_hash(original_export / name), f"{year} {name} differs")
        historical_csv = csv_rows(original_export / "claims.csv")
        current_csv = csv_rows(target / "claims.csv")
        old_fields = len(historical_csv[0])
        require([row[:old_fields] for row in current_csv] == historical_csv, f"{year} CSV shared fields differ")
        require(current_csv[0][old_fields:] in ([], ["sources"]), f"{year} unexpected new CSV columns")
        reports[report_id] = {"accepted_revisions": len(paths), "last": read(target / "claims.json")["claims"]}
    write(output / "factcheck_cli.json", operations)
    return reports


def verify_journals(project, published, reports):
    provenance = read(published / "provenance.json")
    source_roots = [published / "journal"]
    for directory in provenance["prior_native_journal_roots"]:
        source_roots.append(project / directory.split("/Основной_проект/", 1)[1])
    recorded_hashes = Counter()
    for field in ("fresh_native_journals", "current_assessments", "all_ten_parent_assessments"):
        for item in provenance[field]:
            path = project / item["path"].split("/Основной_проект/", 1)[1]
            require(file_hash(path) == item["sha256"], f"Published provenance SHA differs for {path.name}")
            recorded_hashes[field] += 1
    journal_refs = []
    for report_id, data in reports.items():
        for row in data["last"]:
            packet = row["assessment"]
            for kind in ("sources", "searches"):
                for entry in packet[kind]:
                    match = re.search(r"journal[/\\]([^\s;]+\.json)", entry["tool_ref"])
                    token = re.search(r"\bturn\d+(?:search|view|find|open|click)\d+\b", entry["tool_ref"])
                    resolution = []
                    if match:
                        for directory in source_roots:
                            path = directory / match[1]
                            if path.is_file():
                                resolution.append({
                                    "path": str(path.relative_to(project)),
                                    "sha256": file_hash(path),
                                    "token_present": bool(token and token[0] in path.read_text(encoding="utf-8-sig")),
                                })
                    journal_refs.append({
                        "report_id": report_id,
                        "claim_id": row["id"],
                        "kind": kind,
                        "entry_id": entry["id"],
                        "tool_ref": entry["tool_ref"],
                        "candidates": resolution,
                    })
    return {
        "recorded_hashes": recorded_hashes,
        "references": journal_refs,
        "with_referenced_file": sum(bool(item["candidates"]) for item in journal_refs),
        "with_token_in_saved_file": sum(any(ref["token_present"] for ref in item["candidates"]) for item in journal_refs),
    }


def prepare_company(project, annual, output, reports):
    exporter = project / "04_Итоги_проверки" / "prepare_company_export.py"
    adapter_spec = importlib.util.spec_from_file_location("project_company_exporter", exporter)
    adapter = importlib.util.module_from_spec(adapter_spec)
    adapter_spec.loader.exec_module(adapter)
    stage = output / "company_exports"
    for report_id, data in reports.items():
        original = annual / "company_exports" / report_id
        claims = read(original / "claims.json")
        replayed = {row["id"]: row for row in data["last"]}
        require(set(replayed) == {row["id"] for row in claims["claims"]}, f"{report_id}: claim IDs differ")
        for record in claims["claims"]:
            packet = replayed[record["id"]]["assessment"]
            require(packet == record["assessment"], f"{report_id}: saved annual input packet differs")
            record["assessment"] = packet
        target = stage / report_id
        target.mkdir(parents=True)
        write(target / "claims.json", claims)
        shutil.copyfile(original / "summary.json", target / "summary.json")
    runs = {rid: output / "factcheck" / year / "run" for year, rid in zip(YEARS, REPORT_IDS)}
    rebuilt = adapter.prepare("GAZP", stage, True, archive_runs=runs)
    require(rebuilt == read(annual / "company.json"), "Rebuilt workbook data differs")
    datafile = output / "company.json"
    write(datafile, rebuilt)
    return datafile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    here = Path(__file__).resolve().parent
    parser.add_argument("--repo", type=Path, default=here.parents[3])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    repo = args.repo.resolve()
    project = repo / "Основной_проект"
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    annual = project / "09_Годовые_книги_и_цитаты"
    published = annual / "04_Повторная_проверка"
    factcheck = project / "03_Фактчекинг" / "Агент" / "factcheck.py"
    reports = replay_factcheck(factcheck, published, repo, output)
    journal = verify_journals(project, published, reports)
    write(output / "journal_resolution.json", journal)
    datafile = prepare_company(project, annual, output, reports)
    workbook_data = read(datafile)
    packets = [row["assessment"] for report in reports.values() for row in report["last"]]
    result = {
        "factcheck_sha256": file_hash(factcheck),
        "logical_quotes": len(packets),
        "aspects": sum(len(packet["aspects"]) for packet in packets),
        "verdict_counts": Counter(packet["verdict"] for packet in packets),
        "risk_checks": sum(len(packet["risk_checks"]) for packet in packets),
        "replayed_revisions": sum(report["accepted_revisions"] for report in reports.values()),
        "journal_references": len(journal["references"]),
        "journal_refs_with_file": journal["with_referenced_file"],
        "journal_refs_with_token": journal["with_token_in_saved_file"],
        "year_sheet_rows": {sheet["id"]: len(sheet["rows"]) for sheet in workbook_data["sheets"]},
        "workbook_input_sha256": file_hash(datafile),
        "xlsx_rebuilt": False,
        "full_corpus_complete": False,
        "live_search_performed": False,
    }
    write(output / "readback.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
