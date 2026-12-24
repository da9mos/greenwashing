"""Prepare, run and inspect a scoped iteration 3 pilot in an isolated workspace."""

import argparse
from hashlib import sha256
from pathlib import Path

from iteration3_scope import PILOT_COMPANIES
from run_corpus import (
    PROJECT, atomic, auto_text_source_review_for, canonical_batch, current_research_complete,
    load_review_file, now, registry, source_review_for, verification_policy_sha256, waiting_for_review, worker,
)


def select_reports(report_ids, planned_companies):
    rows = registry()
    if planned_companies:
        groups = {company: [r for r in rows if r['company_id'] == company] for company in PILOT_COMPANIES}
        missing = [company for company, reports in groups.items() if not reports]
        if missing:
            raise ValueError(f'В реестре отсутствуют компании пилота: {", ".join(missing)}')
        return [r for reports in groups.values() for r in reports]
    by_id = {r['report_id']: r for r in rows}
    unknown = set(report_ids) - by_id.keys()
    if unknown:
        raise ValueError(f'Неизвестные ID отчётов: {", ".join(sorted(unknown))}')
    return [by_id[report_id] for report_id in dict.fromkeys(report_ids)]


def prepare(report, state, pages_per_batch):
    source = PROJECT / report['repository_path']
    if worker.base.sha(source) != report['packaged_md_sha256']:
        raise ValueError(f'Изменилась версия Markdown: {report["report_id"]}')
    root = worker.extraction_cache(report, state, for_iteration3=True, pages_per_batch=pages_per_batch)
    work = root / 'prepared'
    if not work.exists():
        worker.profile.prepare(source, work, report['report_id'], for_iteration3=True,
                               pages_per_batch=pages_per_batch)
    manifest, taxonomy = worker.base.workspace(work)
    if (manifest.get('selection_profile') != worker.profile.iteration3.PROFILE
            or manifest['source_sha256'] != report['packaged_md_sha256']):
        raise ValueError(f'Каталог подготовлен с другими входами: {work}')
    policy = worker.profile.load_workspace_policy(manifest)
    return root, manifest, taxonomy, policy


def summarize(report, root, manifest, taxonomy, policy):
    claims, coverage, provenance, accepted, missing = [], [], [], [], []
    presentation_ready = 0
    for batch in manifest['batches']:
        batch_id = batch['id']
        path = root / 'accepted' / f'{batch_id}.json'
        if not path.is_file():
            missing.append(batch_id)
            continue
        data, counts = worker.profile.check_batch(root / 'prepared', path, manifest, taxonomy, policy)
        presentation_ready += counts['presentation_ready_claims']
        canonical, mapping = canonical_batch(data)
        claims.extend(canonical['claims'])
        coverage.extend(canonical['coverage'])
        provenance.extend(mapping)
        accepted.append(batch_id)
    return {
        'report_id': report['report_id'], 'company_id': report['company_id'], 'year': report['year'],
        'manifest': manifest, 'model_requested': worker.MODEL, 'accepted_batch_ids': accepted,
        'missing_batch_ids': missing, 'claims': claims, 'coverage': coverage, 'id_provenance': provenance,
        'pending_blocks': sum(block['status'] == 'pending' for block in coverage),
        'presentation_ready_claims': presentation_ready,
    }


def ingest_response(response, root, manifest, taxonomy, policy):
    data, _ = worker.profile.check_batch(root / 'prepared', response, manifest, taxonomy, policy)
    path = root / 'accepted' / f'{data["batch_id"]}.json'
    original = response.read_bytes()
    if path.exists() and path.read_bytes() != original:
        raise ValueError(f'Ответ партии уже принят. Используйте отдельный рабочий каталог: {path}')
    if not path.exists():
        worker.factcheck.atomic(path, original)


def case_path(root, claim):
    identity = sha256(claim['id'].encode()).hexdigest()
    return root / 'factcheck' / f'{identity}.json'


def _requires_pdf_raster(proof, case):
    if proof.get('review_level') != 'text_layer':
        return False
    result = case.get('result') or {}
    verdict = (result.get('packet') or result.get('candidate') or {}).get('verdict')
    return verdict in {'false', 'partial'}


def review_claims(report, summary, root, state, registry_path, claim_ids, limit, auto_text_review=False):
    started = 0
    counts = {
        'source_review_pending': 0,
        'auto_text_reviewed': 0,
        'research_complete': 0,
        'research_open': 0,
        'pdf_raster_required': 0,
    }
    for claim in summary['claims']:
        proof = source_review_for(report, claim, registry_path)
        if proof is None and auto_text_review:
            proof = auto_text_source_review_for(report, claim)
        path = case_path(root, claim)
        if not proof:
            counts['source_review_pending'] += 1
            continue
        if proof.get('review_level') == 'text_layer':
            counts['auto_text_reviewed'] += 1
        if path.is_file():
            existing_case = worker.base.read(path)
            if waiting_for_review(existing_case, proof):
                counts['research_open'] += 1
                if _requires_pdf_raster(proof, existing_case):
                    counts['pdf_raster_required'] += 1
                continue
            if current_research_complete(existing_case, proof):
                counts['research_complete'] += 1
                if _requires_pdf_raster(proof, existing_case):
                    counts['pdf_raster_required'] += 1
                continue
        if started < limit and (not claim_ids or claim['id'] in claim_ids):
            result = worker.search_claim({'report': report, 'claim': claim, 'source_review': proof},
                                         state_root=state)
            case = {'report_id': report['report_id'], 'claim_id': claim['id'],
                    'source_sha256': report['packaged_md_sha256'], 'updated_at': now(),
                    'model_requested': worker.MODEL, 'source_review_sha256': proof['review_sha256'],
                    'verification_policy_sha256': verification_policy_sha256(), 'result': result}
            atomic(path, case)
            started += 1
            if result.get('review_status') == 'pending_review' and _requires_pdf_raster(proof, case):
                counts['pdf_raster_required'] += 1
            if current_research_complete(case, proof):
                counts['research_complete'] += 1
                if _requires_pdf_raster(proof, case):
                    counts['pdf_raster_required'] += 1
                continue
        counts['research_open'] += 1
    return started, counts


def run(reports, workspace, stage, limit, registry_path, claim_ids, pages_per_batch, response=None, batch_ids=None,
        auto_text_review=False):
    state = workspace / 'state'
    rows = []
    for report in reports:
        root, manifest, taxonomy, policy = prepare(report, state, pages_per_batch)
        work_result = None
        if stage == 'extract' and limit:
            work_result = worker.process(report, limit, for_iteration3=True, state_root=state,
                                         pages_per_batch=pages_per_batch, batch_ids=batch_ids)
            limit -= work_result['attempted']
        if response is not None:
            ingest_response(response, root, manifest, taxonomy, policy)
        summary = summarize(report, root, manifest, taxonomy, policy)
        if claim_ids:
            unknown = claim_ids - {c['id'] for c in summary['claims']}
            if unknown:
                raise ValueError(f'Заявления отсутствуют в проверенных партиях: {", ".join(sorted(unknown))}')
        started, counts = review_claims(report, summary, root, state, registry_path, claim_ids,
                                        limit if stage == 'factcheck' else 0,
                                        auto_text_review=auto_text_review)
        if stage == 'factcheck':
            limit -= started
        summary.update(counts)
        if work_result is not None:
            summary['extraction_attempt'] = {key: work_result[key] for key in ('status', 'attempted', 'errors', 'reason')}
        output = workspace / 'reports' / report['report_id'] / 'claims.json'
        atomic(output, summary)
        rows.append({
            'report_id': report['report_id'], 'company_id': report['company_id'], 'profile': manifest['selection_profile'],
            'accepted_batches': len(summary['accepted_batch_ids']), 'total_batches': len(manifest['batches']),
            'extracted_claims': len(summary['claims']), 'open_blocks': summary['pending_blocks'],
            'presentation_ready_claims': summary['presentation_ready_claims'],
            'claims_path': str(output), 'research_path': str(root / 'factcheck'), **counts,
            'extraction_attempt': summary.get('extraction_attempt'), 'research_attempts_now': started,
        })
    payload = {'updated_at': now(), 'model_requested': worker.MODEL, 'stage': stage, 'reports': rows}
    atomic(workspace / 'status.json', payload)
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument('--report-id', action='append')
    scope.add_argument('--planned-companies', action='store_true')
    parser.add_argument('--workspace', required=True, type=Path)
    parser.add_argument('--stage', choices=('prepare', 'extract', 'ingest', 'factcheck', 'summarize'), default='prepare')
    parser.add_argument('--limit', type=int, default=1, help='Maximum model jobs to attempt in this invocation')
    parser.add_argument('--claim-id', action='append', default=[])
    parser.add_argument('--batch-id', action='append', default=[])
    parser.add_argument('--source-reviews', type=Path)
    parser.add_argument('--auto-text-review', action='store_true')
    parser.add_argument('--pages-per-batch', type=int, default=4)
    parser.add_argument('--response', type=Path)
    args = parser.parse_args()
    if args.limit < 1:
        parser.error('--limit must be positive')
    if args.pages_per_batch < 1:
        parser.error('--pages-per-batch must be positive')
    if args.stage == 'ingest':
        if args.response is None or len(args.report_id or []) != 1:
            parser.error('--stage ingest requires --response and one --report-id')
    elif args.response is not None:
        parser.error('--response requires --stage ingest')
    if args.claim_id and (args.stage != 'factcheck' or len(args.report_id or []) != 1):
        parser.error('--claim-id requires one --report-id and --stage factcheck')
    if args.batch_id and (args.stage != 'extract' or len(args.report_id or []) != 1):
        parser.error('--batch-id requires one --report-id and --stage extract')
    try:
        if args.source_reviews is not None:
            load_review_file(args.source_reviews.resolve())
        reports = select_reports(args.report_id, args.planned_companies)
        workspace = args.workspace.resolve()
        workspace.mkdir(parents=True, exist_ok=True)
        lock = workspace / '.runner-lock'
        lock.mkdir()
        try:
            payload = run(reports, workspace, args.stage, args.limit, args.source_reviews, set(args.claim_id),
                          args.pages_per_batch, args.response, set(args.batch_id),
                          auto_text_review=args.auto_text_review)
        finally:
            lock.rmdir()
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(2, f'{exc}\n')
    print(f'{len(payload["reports"])} reports. Status: {workspace / "status.json"}')
    if any((row['extraction_attempt'] or {}).get('errors') for row in payload['reports']):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
