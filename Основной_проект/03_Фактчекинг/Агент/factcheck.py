#!/usr/bin/env python3
"""Portable evidence ledger. No model, API or search is executed by this CLI."""
import argparse
import contextlib
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urldefrag

SCHEMA = 'esg-factcheck-1.0'
VERDICTS = {'true', 'false', 'partial', 'insufficient_evidence', 'not_due'}
AXES = ('entity', 'period', 'boundary', 'metric', 'unit')
HERE = Path(__file__).resolve().parent


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.tmp')
    temp.write_bytes(data)
    os.replace(temp, path)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def timestamp(value):
    require(nonempty(value), 'timestamp required')
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(dt.tzinfo is not None, 'timestamp must include timezone')


@contextlib.contextmanager
def lock(run):
    path = Path(run) / '.lock'
    try:
        path.mkdir()
    except FileExistsError:
        raise ValueError('run locked; concurrent writer or stale .lock; inspect before removing')
    try:
        yield
    finally:
        path.rmdir()


RISK_CATEGORIES = ('rosp_enforcement', 'rost_enforcement', 'court_cases', 'media_incidents')
STAGES = ('disclosures', 'registry', 'courts', 'regulators', 'media')
CATEGORY_STAGE = {'court_cases': 'courts', 'rosp_enforcement': 'regulators',
                  'rost_enforcement': 'regulators', 'media_incidents': 'media'}
ASSURANCE = {'unspecified': 85, 'limited': 90, 'reasonable': 100}


def research_policy():
    return {'required_risk_categories': list(RISK_CATEGORIES),
            'required_search_stages': list(STAGES)}


def document(url):
    return urldefrag(url).url.rstrip('/')


def validate_search_path(searches, sources, complete):
    covered, media, followed = [], set(), set()
    previous_time = None
    for q in searches:
        stage = q.get('stage')
        require(stage in (*STAGES, 'primary'), 'unknown search stage')
        if 'category' in q:
            require(CATEGORY_STAGE.get(q['category']) == stage, 'risk category in wrong stage')
        when = datetime.fromisoformat(q['searched_at'].replace('Z', '+00:00'))
        require(previous_time is None or previous_time <= when, 'searches must be chronological')
        previous_time = when
        if stage == 'primary':
            mid = q.get('media_id')
            require(mid in media, 'primary follow-up needs an earlier media source')
            followed.add(mid)
            continue
        if stage == 'media':
            media.update(q['source_ids'])
        if q['status'] == 'completed' and stage not in covered:
            covered.append(stage)
    media_urls = {document(sources[mid]['url']) for mid in media}
    for q in searches:
        if q['stage'] == 'primary':
            for sid in q['source_ids']:
                source = sources[sid]
                require(document(source['url']) not in media_urls and source['access'] != 'snippet'
                        and source['independence'] in {'independent', 'issuer'},
                        'media follow-up requires a distinct opened record')
    if complete:
        require(covered == list(STAGES), 'complete research needs all five ordered search stages')
        require(media == followed, 'follow each media lead to the primary record or document the failed attempt')
    return media_urls


def assurance_score(e, sources, media_urls):
    """Only a scoped independent assurance statement can raise the baseline."""
    if 'assurance' not in e:
        return 80
    a = e['assurance']
    require(isinstance(a, dict) and a.get('level') in ASSURANCE, 'invalid assurance level')
    report = sources.get(a.get('source_id'))
    source = sources[e['source_id']]
    require(report and report['independence'] == 'independent' and report['access'] != 'snippet'
            and report['origin_group'].strip().casefold() != source['origin_group'].strip().casefold()
            and document(report['url']) not in media_urls
            and document(report['url']) != document(source['url']),
            'assurance requires a separate independent report')
    require(nonempty(a.get('locator')) and nonempty(a.get('quote')) and a['quote'] in report['content']
            and nonempty(a.get('scope_reason')), 'assurance needs exact quote, locator and scope reason')
    require(all(a.get(axis) == 'matched' and e['alignment'][axis]['status'] == 'matched'
                for axis in ('entity', 'period', 'boundary', 'metric')),
            'assurance must cover this entity, period, boundary and metric')
    return ASSURANCE[a['level']]


PRIMARY_RECORD_TYPES = {
    'ownership': {'ownership_disclosure', 'company_register', 'court_decision'},
    'disclosed_quantity': {'accounting_record', 'statistical_record', 'audited_report'},
    'announced_commitment': {'official_announcement', 'signed_agreement'},
    'factual_event': {'event_record', 'onsite_report', 'regulator_record', 'court_decision'},
    'legal_fact': {'signed_agreement', 'court_decision', 'regulator_record', 'company_register'},
    'declared_policy': {'approved_policy'},
}


def primary_record_basis(evidence, source, target, original_quote, original_url=None):
    """Check declared record fitness separately from publisher independence.

    Whether a record is authentic, competent and correctly interpreted is still
    the reviewer's judgment; these fields make that judgment inspectable.
    """
    basis = evidence.get('evidence_basis')
    if basis is None:
        return False
    require(isinstance(basis, dict) and basis.get('kind') == 'authoritative_primary',
            'invalid evidence_basis')
    kind = basis.get('claim_kind')
    require(kind in PRIMARY_RECORD_TYPES and basis.get('record_type') in PRIMARY_RECORD_TYPES[kind],
            'primary record type is not competent for the declared claim kind')
    for key in ('competence', 'why_sufficient', 'source_locator', 'statement_scope', 'record_id', 'source_url'):
        require(nonempty(basis.get(key)), f'primary evidence basis {key} required')
    require(basis['source_url'] == source['url'], 'primary basis belongs to another source')
    require(basis.get('reviewed_record') is True and basis.get('not_circular') is True,
            'primary record must be read and distinct from a circular repetition')
    if kind == 'declared_policy':
        require(target['assessment_object'] == 'principle' and target.get('principle_test') == 'documented_policy',
                'an approved policy verifies a documented principle, not its universal implementation')
    elif kind == 'announced_commitment':
        require(target['assessment_object'] == 'promise_made',
                'an announcement verifies that a promise was made, not its fulfillment')
    else:
        require(target['assessment_object'] in {'reported_fact', 'promise_fulfillment'},
                'primary record does not operationalize a general principle')
    if kind == 'disclosed_quantity':
        require(evidence['quote'].strip() != original_quote.strip(),
                'repeating the original quantitative claim is not an underlying record')
        if original_url:
            require(source['url'].split('#')[0] != original_url.split('#')[0],
                    'quantitative verification needs a distinct underlying or comparative record')
    return True


def prepare(source, run, prompt=None):
    source, run = Path(source), Path(run)
    require(not run.exists(), 'output exists; use next to resume')
    raw = source.read_bytes()
    obj = json.loads(raw.decode('utf-8-sig'))
    rows = obj if isinstance(obj, list) else obj.get('claims', obj.get('rows'))
    require(isinstance(rows, list), 'claims/rows array required')
    extraction_manifest = obj.get('manifest', {}) if isinstance(obj, dict) else {}
    batch_ids = {b['id'] for b in extraction_manifest.get('batches', [])}
    if batch_ids:
        coverage = obj.get('coverage', [])
        accepted = obj.get('accepted_batch_ids')
        batches_complete = ('accepted_batch_ids' not in obj or
                            (isinstance(accepted, list) and all(nonempty(i) for i in accepted)
                             and len(accepted) == len(batch_ids) and set(accepted) == batch_ids))
        coverage_complete = (batches_complete and isinstance(coverage, list) and bool(coverage)
                             and all(e.get('status') in {'extracted', 'excluded'} for e in coverage)
                             and all(c.get('source_status') != 'needs_pdf_review'
                                     and c.get('decision', {}).get('classification_status') != 'pending'
                                     for c in rows))
    else:
        coverage_complete = False
    require(isinstance(rows, list) and (rows or coverage_complete), 'claims required unless full extraction had no claims')
    ledger = []
    for i, row in enumerate(rows):
        require(isinstance(row, dict), 'claim must be object')
        quote = row.get('quote', row.get('statement'))
        require(nonempty(quote), f'row {i}: quote/statement required')
        ledger.append({'id': f'C{i+1:06}', 'source_id': row.get('id', row.get('claim_id')),
                       'input_index': i, 'quote': quote, 'original': row})
    prompt = Path(prompt) if prompt else HERE / 'FACT_CHECK_AGENT.md'
    prompt_bytes = prompt.read_bytes()
    plan = {'schema_version': SCHEMA, 'source_sha256': digest(raw), 'claims': ledger,
            'report_id': extraction_manifest.get('report_id'), 'md_sha256': extraction_manifest.get('source_sha256'),
            'extraction_coverage_complete': coverage_complete,
            'search_directions': ['support', 'contradiction'],
            **research_policy(),
            'primary_record_types': {k: sorted(v) for k, v in PRIMARY_RECORD_TYPES.items()},
            'instruction': 'Researcher must specify atomic aspects, entity/period/boundary, then run both search directions. This is a queue, not completed research.'}
    files = {'input.json': raw, 'plan.json': encoded(plan), 'prompt.md': prompt_bytes}
    catalog = HERE / 'SOURCES.md'
    if catalog.is_file():
        files['SOURCES.md'] = catalog.read_bytes()
    run.mkdir(parents=True)
    for name, data in files.items():
        atomic(run / name, data)
    manifest = {'schema_version': SCHEMA, 'files': {n: digest(b) for n, b in files.items()},
                'claims_count': len(ledger)}
    atomic(run / 'manifest.json', encoded(manifest))
    atomic(run / 'manifest.sha256', digest(encoded(manifest)).encode())
    (run / 'results').mkdir()
    return manifest


def load(run):
    run = Path(run)
    raw = (run / 'manifest.json').read_bytes()
    require(digest(raw) == (run / 'manifest.sha256').read_text(), 'manifest changed')
    m = json.loads(raw)
    require(m['schema_version'] == SCHEMA, 'schema mismatch')
    for name, expected in m['files'].items():
        require(digest((run / name).read_bytes()) == expected, f'changed snapshot: {name}')
    return read(run / 'plan.json')


def canonical_response(packet):
    """Translate legacy responses without changing the bytes used for review and replay."""
    if isinstance(packet, dict) and packet.get('verdict') == 'not_verifiable':
        return {**packet, 'verdict': 'insufficient_evidence' if packet.get('research_status') == 'complete' else None}
    return packet


def validate(packet, plan):
    evaluate(packet, plan)
    return packet


def evaluate(packet, plan, *, _claims_by_id=None):
    require(isinstance(packet, dict), 'packet object required')
    strict = 'required_search_stages' in plan
    if strict:
        require(plan['required_search_stages'] == list(STAGES), 'unsupported search stages')
        require(not any(key in packet for key in ('human_review', 'reliability', 'review_status')),
                'review and reliability are computed outside the researcher packet')
    require(packet.get('schema_version') == SCHEMA, 'schema mismatch')
    require(packet.get('source_sha256') == plan['source_sha256'], 'wrong input hash')
    cid = packet.get('claim_id')
    require(isinstance(cid, str), 'unknown claim ID')
    claim = (_claims_by_id.get(cid) if _claims_by_id is not None
             else next((c for c in plan['claims'] if c['id'] == cid), None))
    require(claim is not None, 'unknown claim ID')
    require(packet.get('quote') == claim['quote'], 'claim quote changed')
    original_url = claim.get('original', {}).get('source_url')
    require(nonempty(packet.get('reviewer')), 'reviewer required')
    timestamp(packet.get('checked_at'))
    require(type(packet.get('revision')) is int and packet['revision'] >= 1, 'revision integer >=1 required')
    state = packet.get('research_status')
    require(state in {'complete', 'partial', 'blocked'}, 'invalid research status')
    require(nonempty(packet.get('reason')), 'reason required')
    target = packet.get('target', {})
    for name in ('proposition', 'entity', 'period', 'boundary', 'assessment_object'):
        require(nonempty(target.get(name)), f'target.{name} required (use explicit unknown)')
    require(target['assessment_object'] in {'reported_fact', 'promise_made', 'promise_fulfillment', 'principle'}, 'invalid assessment_object')
    sources = packet.get('sources', [])
    searches = packet.get('searches', [])
    evidence = packet.get('evidence', [])
    require(all(isinstance(x, list) for x in (sources, searches, evidence)), 'sources/searches/evidence arrays required')
    def index(items, label):
        require(all(isinstance(x, dict) and nonempty(x.get('id')) for x in items), f'{label}: IDs required')
        d = {x['id']: x for x in items}
        require(len(d) == len(items), f'duplicate {label} ID')
        return d
    sm = index(sources, 'source'); qm = index(searches, 'search'); em = index(evidence, 'evidence')
    for s in sources:
        for k in ('url', 'publisher', 'origin_group', 'origin_basis', 'event_period', 'locator', 'content', 'tool_ref'):
            require(nonempty(s.get(k)), f'source.{k} required')
        require(s['url'].startswith(('https://', 'http://')), 'source URL must be http(s)')
        timestamp(s.get('retrieved_at'))
        require('publication_date' in s, 'publication_date required; null only with explanation')
        if s['publication_date'] is None:
            require(nonempty(s.get('publication_date_note')), 'unknown publication date must be explained')
        else:
            datetime.fromisoformat(s['publication_date'])
        require(s.get('access') in {'full_text', 'excerpt', 'snippet'}, 'invalid access')
        require(s.get('independence') in {'independent', 'issuer', 'issuer_republication', 'unknown'}, 'invalid independence')
        require(s.get('content_sha256') == digest(s['content'].encode()), 'source content hash mismatch')
    for q in searches:
        for k in ('query', 'tool', 'tool_ref', 'outcome_note'):
            require(nonempty(q.get(k)), f'search.{k} required')
        timestamp(q.get('searched_at'))
        require(q.get('direction') in {'support', 'contradiction'}, 'invalid search direction')
        require(q.get('status') in {'completed', 'blocked'}, 'invalid search status')
        require(isinstance(q.get('source_ids'), list), 'search source_ids required')
        require(set(q['source_ids']) <= sm.keys(), 'unknown search source')
        require(q['status'] != 'blocked' or not q['source_ids'], 'blocked search cannot return sources')
    require(all(any(s['id'] in q['source_ids'] for q in searches) for s in sources), 'source has no search provenance')
    directions = {q['direction'] for q in searches if q['status'] == 'completed'}
    if state == 'complete':
        require(directions == {'support', 'contradiction'}, 'completed research requires both directions')
    required = plan.get('required_risk_categories', [])
    if required or 'risk_checks' in packet:
        expected = set(required or RISK_CATEGORIES)
        checks = packet.get('risk_checks')
        require(isinstance(checks, list) and all(isinstance(c, dict) for c in checks),
                'risk_checks required: Rosprirodnadzor, Rostechnadzor, courts and media incidents')
        require(len(checks) == len(expected) and {c.get('category') for c in checks} == expected,
                'each required risk category must be checked exactly once')
        for check in checks:
            for key in ('finding', 'entity_scope', 'period_scope'):
                require(nonempty(check.get(key)), f'risk check {key} required')
            indexes = check.get('search_indexes')
            require(isinstance(indexes, list) and (indexes or state != 'complete')
                    and all(type(i) is int and 0 <= i < len(searches) for i in indexes)
                    and len(indexes) == len(set(indexes)), 'risk check needs real search indexes')
            queries = [searches[i] for i in indexes]
            require(all(q.get('category') == check['category'] for q in queries),
                    'risk check search category mismatch')
            if state == 'complete':
                require(any(q['status'] == 'completed' for q in queries),
                        'completed research requires a completed search for each risk category')
    media_urls = validate_search_path(searches, sm, state == 'complete') if strict else set()
    scores = {}
    for e in evidence:
        require(e.get('source_id') in sm, 'unknown evidence source')
        require(nonempty(e.get('quote')) and e['quote'] in sm[e['source_id']]['content'], 'evidence quote not exact in snapshot')
        require(e.get('relation') in {'supports', 'contradicts', 'context'}, 'invalid relation')
        require(nonempty(e.get('reason')), 'evidence interpretation required')
        align = e.get('alignment', {})
        for axis in AXES:
            a = align.get(axis, {})
            require(a.get('status') in {'matched', 'not_applicable', 'mismatch', 'unknown'} and nonempty(a.get('reason')), f'alignment {axis} missing')
        if 'evidence_basis' in e:
            require(primary_record_basis(e, sm[e['source_id']], target, packet['quote'], original_url),
                    'empty primary record basis')
        if strict:
            scores[e['id']] = assurance_score(e, sm, media_urls)
    def usable(eid, relation, *, decisive=True):
        e = em[eid]; s = sm[e['source_id']]
        own_document = bool(original_url and document(s['url']) == document(original_url))
        if own_document:
            excerpt, quote = (' '.join(text.split()) for text in (e['quote'], packet['quote']))
            if excerpt in quote or quote in excerpt:
                return False
        # Every supplied basis has already passed primary_record_basis above.
        fit = (s['independence'] == 'independent' and not own_document) or 'evidence_basis' in e
        if strict and decisive:
            fit = ('evidence_basis' in e and document(s['url']) not in media_urls
                   and s['independence'] in {'issuer', 'independent'}
                   and e['alignment']['entity']['status'] == 'matched'
                   and (e['evidence_basis']['claim_kind'] != 'disclosed_quantity'
                        or all(e['alignment'][axis]['status'] == 'matched' for axis in AXES)))
        return (e['relation'] == relation and s['access'] != 'snippet' and fit
                and all(e['alignment'][a]['status'] in {'matched', 'not_applicable'} for a in AXES))
    aspects = packet.get('aspects', [])
    require(isinstance(aspects, list) and aspects, 'atomic aspects required')
    index(aspects, 'aspect')
    aspect_scores = {}
    for a in aspects:
        require(nonempty(a.get('proposition')) and nonempty(a.get('reason')), 'aspect proposition/reason required')
        require(a.get('status') in {'supported', 'contradicted', 'unresolved'}, 'invalid aspect status')
        ids = a.get('evidence_ids')
        require(isinstance(ids, list) and len(ids) == len(set(ids)) and set(ids) <= em.keys(), 'invalid evidence links')
        if a['status'] != 'unresolved':
            rel = 'supports' if a['status'] == 'supported' else 'contradicts'
            decisive_ids = [eid for eid in ids if usable(eid, rel)]
            require(decisive_ids, 'decisive aspect needs competent primary, non-snippet, aligned evidence')
            if strict:
                aspect_scores[a['id']] = max(scores[eid] for eid in decisive_ids)
            opposite = 'contradicts' if rel == 'supports' else 'supports'
            # Preserve all relevant evidence. Contradictions cannot disappear through selective aspect links.
            conflicts = [eid for eid in ids if usable(eid, opposite, decisive=False)]
            if conflicts:
                require(nonempty(a.get('conflict_resolution')), 'conflicting evidence requires adjudication rationale')
    used = {eid for a in aspects for eid in a['evidence_ids']}
    require(set(em) <= used, 'all evidence must be accounted for in aspects')
    verdict = canonical_response(packet).get('verdict')
    if state == 'complete':
        require(verdict in VERDICTS, 'invalid verdict')
    else:
        require('verdict' in packet and verdict is None, 'unfinished research requires verdict=null')
    statuses = {a['status'] for a in aspects}
    if verdict in {'true', 'false', 'partial'}:
        require(state == 'complete', 'decisive verdict requires completed research')
        sr = packet.get('source_review', {})
        require(sr.get('status') == 'verified' and nonempty(sr.get('method')) and nonempty(sr.get('locator')), 'original claim source must be reviewed before decisive verdict')
        require(packet.get('aspect_coverage_confirmed') is True and nonempty(packet.get('aspect_coverage_reason')), 'reviewer must confirm atomic aspect coverage')
        require('unknown' not in {target['entity'].lower(), target['period'].lower(), target['boundary'].lower()}, 'unknown target scope prevents decisive verdict')
        require(statuses == {'supported'} if verdict == 'true' else statuses == {'contradicted'} if verdict == 'false' else statuses == {'supported', 'contradicted'}, 'verdict inconsistent with aspect outcomes')
    if verdict == 'insufficient_evidence':
        require(state == 'complete' and 'unresolved' in statuses, 'insufficient means both directions searched and unresolved aspects')
    if verdict == 'not_due':
        require(state == 'complete' and target['assessment_object'] == 'promise_fulfillment', 'not_due only for researched fulfillment target')
        due = datetime.fromisoformat(target.get('due_date', ''))
        require(due.date() > datetime.fromisoformat(packet['checked_at'].replace('Z', '+00:00')).date(), 'deadline has passed')
        require(nonempty(target.get('deadline_basis')), 'deadline basis required')
    if target['assessment_object'] == 'promise_fulfillment' and verdict in {'true', 'false', 'partial'}:
        require(nonempty(target.get('due_date')) and nonempty(target.get('deadline_basis')), 'fulfillment deadline required')
        due = datetime.fromisoformat(target['due_date']).date()
        require(due <= datetime.fromisoformat(packet['checked_at'].replace('Z', '+00:00')).date(), 'promise not yet due; no failure verdict')
    if not strict:
        return None
    return {'by_aspect': aspect_scores,
            'score': min(aspect_scores.values()) if verdict in {'true', 'false', 'partial'} else None}


def results(run, plan):
    latest = {}
    claims_by_id = {c['id']: c for c in plan['claims']}
    require(len(claims_by_id) == len(plan['claims']), 'duplicate claim ID')
    for path in sorted((Path(run) / 'results').glob('*.json')):
        raw = path.read_bytes()
        require(digest(raw) == path.with_suffix('.sha256').read_text(), f'changed checkpoint {path.name}')
        p = json.loads(raw)
        evaluate(p, plan, _claims_by_id=claims_by_id)
        expected = f"{p['claim_id']}.r{p['revision']:06}.json"
        require(path.name == expected, 'checkpoint filename mismatch')
        latest.setdefault(p['claim_id'], []).append(p)
    out = {}
    for cid, history in latest.items():
        history.sort(key=lambda p: p['revision'])
        require([p['revision'] for p in history] == list(range(1, len(history)+1)), 'revision gap or duplicate')
        out[cid] = history[-1]
    return out


def ingest(run, response):
    with lock(run):
        plan = load(run); old = results(run, plan)
        packet = validate(canonical_response(read(response)), plan)
        cid = packet['claim_id']
        require(packet['revision'] == old.get(cid, {}).get('revision', 0) + 1, 'revision must increment; checkpoints cannot overwrite')
        path = Path(run) / 'results' / f"{cid}.r{packet['revision']:06}.json"
        raw = encoded(packet)
        atomic(path.with_suffix('.sha256'), digest(raw).encode())
        atomic(path, raw)
        return {'accepted': cid, 'revision': packet['revision']}


def needs_review(packet):
    return (packet['research_status'] == 'complete'
            and any(e['relation'] == 'contradicts' for e in packet['evidence']))


def review_path(run, packet):
    return Path(run) / 'reviews' / f"{packet['claim_id']}.r{packet['revision']:06}.json"


def packet_digest(packet):
    return digest(json.dumps(packet, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode())


def validate_review(packet, decision):
    require(isinstance(decision, dict) and decision.get('decision') in ('approve', 'return'),
            'manual review required')
    require(decision.get('packet_sha256') == packet_digest(packet)
            and decision.get('revision') == packet['revision']
            and decision.get('claim_id') == packet['claim_id'], 'review belongs to another revision')
    require(nonempty(decision.get('reviewer')) and
            decision['reviewer'].strip().casefold() != packet['reviewer'].strip().casefold()
            and nonempty(decision.get('reason')), 'separate reviewer and reason required')
    timestamp(decision.get('reviewed_at'))
    require(decision['decision'] == 'return' or decision.get('checked_originals') is True,
            'confirm manual comparison of original claim and primary records')


def require_final(packet, decision):
    if needs_review(packet):
        validate_review(packet, decision)
        require(decision['decision'] == 'approve', 'returned for revision')


def read_review(run, packet):
    path = review_path(run, packet)
    if not path.exists():
        return None
    raw = path.read_bytes()
    require(digest(raw) == path.with_suffix('.sha256').read_text(), 'changed human review')
    decision = json.loads(raw)
    validate_review(packet, decision)
    return decision


def review(run, claim_id, revision, reviewer, decision, reason, checked_originals=False):
    with lock(run):
        plan = load(run)
        packet = results(run, plan).get(claim_id)
        require(packet and packet['revision'] == revision, 'review must target latest revision')
        require('required_search_stages' in plan and needs_review(packet), 'no review requested')
        path = review_path(run, packet)
        require(not path.exists(), 'revision already reviewed')
        record = {'claim_id': claim_id, 'revision': revision, 'packet_sha256': packet_digest(packet),
                  'reviewer': reviewer, 'decision': decision, 'reason': reason,
                  'checked_originals': checked_originals, 'reviewed_at': datetime.now(timezone.utc).isoformat()}
        validate_review(packet, record)
        raw = encoded(record)
        atomic(path.with_suffix('.sha256'), digest(raw).encode())
        atomic(path, raw)
        return record


def disposition(run, plan, packet):
    if not packet:
        return 'not_researched', None
    if 'required_search_stages' not in plan or not needs_review(packet):
        return packet['research_status'], None
    decision = read_review(run, packet)
    if decision is None:
        return 'pending_review', None
    return ('complete' if decision['decision'] == 'approve' else 'returned'), decision


def queue(run, manual=False):
    plan = load(run)
    done = results(run, plan)
    rows = []
    for c in plan['claims']:
        packet = done.get(c['id'])
        state, decision = disposition(run, plan, packet)
        if state == 'complete' or (state == 'pending_review') != manual:
            continue
        row = {'claim_id': c['id'], 'quote': c['quote'], 'original': c['original'], 'research_status': state}
        if manual:
            row.update(revision=packet['revision'], candidate=packet)
        else:
            row['next_revision'] = (packet or {}).get('revision', 0) + 1
            if decision:
                row['return_reason'] = decision['reason']
        rows.append(row)
    return rows


def export_row(run, plan, claim, packet):
    state, decision = disposition(run, plan, packet)
    # Keep the original assessment for exact checkpoint and human-review matching.
    verdict = canonical_response(packet)['verdict'] if state == 'complete' else None
    row = {**claim, 'assessment': packet, 'research_status': state, 'verdict': verdict}
    if decision:
        row['human_review'] = decision
    if state in {'pending_review', 'returned'}:
        row.update(assessment=None, candidate=packet)
    if state == 'complete' and 'required_search_stages' in plan:
        row['reliability'] = evaluate(packet, plan)
    return row


def export(run, output, allow_partial=False):
    with lock(run):
        plan = load(run); done = results(run, plan)
        rows = [export_row(run, plan, c, done.get(c['id'])) for c in plan['claims']]
        pending = [r for r in rows if r['research_status'] != 'complete']
        require(not pending or allow_partial, 'unresearched/unfinished rows; use --allow-partial for explicit draft')
        target = Path(str(output) + ('_draft' if pending else ''))
        require(not target.exists(), 'export output exists')
        # A partial search must never be counted as a partly true statement.
        counts = Counter(r['verdict'] for r in rows if r['verdict'] is not None)
        counts.update('unfinished' if r['research_status'] in {'partial', 'blocked'}
                      else r['research_status'] for r in pending)
        summary = {'schema_version': SCHEMA, 'status': 'partial' if pending else 'research_complete',
                   'total': len(rows), 'unfinished': len(pending),
                   'report_id': plan.get('report_id'), 'md_sha256': plan.get('md_sha256'),
                   'extraction_coverage_complete': plan.get('extraction_coverage_complete', False),
                   'verdict_counts': dict(counts),
                   'limitation': 'Structural/provenance checks only. Reviewer judgments of independence, alignment, aspect completeness and truth are not mechanically proven. Research completion is not factual certainty or proof of greenwashing.'}
        strict = 'required_search_stages' in plan
        if strict:
            summary['pending_review'] = sum(r['research_status'] == 'pending_review' for r in pending)
        target.mkdir(parents=True)
        atomic(target / 'claims.json', encoded({'claims': rows}))
        atomic(target / 'summary.json', encoded(summary))
        with (target / 'claims.csv').open('w', encoding='utf-8-sig', newline='') as f:
            w = csv.writer(f, delimiter=';')
            extra = ['reliability', 'human_reviewer'] if strict else []
            w.writerow(['id','source_id','page','type','block','quote','research_status','verdict','reason','sources', *extra])
            for r in rows:
                a = r['assessment'] or {}; o = r['original']
                srcs = (a or r.get('candidate', {})).get('sources') or []
                note = {'pending_review': 'Нужна ручная сверка с оригиналами',
                        'returned': 'Возвращено на доработку'}.get(r['research_status'], 'Поиск ещё не выполнен')
                sources_cell = ' | '.join(f"{s.get('publisher','')}: {s.get('url','')}".strip(' :') for s in srcs)
                quality = [r.get('reliability', {}).get('score'), r.get('human_review', {}).get('reviewer')]
                w.writerow([r['id'],r['source_id'],o.get('page',o.get('pdf_page','')),o.get('type',o.get('claim_type','')),o.get('block',''),r['quote'],r['research_status'],r['verdict'] if a else r['research_status'],a.get('reason',note),sources_cell,
                            *(quality if strict else [])])
        return {'output': str(target), **summary}


def main():
    ap = argparse.ArgumentParser(description=__doc__); sub = ap.add_subparsers(dest='command', required=True)
    p = sub.add_parser('prepare'); p.add_argument('source'); p.add_argument('run'); p.add_argument('--prompt')
    p = sub.add_parser('review')
    p.add_argument('run')
    p.add_argument('claim_id')
    p.add_argument('--revision', type=int, required=True)
    p.add_argument('--reviewer', required=True)
    p.add_argument('--decision', choices=('approve', 'return'), required=True)
    p.add_argument('--reason', required=True)
    p.add_argument('--checked-originals', action='store_true')
    for name in ('next','check','pending'):
        p = sub.add_parser(name); p.add_argument('run')
    p = sub.add_parser('ingest'); p.add_argument('run'); p.add_argument('response')
    p = sub.add_parser('export'); p.add_argument('run'); p.add_argument('output'); p.add_argument('--allow-partial',action='store_true')
    args = ap.parse_args()
    try:
        if args.command == 'prepare': result = prepare(args.source,args.run,args.prompt)
        elif args.command in ('next', 'pending'): result = queue(args.run, args.command == 'pending')
        elif args.command == 'review':
            result = review(args.run, args.claim_id, args.revision, args.reviewer, args.decision,
                            args.reason, args.checked_originals)
        elif args.command == 'check':
            plan = load(args.run); result = {'valid_checkpoints':len(results(args.run,plan)), 'total':len(plan['claims'])}
        elif args.command == 'ingest': result = ingest(args.run,args.response)
        else: result = export(args.run,args.output,args.allow_partial)
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (ValueError, KeyError, TypeError, OSError) as e:
        print(f'ERROR: {e}',file=sys.stderr); return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
