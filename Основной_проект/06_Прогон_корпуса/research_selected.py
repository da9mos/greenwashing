"""Resume web research for previously selected claims with a current source page."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re

from run_corpus import atomic, registry, worker
from run_longitudinal import PROJECT, page_match, pilot_predictions, read_json, report_structure, sheets


def queue(archive, company, one_per_company):
    claims_by_report = {}
    pilot, _ = pilot_predictions()
    for claim in sheets(archive)['Заявления']:
        cid = claim['Заявление ID']
        if not re.fullmatch(r'[\w-]+', cid):
            raise ValueError(f'Invalid claim ID: {cid}')
        if claim['Проверка утверждения'] == 'нет операционального критерия':
            continue
        if cid in pilot:
            archived, result = pilot[cid]
            if (result['label'] == 'supported' and archived['statement'] == claim['Точная цитата']
                    and archived['report_id'] == claim['Отчёт']):
                continue
        claims_by_report.setdefault(claim['Отчёт'], []).append(claim)
    added = set()
    for report in registry():
        cid, rid = report['company_id'], report['report_id']
        if (company and cid not in company) or (one_per_company and cid in added):
            continue
        items = claims_by_report.get(rid)
        if not items:
            continue
        diag, pages = report_structure(report, PROJECT / report['repository_path'])
        if any(value is False for value in diag.values()):
            raise ValueError(f'Invalid report structure: {rid}')
        for claim in items:
            page = page_match(pages, claim['Страница'], claim['Точная цитата'])
            if not page:
                continue
            yield {
                'report': report,
                'claim': {'id': claim['Заявление ID'], 'statement': claim['Точная цитата'], 'page': page},
                'source_review': {'status': 'verified', 'review_level': 'text_layer', 'method': 'text_layer',
                                  'locator': f'{rid}, физическая страница {page}', 'source_locator': {'pdf_page': page}},
            }
            added.add(cid)
            if one_per_company:
                break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--claims', required=True, type=Path)
    parser.add_argument('--workspace', required=True, type=Path)
    parser.add_argument('--company', action='append')
    parser.add_argument('--one-per-company', action='store_true')
    parser.add_argument('--limit', type=int, help='Limit on jobs started during this run')
    parser.add_argument('--parallel', type=int, default=2)
    parser.add_argument('--list', action='store_true')
    args = parser.parse_args()
    if args.parallel < 1 or args.limit is not None and args.limit < 1:
        parser.error('parallel and limit must be positive')
    jobs = list(queue(args.claims, args.company, args.one_per_company))
    if args.list:
        print(f'Eligible claims: {len(jobs)}')
        return
    args.workspace.mkdir(parents=True, exist_ok=True)
    lock = args.workspace / '.lock'
    lock.mkdir()
    try:
        out = args.workspace / 'results'
        todo = []
        for job in jobs:
            path = out / f"{job['claim']['id']}.json"
            if path.is_file() and read_json(path)['status'] == 'complete':
                continue
            todo.append((job, path))

        def run(task):
            job, path = task
            try:
                result = worker.search_claim(job, state_root=args.workspace / 'state')
            except (OSError, ValueError, KeyError) as error:
                result = {'claim_id': job['claim']['id'], 'status': 'failed', 'reason': str(error)}
            atomic(path, result)
            print(f"{job['claim']['id']} {result['status']}", flush=True)

        with ThreadPoolExecutor(max_workers=args.parallel) as pool:
            list(pool.map(run, todo[:args.limit]))
        counts = Counter(read_json(path)['status'] for path in out.glob('*.json'))
        atomic(args.workspace / 'progress.json', {'eligible': len(jobs), 'recorded': dict(counts)})
    finally:
        lock.rmdir()


if __name__ == '__main__':
    main()
