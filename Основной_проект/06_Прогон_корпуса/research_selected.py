"""Resume web research for previously selected claims with a current source page."""
import argparse
from collections import Counter, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
import re

from run_corpus import atomic, registry, worker
from run_longitudinal import (PROJECT, locate_pdf_quote, locate_unique_page, normalized, page_match,
                              pilot_predictions, read_json, report_structure, sheets)


def pdf_candidates(report, items, md_locations, pdf_dir):
    if pdf_dir is None or all(md_locations.values()):
        return {}
    import pymupdf
    with pymupdf.open(pdf_dir / f"{report['report_id']}.pdf") as pdf:
        if len(pdf) != report['physical_pages']:
            raise ValueError(f"Wrong PDF page count: {report['report_id']}")
        variants = {
            i: tuple(normalized(p.get_text(sort=order)) for order in (False, True))
            for i, p in enumerate(pdf, 1)
        }
        located = {}
        for claim in items:
            cid = claim['Заявление ID']
            if md_locations[cid]:
                continue
            quote = claim['Точная цитата']
            page, _ = locate_pdf_quote(variants, claim['Страница'], quote)
            if page:
                needle = f' {normalized(quote)} '
                position = next(i for i, text in enumerate(variants[page]) if needle in f' {text} ')
                located[cid] = page, pdf[page - 1].get_text(sort=bool(position))
        return located


def queue(archive, company, one_per_company, pdf_dir=None, *, selected_ids=None):
    claims_by_report = defaultdict(list)
    pilot, _ = pilot_predictions()
    seen = set()
    for claim in sheets(archive)['Заявления']:
        cid = claim['Заявление ID']
        if not re.fullmatch(r'[\w-]+', cid) or cid in seen:
            raise ValueError(f'Invalid or duplicate claim ID: {cid}')
        seen.add(cid)
        if selected_ids is not None and cid not in selected_ids:
            continue
        if claim['Проверка утверждения'] == 'нет операционального критерия':
            continue
        if cid in pilot:
            archived, result = pilot[cid]
            if (result['label'] == 'supported' and archived['statement'] == claim['Точная цитата']
                    and archived['report_id'] == claim['Отчёт']):
                continue
        claims_by_report[claim['Отчёт']].append(claim)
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
        md_locations = {claim['Заявление ID']:
                        page_match(pages, claim['Страница'], claim['Точная цитата'])
                        or locate_unique_page(pages, claim['Точная цитата'])
                        for claim in items}
        from_pdf = pdf_candidates(report, items, md_locations, pdf_dir)
        for claim in items:
            claim_id = claim['Заявление ID']
            page = md_locations[claim_id]
            page_text = None
            if page is None and claim_id in from_pdf:
                page, page_text = from_pdf[claim_id]
            if page is None:
                continue
            review = {'status': 'verified', 'review_level': 'text_layer', 'method': 'text_layer',
                      'locator': f'{rid}, физическая страница {page}',
                      'source_locator': {'pdf_page': page}}
            job = {
                'report': report,
                'claim': {'id': claim_id, 'statement': claim['Точная цитата'], 'page': page},
                'source_review': review,
            }
            if page_text is not None:
                job['source_page_text'] = page_text
                review['method'] = 'pdf_text_layer'
                review['source_page_sha256'] = worker.factcheck.digest(page_text.encode('utf-8'))
            yield job
            added.add(cid)
            if one_per_company:
                break


def interleave(queues):
    pending = deque(map(iter, queues))
    while pending:
        queue = pending.popleft()
        item = next(queue, None)
        if item is not None:
            yield item
            pending.append(queue)


def next_jobs(jobs, out):
    """Schedule untouched claims first and spread searches across companies and reports."""
    by_attempts = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    checked_reports = Counter()
    for job in jobs:
        path = out / f"{job['claim']['id']}.json"
        previous = read_json(path) if path.is_file() else {}
        report = job['report']
        rid = report['report_id']
        if previous.get('status') in {'complete', 'partial'}:
            checked_reports[rid] += 1
        if previous.get('status') == 'complete':
            continue
        attempts = previous.get('attempt_count', int(bool(previous)))
        by_attempts[attempts][report['company_id']][rid].append((job, path, previous))
    todo = []
    for attempts in sorted(by_attempts):
        company_queues = [
            interleave([reports[rid] for rid in sorted(reports, key=checked_reports.__getitem__)])
            for reports in by_attempts[attempts].values()
        ]
        todo.extend(interleave(company_queues))
    return todo


def save_attempt(result, previous):
    if result['status'] == 'failed' and previous.get('status') == 'partial':
        saved = dict(previous)
    else:
        saved = dict(result)
    saved['attempt_count'] = previous.get('attempt_count', int(bool(previous))) + 1
    saved['last_attempt_status'] = result['status']
    return saved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--claims', required=True, type=Path)
    parser.add_argument('--workspace', required=True, type=Path)
    parser.add_argument('--company', action='append')
    parser.add_argument('--pdf-dir', type=Path)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--claim', action='append', help='Restrict the run to a selected claim ID')
    selection.add_argument('--one-per-company', action='store_true')
    parser.add_argument('--limit', type=int, help='Limit on jobs started during this run')
    parser.add_argument('--parallel', type=int, default=2)
    parser.add_argument('--list', action='store_true')
    args = parser.parse_args()
    if args.parallel < 1 or args.limit is not None and args.limit < 1:
        parser.error('parallel and limit must be positive')
    selected_ids = set(args.claim) if args.claim else None
    jobs = list(queue(args.claims, args.company, args.one_per_company, args.pdf_dir, selected_ids=selected_ids))
    if selected_ids:
        unavailable = selected_ids - {job['claim']['id'] for job in jobs}
        if unavailable:
            parser.error('Claims outside the eligible queue: ' + ', '.join(sorted(unavailable)))
    if args.list:
        print(f'Eligible claims: {len(jobs)}')
        return
    args.workspace.mkdir(parents=True, exist_ok=True)
    lock = args.workspace / '.lock'
    lock.mkdir()
    try:
        out = args.workspace / 'results'
        todo = next_jobs(jobs, out)
        progress_lock = Lock()
        selected = todo[:args.limit]
        current = {job['claim']['id']: read_json(path)['status']
                   for job in jobs
                   if (path := out / f"{job['claim']['id']}.json").is_file()}
        finished = 0

        def save_progress():
            atomic(args.workspace / 'progress.json', {
                'eligible': len(jobs), 'recorded': dict(Counter(current.values())),
                'attempts_this_run': len(selected), 'finished_this_run': finished,
            })

        def run(task):
            nonlocal finished
            job, path, previous = task
            try:
                result = worker.search_claim(job, state_root=args.workspace / 'state')
            except (OSError, ValueError, KeyError) as error:
                result = {'claim_id': job['claim']['id'], 'status': 'failed', 'reason': str(error)}
            saved = save_attempt(result, previous)
            atomic(path, saved)
            with progress_lock:
                current[job['claim']['id']] = saved['status']
                finished += 1
                save_progress()
            print(f"{job['claim']['id']} {result['status']}", flush=True)

        save_progress()
        with ThreadPoolExecutor(max_workers=args.parallel) as pool:
            list(pool.map(run, selected))
    finally:
        lock.rmdir()


if __name__ == '__main__':
    main()
