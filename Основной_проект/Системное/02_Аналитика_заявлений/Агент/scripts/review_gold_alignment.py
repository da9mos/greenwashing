"""Prepare candidate links between saved ESG extraction and the frozen sentence gold."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from html import unescape
import re
import sys
from pathlib import Path
from unicodedata import normalize as unicode_normalize

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / '02_Аналитика_заявлений/Агент/scripts'))
import esg_agent_v3 as base


PROJECT = base.ROOT.parents[1]
GOLD = PROJECT.parent / 'Старая_версия/03_итерация_3_пайплайн/data/out/gold_extract_text_v4.csv'
REGISTRY = PROJECT / '00_Отчёты/manifest.json'
PUBLISHED = PROJECT / '04_Итоги_проверки'
TAG = re.compile(r'</?[a-zA-Z][^>]*>')
MIN_QUOTE_WORDS = 5


def normalize(text):
    visible = unicode_normalize('NFC', unescape(TAG.sub(' ', text))).replace('\u00ad', '')
    return ' '.join(visible.casefold().split())


def contains(text, phrase):
    return bool(phrase and re.search(r'(?<!\w)' + re.escape(phrase) + r'(?!\w)', text))


def page_index(blocks):
    ranges = []
    offset = 0
    for block_id, text in blocks:
        ranges.append((offset, offset + len(text), block_id))
        offset += len(text) + 1
    return ' '.join(text for _, text in blocks), ranges


def locate_on_page(phrase, index):
    text, ranges = index
    if not phrase:
        return []
    pattern = r'(?<!\w)' + re.escape(phrase) + r'(?!\w)'
    return [[block_id for start, end, block_id in ranges if start < match.end() and end > match.start()]
            for match in re.finditer(pattern, text)]


def indexed_rows(rows, field):
    result = {}
    for row in rows:
        key = row.get(field)
        if not isinstance(key, str) or not key or key in result:
            raise ValueError(f'Отсутствует или повторяется {field}: {key!r}')
        result[key] = row
    return result


def load_gold(path, split):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream, delimiter=';'))
    indexed_rows(rows, 'sentence_id')
    return [row for row in rows if row['split'] == split]


def source_version(results):
    manifest = results.get('manifest', {})
    top = results.get('source_sha256')
    nested = manifest.get('source_sha256')
    report_id = results['report_id']
    if top and nested and top != nested:
        raise ValueError(f'Противоречивые сведения об исходнике: {report_id}')
    if not (top or nested):
        raise ValueError(f'В ответе отсутствует SHA-256 исходника: {report_id}')
    return top or nested


def load_snapshot(path):
    snapshot = base.read(path)
    report_id = snapshot.get('report_id')
    manifest_id = snapshot.get('manifest', {}).get('report_id')
    if report_id and manifest_id and report_id != manifest_id:
        raise ValueError(f'В ответе указаны разные отчёты: {path}')
    return {**snapshot, 'report_id': report_id or manifest_id}


def quote_links(gold_text, claims, matched_blocks):
    links = []
    for claim in claims:
        strongest = None
        for item in claim['evidence']:
            if item['block_id'] not in matched_blocks or item['role'] not in ('statement', 'metric'):
                continue
            quote = normalize(item['quote'])
            if len(quote.split()) < MIN_QUOTE_WORDS or not contains(matched_blocks[item['block_id']], quote):
                continue
            if quote == gold_text:
                strongest = ('same_text', item)
                break
            if strongest is None and (contains(quote, gold_text) or contains(gold_text, quote)):
                strongest = ('source_overlap', item)
        if strongest is not None:
            kind, item = strongest
            links.append({'claim_id': claim['id'], 'link': kind, 'block_id': item['block_id'],
                          'role': item['role'], 'quote': item['quote'],
                          'agent_type': claim['type'], 'agent_esg': claim['block']})
    return links


def compare_report(rows, report, results, project):
    report_id = report['report_id']
    if results['report_id'] != report_id:
        raise ValueError(f'Вход относится к другому отчёту: {report_id}')
    source = project / report['repository_path']
    expected_hash = report['packaged_md_sha256']
    if source_version(results) != expected_hash or base.sha(source) != expected_hash:
        raise ValueError(f'Версии результата, реестра и Markdown не совпадают: {report_id}')
    pages, _ = base.load_pages(source)
    blocks = base.blocks_for(pages, report_id)
    blocks_by_page = defaultdict(list)
    source_text = {block['id']: normalize(block['text']) for block in blocks}
    for block in blocks:
        if source_text[block['id']]:
            blocks_by_page[block['page']].append((block['id'], source_text[block['id']]))
    page_indexes = {page: page_index(items) for page, items in blocks_by_page.items()}
    coverage = indexed_rows(results['coverage'], 'block_id')
    if coverage.keys() - source_text.keys() or any(row['status'] not in ('pending', 'extracted', 'excluded') for row in coverage.values()):
        raise ValueError(f'Неизвестный блок или статус покрытия: {report_id}')
    claims = indexed_rows(results['claims'], 'id')
    claims_by_block = defaultdict(list)
    for claim in claims.values():
        ids = {e['block_id'] for e in claim['evidence']}
        if ids - source_text.keys():
            raise ValueError(f'В ответе есть опора вне Markdown: {claim["id"]}')
        for bid in ids:
            if bid in coverage:
                claims_by_block[bid].append(claim)
    for row in rows:
        page = int(row['page'])
        gold_text = normalize(row['sentence'])
        matching = locate_on_page(gold_text, page_indexes.get(page, ('', [])))
        block_ids = matching[0] if len(matching) == 1 else []
        statuses = {bid: coverage[bid]['status'] if bid in coverage else 'not_processed' for bid in block_ids}
        if len(matching) != 1:
            state = 'source_ambiguous' if matching else 'source_unmatched'
        else:
            distinct_states = set(statuses.values())
            state = distinct_states.pop() if len(distinct_states) == 1 else 'mixed_coverage'
        linked_claims = {claim['id']: claim for bid in block_ids for claim in claims_by_block[bid]}
        links = quote_links(gold_text, linked_claims.values(), {bid: source_text[bid] for bid in block_ids})
        yield {
            'sentence_id': row['sentence_id'], 'report_id': report_id, 'page': page, 'gold_text': row['sentence'],
            'gold_is_claim': row['final_is_claim'], 'gold_type': row['final_type'],
            'gold_esg': row['final_esg_block'], 'coverage': state,
            'source_blocks': statuses, 'candidate_links': links,
        }


def make_review(gold_rows, registry, snapshots, project):
    reports = indexed_rows(registry, 'report_id')
    snapshot_by_id = indexed_rows(snapshots, 'report_id')
    selected = defaultdict(list)
    for row in gold_rows:
        if row['report_id'] in snapshot_by_id:
            selected[row['report_id']].append(row)
    unknown = snapshot_by_id.keys() - reports.keys()
    if unknown:
        raise ValueError(f'Неизвестные отчёты: {", ".join(sorted(unknown))}')
    comparisons = [row for report_id, rows in selected.items()
                   for row in compare_report(rows, reports[report_id], snapshot_by_id[report_id], project)]
    return {'gold_rows_in_split': len(gold_rows), 'rows_in_supplied_reports': len(comparisons),
            'coverage': dict(sorted(Counter(row['coverage'] for row in comparisons).items())),
            'rows_with_candidate_links': sum(bool(row['candidate_links']) for row in comparisons),
            'candidate_links_require_adjudication': True, 'rows': comparisons}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument('--published', action='store_true', help='Use snapshots from the published company folders')
    sources.add_argument('--claims', type=Path, action='append', help='Report claim export; repeat for each report')
    parser.add_argument('--gold', type=Path, default=GOLD)
    parser.add_argument('--split', choices=('рабочий', 'отложенный'), default='отложенный')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    try:
        registry = base.read(REGISTRY)
        files = args.claims
        if args.published:
            files = [PUBLISHED / r['company'] / 'Текущий_прогон' / f'{r["report_id"]}.json' for r in registry]
        gold = load_gold(args.gold, args.split)
        snapshots = [load_snapshot(path) for path in files]
        result = make_review(gold, registry, snapshots, PROJECT)
        compared_reports = {row['report_id'] for row in result['rows']}
        result.update(gold_sha256=base.sha(args.gold), split=args.split,
                      input_kind='published' if args.published else 'claims',
                      source_versions={r['report_id']: {
                          'source_sha256': source_version(r), 'result_sha256': base.sha(path),
                          'selection_profile': r.get('manifest', {}).get('selection_profile'),
                          'prompt_sha256': r.get('manifest', {}).get('prompt_sha256'),
                      } for path, r in zip(files, snapshots) if r['report_id'] in compared_reports})
        args.out.mkdir(parents=True, exist_ok=False)
        base.write(args.out / 'review.json', result)
        fields = ['sentence_id', 'report_id', 'page', 'gold_text', 'gold_is_claim', 'gold_type', 'gold_esg',
                  'coverage', 'source_blocks', 'candidate_links', 'reviewed_claim_id', 'review_note']
        rows = [{**row, 'source_blocks': base.json.dumps(row['source_blocks'], ensure_ascii=False),
                 'candidate_links': base.json.dumps(row['candidate_links'], ensure_ascii=False),
                 'reviewed_claim_id': '', 'review_note': ''} for row in result['rows']]
        base.csv_write(args.out / 'review.csv', rows, fields)
    except (OSError, KeyError, ValueError) as error:
        parser.exit(2, f'{error}\n')
    print(base.json.dumps({key: result[key] for key in ('gold_rows_in_split', 'rows_in_supplied_reports',
                                                       'coverage', 'rows_with_candidate_links')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
