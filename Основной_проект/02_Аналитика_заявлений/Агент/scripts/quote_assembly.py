"""Assembly of coherent display quotes from contiguous paragraph blocks.

Does not mutate raw model responses and never merges across pages, tables,
headings, missing intermediate blocks, or spans exceeding max_span.
"""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
import re

BLOCK_ID_RE = re.compile(r'^(.+):p([1-9][0-9]*):b([0-9]+)$')
P_TAG_RE = re.compile(r'</?p(?:\s[^>]*)?>', re.IGNORECASE)
P_BLOCK_RE = re.compile(r'^<p(?:\s[^>]*)?>.*</p>$', re.IGNORECASE | re.DOTALL)
FORBIDDEN_HTML_RE = re.compile(
    r'<\s*/?\s*(?:table|tr|td|th|h[1-6]|ul|ol|li|details|summary|a|blockquote|pre|code|div)\b',
    re.IGNORECASE,
)
MD_HEADING_RE = re.compile(r'^#{1,6}(?:\s|$)')


def parse_block_id(block_id: str) -> tuple[str, int, int] | None:
    """Parse '<report_id>:p<page>:b<block>' into (report_id, page, block_num)."""
    if not isinstance(block_id, str):
        return None
    match = BLOCK_ID_RE.match(block_id)
    if not match:
        return None
    return match.group(1), int(match.group(2)), int(match.group(3))


def is_simple_paragraph(raw_text: str) -> bool:
    """Return True if raw_text is a simple paragraph (not a table, heading, list, or service block)."""
    if not isinstance(raw_text, str):
        return False
    text = raw_text.strip()
    if not text or FORBIDDEN_HTML_RE.search(text):
        return False
    if text.startswith('<'):
        return bool(P_BLOCK_RE.match(text))
    if MD_HEADING_RE.match(text) or text.startswith('>') or text.startswith('|'):
        return False
    return True


def clean_paragraph_text(raw_text: str) -> str:
    """Strip <p>/<p ...>/</p> tags, unescape HTML entities, and normalize whitespace."""
    without_p = P_TAG_RE.sub('', raw_text)
    unescaped = html.unescape(without_p).replace('\u00a0', ' ')
    return re.sub(r'\s+', ' ', unescaped).strip()


def _collect_block_ids(claim: dict) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for item in claim.get('evidence') or []:
        if isinstance(item, dict):
            bid = item.get('block_id')
            if isinstance(bid, str) and bid and bid not in seen:
                seen.add(bid)
                ordered.append(bid)
    pres_id = claim.get('presentation_block_id')
    if isinstance(pres_id, str) and pres_id and pres_id not in seen:
        seen.add(pres_id)
        ordered.append(pres_id)
    return ordered


def _primary_page(claim: dict, parsed: dict[str, tuple[str, int, int]]) -> tuple[str, int] | None:
    pres_id = claim.get('presentation_block_id')
    if isinstance(pres_id, str) and pres_id in parsed:
        rid, page, _ = parsed[pres_id]
        return rid, page
    for item in claim.get('evidence') or []:
        if isinstance(item, dict) and item.get('role') == 'statement':
            bid = item.get('block_id')
            if isinstance(bid, str) and bid in parsed:
                rid, page, _ = parsed[bid]
                return rid, page
    pages = {(rid, page) for rid, page, _ in parsed.values()}
    if len(pages) == 1:
        return next(iter(pages))
    return None


def _fallback_quote(claim: dict, blocks_by_id: dict[str, str], pres_id: str | None) -> str:
    pres_quote = claim.get('presentation_quote')
    if isinstance(pres_quote, str) and pres_quote.strip():
        return pres_quote.strip()
    if isinstance(pres_id, str) and pres_id in blocks_by_id and is_simple_paragraph(blocks_by_id[pres_id]):
        return clean_paragraph_text(blocks_by_id[pres_id])
    statement = claim.get('statement')
    if isinstance(statement, str) and statement.strip():
        return statement.strip()
    if isinstance(pres_id, str) and pres_id in blocks_by_id:
        return str(blocks_by_id[pres_id]).strip()
    return ''


def assemble_claim_quote(claim: dict, blocks_by_id: dict[str, str], max_span: int = 12) -> dict:
    """Assemble a coherent quote from contiguous simple paragraph blocks on the primary page."""
    claim = claim or {}
    blocks_by_id = blocks_by_id or {}
    unique_ids = _collect_block_ids(claim)
    parsed = {bid: parsed_id for bid in unique_ids if (parsed_id := parse_block_id(bid)) is not None}
    primary = _primary_page(claim, parsed)

    if primary is not None:
        report_id, page = primary
        page_nums = sorted(num for rid, p, num in parsed.values() if rid == report_id and p == page)
        if page_nums:
            min_b, max_b = page_nums[0], page_nums[-1]
            span_ids = [f'{report_id}:p{page}:b{k}' for k in range(min_b, max_b + 1)]
            if len(span_ids) <= max_span and all(
                bid in blocks_by_id and is_simple_paragraph(blocks_by_id[bid]) for bid in span_ids
            ):
                parts = [clean_paragraph_text(blocks_by_id[bid]) for bid in span_ids]
                assembled_quote = re.sub(r'\s+', ' ', ' '.join(p for p in parts if p)).strip()
                origin = 'contiguous_paragraph_blocks' if len(span_ids) > 1 else 'single_block'
                return {
                    'assembled_quote': assembled_quote,
                    'assembled_block_ids': span_ids,
                    'assembled_page': page,
                    'assembled_origin': origin,
                }

    pres_id = claim.get('presentation_block_id')
    if isinstance(pres_id, str) and pres_id.strip():
        pres_id = pres_id.strip()
        fallback_ids = [pres_id]
    elif len(unique_ids) == 1:
        pres_id = unique_ids[0]
        fallback_ids = [pres_id]
    else:
        pres_id = None
        fallback_ids = []

    fallback_page = primary[1] if primary is not None else None
    fallback_origin = 'single_block' if len(unique_ids) == 1 else 'non_contiguous_or_table_kept_single'
    return {
        'assembled_quote': _fallback_quote(claim, blocks_by_id, pres_id),
        'assembled_block_ids': fallback_ids,
        'assembled_page': fallback_page,
        'assembled_origin': fallback_origin,
    }


def blocks_map_from_batch(batch_data: dict) -> dict[str, str]:
    """Build a block_id -> raw_text mapping from a batch dict or mapping."""
    if isinstance(batch_data, dict) and isinstance(batch_data.get('blocks'), list):
        return {b['id']: b['text'] for b in batch_data['blocks'] if isinstance(b, dict) and 'id' in b and 'text' in b}
    if isinstance(batch_data, dict):
        return {k: v for k, v in batch_data.items() if isinstance(k, str) and isinstance(v, str)}
    return {}


def assemble_batch_quotes(batch_data: dict, response_data: dict, max_span: int = 12) -> dict[str, dict]:
    """Assemble quotes for all claims in response_data without mutating input dicts."""
    blocks_by_id = blocks_map_from_batch(batch_data)
    return {
        claim['id']: assemble_claim_quote(claim, blocks_by_id, max_span=max_span)
        for claim in (response_data or {}).get('claims', [])
        if isinstance(claim, dict) and 'id' in claim
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--batch', required=True, help='Path to batch.json')
    parser.add_argument('--response', required=True, help='Path to response.json')
    parser.add_argument('--max-span', type=int, default=12)
    args = parser.parse_args()
    batch_data = json.loads(Path(args.batch).read_text(encoding='utf-8-sig'))
    response_data = json.loads(Path(args.response).read_text(encoding='utf-8-sig'))
    result = assemble_batch_quotes(batch_data, response_data, max_span=args.max_span)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
