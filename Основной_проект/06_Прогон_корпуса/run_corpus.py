"""Resume the existing extraction cache locally and publish honest corpus summaries."""
import argparse
from collections import Counter
from copy import deepcopy
from contextlib import contextmanager
import csv
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import time

if os.name == 'nt':
    import msvcrt
else:
    import fcntl

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
PLATFORM = PROJECT / '05_Дополнительные_материалы/ESG_платформа'
if not (PLATFORM / 'worker.py').exists():
    PLATFORM = PROJECT.parent.parents[1] / '4_итерация/ESG_платформа'
spec = importlib.util.spec_from_file_location('sber_existing_worker', PLATFORM / 'worker.py')
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
STATE = Path.home() / '.local/state/sber-esg-worker'
CONTROL = Path.home() / '.local/state/sber-corpus-run-20261120'
OUTPUT = PROJECT / '04_Итоги_проверки'
SOURCE_REVIEWS = HERE / 'source_reviews.json'
LEGACY_REVIEW = 'Системное/08_Аудит_агентов_2026-11-20/01_PDF/patch_review.json'
SOURCE_REVIEW_PATH = None
CATEGORICAL_VERDICTS = {'true', 'false', 'partial'}


def now():
    return datetime.now(timezone(timedelta(hours=5))).isoformat(timespec='seconds')


def atomic(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.tmp')
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temp.replace(path)


def registry():
    return worker.base.read(PROJECT / '00_Отчёты/manifest.json')


def cache_for(report):
    revision = worker.base.sha(worker.AGENT / 'agent/esg_agent_v3_1.md')[:10]
    return STATE / f"{report['report_id']}-{report['packaged_md_sha256'][:10]}-{revision}"


def extraction_status(total, accepted, pending, invalid, pending_classifications=0):
    if invalid:
        return 'Требуется разбор отклонённых ответов'
    if not accepted:
        return 'Партии подготовлены, извлечение не выполнено'
    if accepted < total:
        return 'Частичное извлечение'
    if pending_classifications:
        return 'Извлечение выполнено, есть неоднозначные классификации'
    if pending:
        return 'Извлечение выполнено, есть открытые блоки/PDF'
    return 'Охват MD заявлен; независимая сверка и фактчекинг открыты'


def canonical_batch(data):
    """Namespace batch-local IDs in derived exports without editing model originals."""
    result = deepcopy(data)
    mapping = {c['id']: f"{data['batch_id']}::{c['id']}" for c in data['claims']}
    provenance = []
    for claim in result['claims']:
        original = claim['id']
        claim['id'] = mapping[original]
        provenance.append({'id': claim['id'], 'original_id': original, 'batch_id': data['batch_id']})
    for block in result['coverage']:
        block['claim_ids'] = [mapping[x] for x in block['claim_ids']]
    return result, provenance


def research_path(report, claim):
    identity = json.dumps([report['packaged_md_sha256'], claim['id'], claim['statement']], ensure_ascii=False)
    key = __import__('hashlib').sha256(identity.encode()).hexdigest()
    return OUTPUT / report['company'] / 'Текущий_прогон/Фактчекинг' / report['report_id'] / (key + '.json')


def nonempty_string(value):
    return isinstance(value, str) and bool(value.strip())


def valid_sha256(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def statement_page(report_id, claim):
    """Resolve the exact statement to a physical page in the accepted evidence."""
    statement_evidence = [item for item in claim.get('evidence', [])
                          if item.get('role') == 'statement']
    if not statement_evidence or ' '.join(item['quote'] for item in statement_evidence) != claim['statement']:
        return None
    pattern = re.compile(re.escape(report_id) + r':p([1-9][0-9]*):b[0-9]+')
    blocks = [pattern.fullmatch(item['block_id']) for item in statement_evidence]
    pages = {int(block[1]) for block in blocks if block}
    return pages.pop() if all(blocks) and len(pages) == 1 else None


def valid_source_locator(locator, page):
    if not isinstance(locator, dict) or type(locator.get('pdf_page')) is not int or locator['pdf_page'] != page:
        return False
    if 'bbox' not in locator:
        return nonempty_string(locator.get('section'))
    bbox = locator['bbox']
    return (isinstance(bbox, list) and len(bbox) == 4
            and all(type(value) in {int, float} and 0 <= value < math.inf for value in bbox)
            and bbox[0] < bbox[2] and bbox[1] < bbox[3]
            and nonempty_string(locator.get('coordinate_system')))


def json_sha256(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def unique_review_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError('Duplicate fields in source review JSON')
    return fields


@lru_cache(maxsize=8)
def read_review_file(path, _file_state, *, legacy):
    # Key the in-process index by file version so an atomic update is picked up on the next lookup.
    raw = path.read_bytes()
    data = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_review_fields)
    if not isinstance(data, dict) or type(data.get('schema_version')) is not int or data['schema_version'] != 1:
        raise ValueError('Invalid source review schema version')
    if legacy:
        return data, sha256(raw).hexdigest()
    index = {}
    if not isinstance(data.get('reviews'), list):
        raise ValueError('Missing source review records')
    for item in data['reviews']:
        if not isinstance(item, dict):
            raise ValueError('Invalid source review record')
        key = (item.get('report_id'), item.get('packaged_md_sha256'), item.get('claim_id'))
        if not nonempty_string(key[0]) or not valid_sha256(key[1]) or not nonempty_string(key[2]):
            raise ValueError('Invalid source review identity')
        index.setdefault(key, []).append(item)
    return index, sha256(raw).hexdigest()


def load_review_file(path, *, legacy=False):
    stat = path.stat()
    return read_review_file(path, (stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size), legacy=legacy)


def review_handoff(proof, file_sha, record, identity, pdf_sha, reviewed_at, reviewed_by=None):
    locator = record['source_locator']
    return {
        'status': 'verified', 'method': record['method'],
        'locator': json.dumps(locator, ensure_ascii=False, sort_keys=True),
        **identity, 'source_locator': deepcopy(locator), 'pdf_sha256': pdf_sha,
        'reviewed_at': reviewed_at, 'reviewed_by': reviewed_by,
        'proof_file': str(proof.relative_to(PROJECT) if proof.is_relative_to(PROJECT) else proof),
        'proof_sha256': file_sha, 'review_sha256': json_sha256([identity, record, pdf_sha, reviewed_at, reviewed_by]),
    }


def source_review_for(report, claim, registry_path=None):
    """Load a trusted review for this exact report, Markdown revision, claim, quote and physical page."""
    try:
        report_id, md_sha = report['report_id'], report['packaged_md_sha256']
        claim_id, quote = claim['id'], claim['statement']
        if not all(nonempty_string(value) for value in (report_id, claim_id, quote)) or not valid_sha256(md_sha):
            return None
        if claim.get('quote', quote) != quote or str(report.get('file_name', '')).lower().endswith('.txt'):
            return None
        page = statement_page(report_id, claim)
        if page is None or not 1 <= page <= report['physical_pages']:
            return None
        identity = {'report_id': report_id, 'packaged_md_sha256': md_sha,
                    'claim_id': claim_id, 'quote': quote}
        registry_path = registry_path if registry_path is not None else SOURCE_REVIEW_PATH
        proof = Path(registry_path).resolve() if registry_path is not None else SOURCE_REVIEWS
        try:
            data, file_sha = load_review_file(proof)
        except FileNotFoundError:
            if registry_path is not None:
                return None
            data = {}
        key = (report_id, md_sha, claim_id)
        if key in data:
            matches = data[key]
            if len(matches) != 1:
                return None
            item = matches[0]
            pdf_sha = item.get('pdf_sha256')
            reviewer, reviewed_at = item.get('reviewed_by'), item.get('reviewed_at')
            if (item.get('status') != 'verified' or item.get('quote') != quote
                    or not valid_sha256(pdf_sha) or report.get('pdf_sha256', pdf_sha) != pdf_sha
                    or not all(nonempty_string(value) for value in (item.get('method'), reviewer, reviewed_at))
                    or datetime.fromisoformat(reviewed_at).utcoffset() is None
                    or not valid_source_locator(item.get('source_locator'), page)):
                return None
            return review_handoff(proof, file_sha, item, identity, pdf_sha, reviewed_at, reviewer)

        # The old pilot predates the corpus claim IDs. Scope it to the original report,
        # both version hashes and the exact verified quote and page.
        if report_id != 'GAZP-2023-ЭО':
            return None
        proof = PROJECT / LEGACY_REVIEW
        data, file_sha = load_review_file(proof, legacy=True)
        pdf_sha = data.get('source_sha256')
        if (data['patched_output']['sha256'] != md_sha or not valid_sha256(pdf_sha)
                or report.get('pdf_sha256', pdf_sha) != pdf_sha):
            return None
        matches = [item for item in data['claims'] if item['output_locator']['excerpt'] == quote
                   and type(item.get('pdf_page')) is int and item['pdf_page'] == page]
        if len(matches) != 1:
            return None
        item = matches[0]
        if (item.get('status') != 'verified' or item.get('quote_unchanged') is not True
                or not nonempty_string(item.get('method')) or not nonempty_string(data.get('reviewed_at'))
                or not valid_source_locator(item.get('source_locator'), page)):
            return None
        return review_handoff(proof, file_sha, item, identity, pdf_sha, data['reviewed_at'])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def auto_text_source_review_for(report, claim):
    """Build a deterministic text-layer handoff when a claim quote maps cleanly to one physical page."""
    try:
        report_id, md_sha = report['report_id'], report['packaged_md_sha256']
        claim_id, quote = claim['id'], claim['statement']
        physical_pages = report['physical_pages']
        if (not all(nonempty_string(value) for value in (report_id, claim_id, quote))
                or not valid_sha256(md_sha)
                or type(physical_pages) is not int
                or claim.get('quote', quote) != quote):
            return None
        page = statement_page(report_id, claim)
        if page is None or not 1 <= page <= physical_pages:
            return None
        identity = {
            'report_id': report_id,
            'packaged_md_sha256': md_sha,
            'claim_id': claim_id,
            'quote': quote,
        }
        locator = {
            'pdf_page': page,
            'section': 'auto_text_layer_evidence_match',
            'block_ids': [
                item['block_id'] for item in claim.get('evidence', [])
                if item.get('role') == 'statement'
            ],
        }
        return {
            'status': 'verified',
            'method': 'auto_text_layer',
            'review_level': 'text_layer',
            'requires_pdf_raster_for_contradicted': True,
            'locator': json.dumps(locator, ensure_ascii=False, sort_keys=True),
            **identity,
            'source_locator': locator,
            'pdf_sha256': report.get('pdf_sha256'),
            'reviewed_at': now(),
            'reviewed_by': 'auto_text_layer',
            'proof_file': report.get('repository_path', ''),
            'proof_sha256': md_sha,
            'review_sha256': json_sha256([identity, 'auto_text_layer', page, locator]),
        }
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def verification_policy_sha256():
    paths = [worker.FACT / name for name in ('FACT_CHECK_AGENT.md', 'factcheck.py')]
    catalog = worker.FACT / 'SOURCES.md'
    if catalog.is_file():
        paths.append(catalog)
    return sha256(''.join(worker.base.sha(path) for path in paths).encode()).hexdigest()


def current_research_complete(case, source_review=None):
    result = case.get('result', {})
    packet = result.get('packet') or {}
    if (result.get('status') != 'complete' or packet.get('research_status') != 'complete'
            or case.get('verification_policy_sha256') != verification_policy_sha256()):
        return False
    review_sha = source_review['review_sha256'] if source_review else None
    if (case.get('source_review_sha256') != review_sha
            or (packet.get('verdict') in CATEGORICAL_VERDICTS and not source_review)):
        return False
    if source_review and (
        case.get('report_id') != source_review['report_id']
        or case.get('claim_id') != source_review['claim_id']
        or case.get('source_sha256') != source_review['packaged_md_sha256']
        or packet.get('quote') != source_review['quote']
    ):
        return False
    try:
        worker.factcheck.validate(packet, {
            'source_sha256': packet['source_sha256'],
            'claims': [{'id': packet['claim_id'], 'quote': packet['quote']}],
            **worker.factcheck.research_policy()})
        worker.factcheck.require_final(packet, result.get('human_review'))
    except (ValueError, KeyError, TypeError):
        return False
    return True


def waiting_for_review(case, source_review):
    result = case.get('result', {})
    if (result.get('review_status') != 'pending_review'
            or case.get('verification_policy_sha256') != verification_policy_sha256()
            or case.get('source_review_sha256') != (source_review or {}).get('review_sha256')):
        return False
    run = Path(result['research_run'])
    packet = result['candidate']
    return (worker.factcheck.results(run, worker.factcheck.load(run)).get(packet['claim_id']) == packet
            and worker.factcheck.read_review(run, packet) is None)


def research_step():
    """Execute the existing project fact agent on an accepted claim without waiting for the entire corpus."""
    for report in registry():
        _, data = inspect_report(report)
        for claim in data['claims']:
            path = research_path(report, claim)
            source_review = source_review_for(report, claim)
            review_sha = source_review['review_sha256'] if source_review else None
            if path.exists():
                previous = worker.base.read(path)
                if (current_research_complete(previous, source_review)
                        or waiting_for_review(previous, source_review)
                        or (previous.get('verification_policy_sha256') == verification_policy_sha256()
                            and previous.get('source_review_sha256') == review_sha
                            and previous.get('retry_after_epoch', 0) > time.time())):
                    continue
            state = {'state': 'researching', 'report_id': report['report_id'], 'claim_id': claim['id'],
                     'updated_at': now(), 'pid': os.getpid(), 'project_agent': '03_Фактчекинг/Агент/FACT_CHECK_AGENT.md'}
            atomic(CONTROL / 'current.json', state)
            snapshot(state)
            result = worker.search_claim({'report': report, 'claim': claim, 'source_review': source_review})
            atomic(path, {'report_id': report['report_id'], 'claim_id': claim['id'],
                          'source_sha256': report['packaged_md_sha256'], 'updated_at': now(), 'result': result,
                          'source_review_sha256': review_sha, 'source_review': source_review,
                          'verification_policy_sha256': verification_policy_sha256(),
                          'retry_after_epoch': 0 if (result.get('status') == 'complete'
                                                     or result.get('review_status') == 'pending_review')
                          else time.time() + 3600})
            finished = {'state': 'research_complete' if result.get('status') == 'complete' else 'research_open',
                        'report_id': report['report_id'], 'claim_id': claim['id'], 'updated_at': now()}
            atomic(CONTROL / 'current.json', finished)
            snapshot(finished)
            return True
    return False


def inspect_report(report):
    source = PROJECT / report['repository_path']
    if worker.base.sha(source) != report['packaged_md_sha256']:
        raise ValueError(f"{report['report_id']}: changed source")
    root = cache_for(report)
    work = root / 'prepared'
    if not work.exists():
        root.mkdir(parents=True, exist_ok=True)
        worker.profile.prepare(source, work, report['report_id'])
    manifest, _ = worker.base.workspace(work)
    worker.profile.policy_for(work)
    if manifest['source_sha256'] != report['packaged_md_sha256']:
        raise ValueError('Cached source version mismatch')
    claims, coverage, accepted, invalid, ids, id_provenance = [], [], [], [], set(), []
    pending_claims = pending_classifications = 0
    presentation_ready_claims = presentation_unready_claims = 0
    for batch in manifest['batches']:
        path = root / 'accepted' / (batch['id'] + '.json')
        published = OUTPUT / report['company'] / 'Текущий_прогон/Ответы' / report['packaged_md_sha256'][:12] / (batch['id'] + '.json')
        legacy = published.parent.parent / published.name
        candidate = published if published.exists() else legacy
        if not path.exists() and candidate.exists():
            saved = worker.base.read(candidate)
            if saved.get('source_sha256') == report['packaged_md_sha256']:
                try:
                    worker.profile.check(work, candidate)
                except (ValueError, KeyError, TypeError) as exc:
                    invalid.append({'batch_id': batch['id'], 'error': str(exc)})
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(candidate.read_bytes())
        if not path.exists():
            continue
        try:
            data, summary = worker.profile.check(work, path)
            data, mapping = canonical_batch(data)
            new_ids = [c['id'] for c in data['claims']]
            if ids.intersection(new_ids):
                raise ValueError('Duplicate claim ID across batches')
            ids.update(new_ids)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            invalid.append({'batch_id': batch['id'], 'error': str(exc)})
            continue
        claims.extend(data['claims'])
        id_provenance.extend(mapping)
        coverage.extend(data['coverage'])
        pending_claims += summary['pending_claims']
        pending_classifications += summary['pending_classifications']
        presentation_ready_claims += summary.get('presentation_ready_claims', 0)
        presentation_unready_claims += summary.get('presentation_unready_claims', len(data['claims']))
        accepted.append(batch['id'])
        published.parent.mkdir(parents=True, exist_ok=True)
        published.write_bytes(path.read_bytes())
    pending_blocks = sum(c['status'] == 'pending' for c in coverage)
    total = len(manifest['batches'])
    researched = [(c, worker.base.read(p)) for c in claims if (p := research_path(report, c)).exists()]
    finished = sum(current_research_complete(case, source_review_for(report, claim))
                   for claim, case in researched)
    result = {
        'report_id': report['report_id'], 'company': report['company'],
        'company_id': report['company_id'], 'pages': report['physical_pages'],
        'source_sha256': report['packaged_md_sha256'],
        'profile_sha256': manifest['prompt_sha256'], 'total_batches': total,
        'accepted_batches': len(accepted), 'candidate_claims': len(claims),
        'pending_blocks': pending_blocks, 'pending_claims': pending_claims,
        'pending_classifications': pending_classifications,
        'presentation_ready_claims': presentation_ready_claims, 'presentation_unready_claims': presentation_unready_claims,
        'research_attempted': len(researched), 'research_finished': finished,
        'invalid_batches': invalid, 'accepted_batch_ids': accepted,
        'esg_counts': dict(Counter(c['block'] for c in claims)),
        'type_counts': dict(Counter(c['type'] for c in claims)),
        'status': extraction_status(total, len(accepted), pending_blocks + pending_claims, invalid,
                                    pending_classifications),
        'pdf_review': 'Полная независимая сверка не подтверждена',
        'factcheck': f'Внешнее исследование: {finished}/{len(claims)} кандидатов; приёмка корпуса открыта',
    }
    return result, {'report_id': report['report_id'], 'source_sha256': report['packaged_md_sha256'],
                    'accepted_batch_ids': accepted, 'expected_batches': total,
                    'complete': False, 'claims': claims, 'coverage': coverage,
                    'id_provenance': id_provenance,
                    'limitation': 'Partial MD extraction; PDF review, semantic recall and external verification remain open.'}


def snapshot(control=None):
    reports, by_company = [], {}
    for report in registry():
        summary, data = inspect_report(report)
        reports.append(summary)
        company = by_company.setdefault(report['company_id'], {'name': report['company'], 'reports': []})
        company['reports'].append(summary)
        target = OUTPUT / report['company'] / 'Текущий_прогон'
        atomic(target / (report['report_id'] + '.json'), data)
    stamp = now()
    totals = {key: sum(r[key] for r in reports) for key in
              ('pages', 'total_batches', 'accepted_batches', 'candidate_claims', 'pending_blocks', 'pending_claims',
               'pending_classifications')}
    totals.update({key: sum(r.get(key, 0) for r in reports) for key in ('research_attempted', 'research_finished', 'presentation_ready_claims', 'presentation_unready_claims')})
    payload = {'updated_at': stamp, 'companies': len(by_company), 'reports': len(reports),
               'totals': totals, 'control': control or {}, 'report_status': reports}
    atomic(HERE / 'status.json', payload)
    for company in by_company.values():
        rows = company['reports']
        lines = [f"# Сводка — {company['name']}", '', f'Обновлено: {stamp}.', '',
                 'Рабочий результат. Кандидатное заявление не означает подтверждённый факт. '
                 'Полная сверка с PDF, независимая полнота и массовый фактчекинг остаются открытыми.', '',
                 '| Отчёт | Страниц | Принято партий | Кандидатов | Открытых блоков | Требуют PDF | Неоднозначных классификаций | Внешних исследований | Статус |',
                 '|---|---:|---:|---:|---:|---:|---:|---:|---|']
        for row in rows:
            lines.append(f"| {row['report_id']} | {row['pages']} | {row['accepted_batches']}/{row['total_batches']} | "
                         f"{row['candidate_claims']} | {row['pending_blocks']} | {row['pending_claims']} | "
                         f"{row['pending_classifications']} | {row.get('research_finished', 0)} | {row['status']} |")
        lines += ['', 'Открытые блоки посчитаны только в принятых партиях; непройденные партии в этот счётчик не входят.', '',
                  '[Данные текущего прогона](Текущий_прогон/). Сохранены точные цитаты, страницы, тип, E/S/G, '
                  'числовой контекст и основания методики. Прежние пилотные Excel/CSV сохранены отдельно.', '']
        path = OUTPUT / company['name'] / 'Сводка_компании.md'
        path.write_text('\n'.join(lines), encoding='utf-8')
        readme = path.with_name('README.md')
        if readme.exists():
            text = readme.read_text(encoding='utf-8')
            marker = '> Актуальный статус: [сводка компании](Сводка_компании.md). '
            if marker not in text:
                pos = text.find('\n') + 1
                text = text[:pos] + '\n' + marker + 'Ниже сохранены сведения прежнего пилота/подготовки.\n' + text[pos:]
                readme.write_text(text, encoding='utf-8')
    fields = ['report_id', 'company', 'pages', 'total_batches', 'accepted_batches', 'candidate_claims',
              'pending_blocks', 'pending_claims', 'pending_classifications', 'presentation_ready_claims', 'presentation_unready_claims', 'research_attempted', 'research_finished', 'status', 'pdf_review', 'factcheck']
    with (HERE / 'Сводка_прогона.csv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields, delimiter=';', extrasaction='ignore')
        writer.writeheader(); writer.writerows(reports)
    return payload


@contextmanager
def exclusive(directory=None, *, wait=False):
    directory = CONTROL if directory is None else directory
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / 'runner.lock').open('a+b') as lock:
        if os.name == 'nt':
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(lock, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def run(watch, stage='all'):
    with exclusive():
        # One executor owns the shared accepted cache. The existing SSH worker obeys this pause.
        (STATE / 'PAUSED').write_text('Local corpus controller owns extraction; see 06_Прогон_корпуса.\n',
                                      encoding='utf-8')
        failures = 0
        blocked_reports = {}
        turn = 1 if stage == 'all' else 0
        while not (CONTROL / 'STOP').exists():
            status = snapshot({'state': 'selecting', 'pid': os.getpid(), 'validation_blocks': blocked_reports})
            todo = next((r for r in status['report_status']
                         if (r['accepted_batches'] < r['total_batches'] or r.get('presentation_unready_claims', 0))
                         and r['report_id'] not in blocked_reports), None)
            if stage == 'factcheck' or (stage == 'all' and (turn % 2 or not todo)):
                if research_step():
                    turn += 1
                    if not watch:
                        return
                    continue
                if stage == 'factcheck':
                    snapshot({'state': 'research_queue_waiting', 'updated_at': now(),
                              'next_required': 'New accepted claims or review of partial/blocked research.'})
                    return
            if not todo:
                snapshot({'state': 'awaiting_quality_review', 'validation_blocks': blocked_reports,
                          'next_required': 'Independent PDF/semantic review and external fact-checking before final exports.'})
                return
            report = next(r for r in registry() if r['report_id'] == todo['report_id'])
            root = cache_for(report)
            attempt = CONTROL / 'attempts' / report['report_id'] / str(time.time_ns())
            attempt.mkdir(parents=True)
            old = root / 'model/response.json'
            if old.exists():
                shutil.copy2(old, attempt / 'previous_response.json')
            atomic(CONTROL / 'current.json', {'state': 'extracting', 'report_id': report['report_id'], 'updated_at': now()})
            try:
                result = worker.process(report, 1, batch_timeout=900)
            except Exception as exc:
                result = {'status': 'failed', 'reason': f'{type(exc).__name__}: {exc}', 'processed': todo['accepted_batches']}
            if old.exists():
                shutil.copy2(old, attempt / 'response.json')
            atomic(attempt / 'result.json', result)
            turn += 1
            after, _ = inspect_report(report)
            if (after['accepted_batches'] > todo['accepted_batches']
                    or after.get('presentation_ready_claims', 0) > todo.get('presentation_ready_claims', 0)):
                failures = 0
                snapshot({'state': 'running', 'last_report': report['report_id'], 'updated_at': now()})
                print(f"{now()} {report['report_id']}: {after['accepted_batches']}/{after['total_batches']}", flush=True)
            else:
                failures += 1
                logs = sorted(root.glob('*.log'), key=lambda p: p.stat().st_mtime)
                tail = logs[-1].read_text(encoding='utf-8', errors='replace')[-20000:] if logs else ''
                network = bool(re.search(r'reconnect|timed? ?out|routing discovery|403 Forbidden|401 Unauthorized|connection|stream disconnected', tail, re.I))
                reason = 'model_connection_unavailable' if network else 'response_validation_failed'
                if not network:
                    blocked_reports[report['report_id']] = reason
                delay = min(300, 30 * 2 ** min(failures - 1, 4))
                state = {'state': 'waiting_for_model' if network else 'validation_block',
                         'report_id': report['report_id'], 'reason': reason,
                         'retry_seconds': delay, 'updated_at': now(), 'pid': os.getpid()}
                atomic(CONTROL / 'current.json', state)
                snapshot(state)
                print(json.dumps(state, ensure_ascii=False), flush=True)
                if watch and network:
                    time.sleep(delay)
            if not watch:
                return
        stopped = {'state': 'stopped_by_control_file', 'updated_at': now()}
        atomic(CONTROL / 'current.json', stopped)
        snapshot(stopped)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', action='store_true')
    p.add_argument('--watch', action='store_true')
    p.add_argument('--stage', choices=['all', 'extraction', 'factcheck'], default='all')
    p.add_argument('--source-reviews', type=Path, help='JSON registry of verified PDF source reviews')
    args = p.parse_args()
    if args.source_reviews is not None:
        SOURCE_REVIEW_PATH = args.source_reviews.resolve()
        try:
            load_review_file(SOURCE_REVIEW_PATH)
        except (OSError, ValueError) as exc:
            p.error(f'invalid --source-reviews: {exc}')
    if args.run:
        run(args.watch, args.stage)
    else:
        s = snapshot({'state': 'prepared', 'updated_at': now()})
        print(json.dumps({'companies': s['companies'], 'reports': s['reports'], **s['totals']}, ensure_ascii=False))
