"""Decision-trace profile 3.1 over the unchanged v3 extraction contract.

Rule citations document a model's declared decision; they do not prove semantic correctness.
"""
from __future__ import annotations
import argparse
import csv
import re
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
import esg_agent_v3 as base
import iteration3
from annual_table import annual_tables, check_annual_cells
from quote_assembly import assemble_claim_quote

ROOT = base.ROOT
PROFILE = '3.1'
TRACE_FIELDS = ['inclusion_rule', 'classification_rule', 'subject', 'proposition',
                'esg_object', 'classification_status', 'source_refs', 'secondary_blocks', 'ambiguity_note']


def load_policy(path):
    policy = base.read(path)
    base.require(isinstance(policy, dict) and policy.get('version') == PROFILE, 'Неверная версия decision policy')
    for key in ('sources', 'inclusion_rules', 'classification_rules', 'exclusion_rules'):
        base.require(isinstance(policy.get(key), dict) and policy[key], f'Нет {key} в policy')
        base.require(all(base.text(k) and isinstance(v, dict) for k, v in policy[key].items()), f'Неверный справочник {key}')
    for key, rule in policy['classification_rules'].items():
        refs = rule.get('source_refs')
        base.require(rule.get('block') in base.TOPICS, f'{key}: неверный block')
        base.require(isinstance(refs, list) and refs and all(isinstance(r, str) and r in policy['sources'] for r in refs), f'{key}: неверные ссылки policy')
    return policy


def prepare(source, output, report_id, prompt=ROOT/'agent/esg_agent_v3_1.md',
            taxonomy=ROOT/'agent/taxonomy_v3_1.csv',
            decision_rules=ROOT/'agent/decision_rules_v3_1.json', pages_per_batch=4,
            for_iteration3=False):
    path = Path(decision_rules).resolve()
    load_policy(path)  # Fail before creating the workspace if policy is absent/malformed.
    digest = base.sha(path)
    if for_iteration3:
        with TemporaryDirectory() as temp:
            combined = Path(temp)/'esg_agent_iteration3.md'
            rules = ROOT/'agent/iteration3.md'
            combined.write_text(Path(prompt).read_text(encoding='utf-8') + '\n\n' + rules.read_text(encoding='utf-8'), encoding='utf-8')
            manifest = base.prepare(source, output, report_id, combined, taxonomy, pages_per_batch)
            saved = Path(output).resolve()/combined.name
            copyfile(combined, saved)
            manifest.update(prompt_path=str(saved), selection_profile=iteration3.PROFILE)
    else:
        manifest = base.prepare(source, output, report_id, prompt, taxonomy, pages_per_batch)
    manifest.update(decision_profile_version=PROFILE, decision_rules_path=str(path), decision_rules_sha256=digest)
    base.write(Path(output)/'manifest.json', manifest)
    (Path(output)/'manifest.sha256').write_text(base.sha(Path(output)/'manifest.json'), encoding='ascii')
    return manifest


def policy_for(work):
    manifest, _ = base.workspace(work)
    return load_workspace_policy(manifest)


def load_workspace_policy(manifest):
    base.require(manifest.get('decision_profile_version') == PROFILE, 'Workspace не подготовлен профилем 3.1')
    path = manifest.get('decision_rules_path')
    base.require(isinstance(path, str) and base.sha(path) == manifest.get('decision_rules_sha256'), 'Decision policy изменена')
    policy = load_policy(path)
    selection_profile = manifest.get('selection_profile')
    base.require(selection_profile in (None, *iteration3.SUPPORTED_PROFILES),
                 'Недействующий профиль отбора. Подготовьте новый рабочий каталог.')
    if selection_profile in iteration3.SUPPORTED_PROFILES:
        policy['exclusion_rules'].update(iteration3.EXCLUSIONS)
    return policy


def write_model_inputs(output, manifest, policy):
    """Publish only the prompt, operational rules and topics for the model."""
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    paths = {
        'prompt': output / 'esg_agent_v3_1.md',
        'decision_rules': output / 'decision_rules_v3_1.json',
        'taxonomy': output / 'taxonomy_v3_1.csv',
    }
    copyfile(manifest['prompt_path'], paths['prompt'])
    model_rules = {'version': policy['version']}
    if 'selection_profile' in manifest:
        model_rules['selection_profile'] = manifest['selection_profile']
    for section in ('inclusion_rules', 'classification_rules', 'exclusion_rules'):
        model_rules[section] = {
            key: {field: rule[field] for field in ('description', 'block') if field in rule}
            for key, rule in policy[section].items()
        }
    base.write(paths['decision_rules'], model_rules)
    with Path(manifest['taxonomy_path']).open(encoding='utf-8-sig', newline='') as source:
        reader = base.taxonomy_reader(source)
        fields = [key for key in ('block', 'topic', 'что входит', 'слова-признаки (начала слов)')
                  if key in reader.fieldnames]
        rows = [{key: row[key] for key in fields} for row in reader]
    base.csv_write(paths['taxonomy'], rows, fields)
    return {key: str(path) for key, path in paths.items()}


def check(work, response):
    manifest, taxonomy = base.workspace(work)
    policy = load_workspace_policy(manifest)
    return check_batch(work, response, manifest, taxonomy, policy)


def claim_identity(claim):
    decision = claim['decision']
    selection = decision['iteration3']
    fields = ('statement', 'metric', 'value', 'unit', 'period', 'entity_scope')
    identity = tuple(' '.join(str(claim.get(field, '')).casefold().split()) for field in fields)
    meaning = tuple(' '.join(decision[field].casefold().split()) for field in ('subject', 'proposition', 'esg_object'))
    target = selection.get('target', {})
    assurance = selection.get('assurance', {})
    return (identity, meaning, claim['type'], claim['block'],
            *(target.get(key) for key in ('operator', 'deadline', 'baseline_year', 'reference')),
            *(assurance.get(key) for key in ('kind', 'status', 'period')))


def check_batch(work, response, manifest, taxonomy, policy):
    data, stats = base.check_batch(work, response, manifest, taxonomy)
    selection_profile = manifest.get('selection_profile')
    # Older broad responses do not carry these fields. A supplied identity must match.
    for key in ('prompt_sha256', 'selection_profile', 'taxonomy_sha256', 'decision_rules_sha256'):
        if key in data:
            base.require(data[key] == manifest.get(key),
                         f'Профиль отбора или SHA промпта/правил в ответе не совпадает с партией ({key})')
    if selection_profile == iteration3.PROFILE:
        base.require(data.get('selection_profile') == selection_profile
                     and data.get('prompt_sha256') == manifest['prompt_sha256'],
                     'Профиль отбора или SHA промпта в ответе не совпадает с партией')
        entry = next(b for b in manifest['batches'] if b['id'] == data['batch_id'])
        batch = base.read(Path(work) / entry['file'])
        blocks = {b['id']: b['text'] for b in batch['blocks']}
        tables = {bid: list(annual_tables(source)) for bid, source in blocks.items() if '<table' in source.lower()}
    pending = 0
    seen_claims = {}
    for claim in data['claims']:
        cid = claim['id']
        if claim['quantitative'] and claim['value']:
            # A true evidence span is insufficient if the model changed the number in prose.
            value = ' '.join(claim['value'].split())
            statement = ' '.join(claim['statement'].split())
            if re.search(r'\d', value):
                # Treat a punctuation dash preceding a number separately from a minus sign.
                supported = base.evidence_supports('value', value, statement.replace(' — ', ' : '))
            else:
                supported = re.search(r'(?<!\w)' + re.escape(value) + r'(?!\w)', statement, re.I)
            base.require(supported, f'{cid}: значение {value} отсутствует в тексте заявления')
        decision = claim.get('decision')
        base.require(isinstance(decision, dict), f'{cid}: нет decision')
        inclusion = decision.get('inclusion_rule')
        classification = decision.get('classification_rule')
        base.require(isinstance(inclusion, str) and inclusion in policy['inclusion_rules'], f'{cid}: неизвестное inclusion_rule')
        base.require(isinstance(classification, str) and classification in policy['classification_rules'], f'{cid}: неизвестное classification_rule')
        rule = policy['classification_rules'][classification]
        base.require(rule['block'] == claim['block'], f'{cid}: правило относится к другому ESG-блоку')
        for field in ('subject', 'proposition', 'esg_object'):
            base.require(base.text(decision.get(field)), f'{cid}: пустое {field}')
        if 'source_refs' in decision:
            refs = decision['source_refs']
            base.require(isinstance(refs, list) and all(isinstance(r, str) and r in policy['sources'] for r in refs), f'{cid}: неизвестный source_ref')
            base.require(len(refs) == len(set(refs)) and set(rule['source_refs']) <= set(refs), f'{cid}: отсутствуют ссылки правила или есть повторы')
        secondary = decision.get('secondary_blocks')
        base.require(isinstance(secondary, list) and all(isinstance(b, str) and b in base.TOPICS for b in secondary), f'{cid}: неверные secondary_blocks')
        base.require(len(secondary) == len(set(secondary)) and claim['block'] not in secondary, f'{cid}: повтор основной/дополнительной темы')
        base.require(claim['block2'] == (secondary[0] if secondary else ''), f'{cid}: block2 не соответствует secondary_blocks')
        status = decision.get('classification_status')
        base.require(status in ('resolved', 'pending'), f'{cid}: неверный classification_status')
        base.require(isinstance(decision.get('ambiguity_note'), str), f'{cid}: ambiguity_note должен быть строкой')
        if status == 'pending':
            base.require(base.text(decision['ambiguity_note']), f'{cid}: у pending нет объяснения')
            pending += 1
        if selection_profile in iteration3.SUPPORTED_PROFILES:
            iteration3.check_claim(claim, base.require)
            if selection_profile == iteration3.PROFILE:
                check_annual_cells(claim, blocks, tables, base.require)
            identity = claim_identity(claim)
            base.require(identity not in seen_claims,
                         f'{cid}: повтор заявления {seen_claims.get(identity)} с тем же предметом и условиями')
            seen_claims[identity] = cid
    for entry in data['coverage']:
        if entry['status'] == 'excluded':
            rule = entry.get('exclusion_rule')
            base.require(isinstance(rule, str) and rule in policy['exclusion_rules'], f"{entry['block_id']}: нет допустимого exclusion_rule")
    stats.update(pending_classifications=pending, decision_profile_version=PROFILE,
                 decision_trace='Declared model reasoning and rule references; not independently verified semantic correctness.')
    return data, stats


def export(work, responses, output, allow_partial=False):
    manifest, taxonomy = base.workspace(work)
    policy = load_workspace_policy(manifest)
    checked = [check_batch(work, response, manifest, taxonomy, policy) for response in responses]
    pending = sum(stats['pending_classifications'] for _, stats in checked)
    base.require(not pending or allow_partial, 'Есть pending classification; нужен --allow-partial')
    checked = [({**data, 'claims': [
        {**claim, 'decision': {
            'source_refs': policy['classification_rules'][claim['decision']['classification_rule']]['source_refs'],
            **claim['decision'],
        }} for claim in data['claims']
    ]}, stats) for data, stats in checked]
    out, summary = base.export_checked(work, checked, output, manifest, allow_partial)
    data = base.read(out/'claims.json')
    decisions = {claim['id']: claim['decision'] for claim in data['claims']}
    machine_fields = ['report_id', 'source_sha256', 'source_kind', 'quantitative',
                      'metric', 'value', 'unit', 'period', 'entity_scope', 'evidence_json']
    machine_rows = {}
    for claim in data['claims']:
        fields = {key: claim.get(key, '') for key in machine_fields}
        fields.update(report_id=manifest['report_id'], source_sha256=manifest['source_sha256'],
                      quantitative='true' if claim['quantitative'] else 'false',
                      evidence_json=base.json.dumps(claim['evidence'], ensure_ascii=False))
        machine_rows[claim['id']] = fields
    work_path = Path(work)
    blocks_by_id = {}
    for entry in manifest['batches']:
        batch_data = base.read(work_path / entry['file'])
        for block in batch_data.get('blocks', []):
            blocks_by_id.setdefault(block['id'], block['text'])
    assembled_fields = ['assembled_quote', 'assembled_block_ids', 'assembled_page', 'assembled_origin']
    assembled_rows = {}
    for claim in data['claims']:
        assembled = assemble_claim_quote(claim, blocks_by_id)
        assembled_rows[claim['id']] = {
            'assembled_quote': assembled['assembled_quote'],
            'assembled_block_ids': ','.join(assembled['assembled_block_ids']),
            'assembled_page': '' if assembled['assembled_page'] is None else str(assembled['assembled_page']),
            'assembled_origin': assembled['assembled_origin'],
        }
    # Expand only this newly-created export, preserving all original columns and evidence JSON.
    for name in ('claims.csv', 'E.csv', 'S.csv', 'G.csv'):
        with (out/name).open(encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f, delimiter=';')
            fields = list(reader.fieldnames)
            rows = list(reader)
        for row in rows:
            decision = decisions[row['id']]
            row.update({field: ','.join(decision[field]) if field in ('source_refs', 'secondary_blocks') else decision[field] for field in TRACE_FIELDS})
            row.update(machine_rows[row['id']])
            row.update(assembled_rows[row['id']])
        selection_fields = []
        if manifest.get('selection_profile') in iteration3.SUPPORTED_PROFILES:
            selection_fields = ['iteration3_basis', 'iteration3_reason', 'iteration3_target_json',
                                'iteration3_assurance_json']
            for row in rows:
                selection = decisions[row['id']]['iteration3']
                row.update(iteration3_basis=selection['basis'], iteration3_reason=selection['reason'])
                for detail in ('target', 'assurance'):
                    row[f'iteration3_{detail}_json'] = (
                        base.json.dumps(selection[detail], ensure_ascii=False) if detail in selection else ''
                    )
        base.csv_write(out/name, rows, fields + TRACE_FIELDS + machine_fields + assembled_fields + selection_fields)
    # Keep exclusion provenance readable without requiring JSON inspection.
    with (out/'coverage.csv').open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f, delimiter=';'); fields = list(reader.fieldnames); rows = list(reader)
    exclusions = {entry['block_id']: entry.get('exclusion_rule', '') for entry in data['coverage']}
    for row in rows:
        row['exclusion_rule'] = exclusions[row['block_id']]
    base.csv_write(out/'coverage.csv', rows, fields + ['exclusion_rule'])
    summary['legacy_block2_counts'] = summary['secondary_counts']
    summary['secondary_counts'] = {topic: sum(topic in claim['decision']['secondary_blocks'] for claim in data['claims']) for topic in base.TOPICS}
    summary.update(decision_profile_version=PROFILE, pending_classifications=pending,
                   decision_trace='Declared model reasoning and rule references; not independently verified semantic correctness.')
    if 'selection_profile' in manifest:
        summary['selection_profile'] = manifest['selection_profile']
    base.write(out/'summary.json', summary)
    return out, summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    a = sub.add_parser('prepare'); a.add_argument('source'); a.add_argument('--out', required=True); a.add_argument('--report-id', required=True)
    a.add_argument('--prompt', default=ROOT/'agent/esg_agent_v3_1.md'); a.add_argument('--taxonomy', default=ROOT/'agent/taxonomy_v3_1.csv')
    a.add_argument('--decision-rules', default=ROOT/'agent/decision_rules_v3_1.json'); a.add_argument('--pages-per-batch', type=int, default=4)
    a.add_argument('--iteration-3', action='store_true', help='Отбор существенных проверяемых заявлений для итерации 3')
    a = sub.add_parser('check'); a.add_argument('--work', required=True); a.add_argument('response')
    a = sub.add_parser('model-files'); a.add_argument('--work', required=True); a.add_argument('--out', required=True)
    a = sub.add_parser('export'); a.add_argument('--work', required=True); a.add_argument('--responses', nargs='+', required=True); a.add_argument('--out', required=True); a.add_argument('--allow-partial', action='store_true')
    args = p.parse_args()
    try:
        if args.command == 'prepare':
            result = prepare(args.source, args.out, args.report_id, args.prompt, args.taxonomy, args.decision_rules,
                             args.pages_per_batch, args.iteration_3)
        elif args.command == 'check':
            _, result = check(args.work, args.response)
        elif args.command == 'model-files':
            manifest, _ = base.workspace(args.work)
            result = write_model_inputs(args.out, manifest, load_workspace_policy(manifest))
        else:
            out, result = export(args.work, args.responses, args.out, args.allow_partial); result['output'] = str(out)
        print(base.json.dumps(result, ensure_ascii=False)); return 0
    except (ValueError, TypeError, KeyError, OSError) as exc:
        print(f'ОШИБКА: {exc}'); return 2


if __name__ == '__main__':
    raise SystemExit(main())
