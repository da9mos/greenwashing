"""Rebuild the nine-company index table from the cited pilot inputs."""
import argparse
import json
from collections import Counter
from pathlib import Path

from build_sample import PILOT, read_csv, write_csv

HERE = Path(__file__).resolve().parent
SEVERITY_CAP = 9
DISCLOSURE_FLAGS = ('goal_trace', 'intensity', 'restatement', 'assurance')
GOAL_STATUSES = {'met', 'unmet', 'open'}


def fraction(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else ''


def load_inputs(dataset, mass_status):
    goals = read_csv(HERE / 'pilot-goals.csv')
    evidence = read_csv(HERE / 'index-evidence.csv')
    archived = [row for row in read_csv(dataset) if row['код компании'] in PILOT]
    mass = json.loads(mass_status.read_text(encoding='utf-8'))['report_status']
    if len(goals) != len({row['goal_id'] for row in goals}):
        raise ValueError('Повтор ID цели')
    if {row['index_status'] for row in goals} - GOAL_STATUSES:
        raise ValueError('Неизвестный статус цели')
    if len(evidence) != len({row['evidence_id'] for row in evidence}):
        raise ValueError('Повтор ID доказательства')
    if {row['company_id'] for row in goals + evidence} - set(PILOT):
        raise ValueError('Данные вне списка компаний пилота')
    if len(archived) != len({row['claim_id'] for row in archived}):
        raise ValueError('Повтор архивного ID')
    return goals, evidence, archived, mass


def build_row(company, goals, evidence, archived, mass):
    goals = [row for row in goals if row['company_id'] == company]
    evidence = [row for row in evidence if row['company_id'] == company]
    archived = [row for row in archived if row['код компании'] == company]
    mass = [row for row in mass if row['company_id'] == company]
    counts = Counter(row['index_status'] for row in goals)
    closed = counts['met'] + counts['unmet']
    external = [row for row in evidence if row['component'] == 'C4']
    severities = [int(row['value']) for row in external if row['status'] == 'included']
    if any(severity not in (1, 2, 3) for severity in severities):
        raise ValueError(f'{company}: балл тяжести вне шкалы')
    disclosure = [row for row in evidence if row['component'] == 'C5']
    by_flag = {row['evidence_id'].rsplit('-', 1)[-1]: row['status'] for row in disclosure}
    if len(disclosure) != len(DISCLOSURE_FLAGS) or by_flag.keys() != set(DISCLOSURE_FLAGS):
        raise ValueError(f'{company}: ожидается по одной строке на каждый флаг раскрытия')
    if set(by_flag.values()) - {'flag', 'no_flag', 'open'}:
        raise ValueError(f'{company}: неизвестный статус флага раскрытия')
    open_flags = [flag for flag in DISCLOSURE_FLAGS if by_flag[flag] == 'open']
    checked = len(DISCLOSURE_FLAGS) - len(open_flags)
    flags = sum(status == 'flag' for status in by_flag.values())
    coverage, = (row for row in evidence if row['component'] == 'C4-search')
    label_counts = Counter(row['класс'].strip() for row in archived)
    goal_note = ('В текущем наборе целей нет строк' if not goals else
                 'Сопоставимый исход по целям не подтверждён' if not closed else
                 'Доля по сопоставимым целям из текущего реестра')
    return {
        'company_id': company,
        'contradiction_share': '',
        'declaration_share': '',
        'archived_claims': len(archived),
        'archived_preliminary_classes': sum(n for label, n in label_counts.items() if label),
        'archived_declaration_types': sum(row['тип заявления'] == 'декларация' for row in archived),
        'mass_candidate_claims': sum(row['candidate_claims'] for row in mass),
        'mass_research_finished': sum(row['research_finished'] for row in mass),
        'unmet_goals': counts['unmet'],
        'met_goals': counts['met'],
        'comparable_goals': closed,
        'open_goals': counts['open'],
        'all_archived_goals': len(goals),
        'goals_from_workbook_v3': sum(bool(row['status_v3']) for row in goals),
        'known_goals_coverage': fraction(closed, len(goals)),
        'unmet_goal_share': fraction(counts['unmet'], closed),
        'goal_note': goal_note,
        'open_goal_ids': ', '.join(row['goal_id'] for row in goals if row['index_status'] == 'open'),
        'external_severity': '',
        'external_records_checked': len(external),
        'external_events_scored': len(severities),
        'external_severity_points_observed': sum(severities) if severities else '',
        'external_severity_lower_bound': min(fraction(sum(severities), SEVERITY_CAP), 1) if severities else '',
        'external_search_coverage': coverage['status'],
        'external_search_gap': coverage['scope_and_reason'],
        'disclosure_flag_share': fraction(flags, checked) if not open_flags else '',
        'disclosure_flags_found': flags,
        'disclosure_flags_checked': checked,
        'disclosure_flags_open': len(open_flags),
        'disclosure_flags_open_names': ', '.join(open_flags),
        'disclosure_flag_share_checked': fraction(flags, checked),
        'goal_trace_flag': by_flag['goal_trace'],
        'intensity_flag': by_flag['intensity'],
        'restatement_flag': by_flag['restatement'],
        'professional_assurance_2025': 'present' if by_flag['assurance'] == 'no_flag' else 'open',
        'index_equal_weights': '',
        'index_state': 'open',
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('mass_status', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    inputs = load_inputs(args.dataset, args.mass_status)
    result = [build_row(company, *inputs) for company in PILOT]
    write_csv(args.output, tuple(result[0]), result)


if __name__ == '__main__':
    main()
