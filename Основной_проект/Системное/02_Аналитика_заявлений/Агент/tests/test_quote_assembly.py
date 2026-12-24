import copy
import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS = (Path(__file__).resolve().parents[4] / '02_Аналитика_заявлений/Агент/scripts')
sys.path.insert(0, str(SCRIPTS))

import esg_agent_v3_1 as agent
from quote_assembly import assemble_batch_quotes, assemble_claim_quote


def _workspace_root() -> Path | None:
    resolved = Path(__file__).resolve()
    if len(resolved.parents) <= 5:
        return None
    return resolved.parents[6]


class QuoteAssemblyUnitTests(unittest.TestCase):
    def test_assembles_contiguous_paragraph_blocks_and_fills_middle_block(self):
        blocks = {
            'R:p5:b1': '<p>В 2023 году &laquo;Компания&raquo; провела</p>',
            'R:p5:b2': '<p>ежегодное&nbsp;обучение и оценку</p>',
            'R:p5:b3': '<p>более 220\u00a0сотрудников  по всей стране.</p>',
        }
        claim = {
            'id': 'c1',
            'presentation_block_id': 'R:p5:b3',
            'presentation_quote': 'более 220\u00a0сотрудников',
            'evidence': [
                {'block_id': 'R:p5:b1', 'role': 'period', 'quote': 'В 2023 году'},
                {'block_id': 'R:p5:b3', 'role': 'statement', 'quote': 'более 220\u00a0сотрудников'},
            ],
        }
        before = copy.deepcopy(claim)
        result = assemble_claim_quote(claim, blocks)
        self.assertEqual(claim, before)
        self.assertEqual(result['assembled_page'], 5)
        self.assertEqual(result['assembled_origin'], 'contiguous_paragraph_blocks')
        self.assertEqual(result['assembled_block_ids'], ['R:p5:b1', 'R:p5:b2', 'R:p5:b3'])
        self.assertEqual(
            result['assembled_quote'],
            'В 2023 году «Компания» провела ежегодное обучение и оценку более 220 сотрудников по всей стране.',
        )

    def test_does_not_merge_across_table_or_heading(self):
        blocks = {
            'R:p2:b1': '<p>Начало абзаца</p>',
            'R:p2:b2': '<table><tr><td>Показатель</td><td>10</td></tr></table>',
            'R:p2:b3': '<p>Окончание абзаца</p>',
            'R:p2:b4': '<h2>Раздел 2</h2>',
            'R:p2:b5': '<p>Следующий раздел</p>',
        }
        table_between = {
            'presentation_block_id': 'R:p2:b1',
            'presentation_quote': 'Начало абзаца',
            'evidence': [
                {'block_id': 'R:p2:b1', 'role': 'statement', 'quote': 'Начало абзаца'},
                {'block_id': 'R:p2:b3', 'role': 'context', 'quote': 'Окончание абзаца'},
            ],
        }
        res_table = assemble_claim_quote(table_between, blocks)
        self.assertEqual(res_table['assembled_origin'], 'non_contiguous_or_table_kept_single')
        self.assertEqual(res_table['assembled_block_ids'], ['R:p2:b1'])
        self.assertEqual(res_table['assembled_page'], 2)
        self.assertEqual(res_table['assembled_quote'], 'Начало абзаца')

        heading_between = {
            'presentation_block_id': 'R:p2:b5',
            'presentation_quote': 'Следующий раздел',
            'evidence': [
                {'block_id': 'R:p2:b3', 'role': 'context', 'quote': 'Окончание абзаца'},
                {'block_id': 'R:p2:b5', 'role': 'statement', 'quote': 'Следующий раздел'},
            ],
        }
        res_heading = assemble_claim_quote(heading_between, blocks)
        self.assertEqual(res_heading['assembled_origin'], 'non_contiguous_or_table_kept_single')
        self.assertEqual(res_heading['assembled_block_ids'], ['R:p2:b5'])
        self.assertEqual(res_heading['assembled_quote'], 'Следующий раздел')

        single_table = {
            'presentation_block_id': 'R:p2:b2',
            'presentation_quote': '10',
            'evidence': [{'block_id': 'R:p2:b2', 'role': 'value', 'quote': '10'}],
        }
        res_single_table = assemble_claim_quote(single_table, blocks)
        self.assertEqual(res_single_table['assembled_origin'], 'single_block')
        self.assertEqual(res_single_table['assembled_block_ids'], ['R:p2:b2'])
        self.assertEqual(res_single_table['assembled_quote'], '10')

    def test_does_not_merge_different_pages(self):
        blocks = {
            'R:p1:b5': '<p>Текст на первой странице.</p>',
            'R:p2:b1': '<p>Текст на второй странице.</p>',
        }
        with_pres = {
            'presentation_block_id': 'R:p1:b5',
            'presentation_quote': 'Текст на первой странице.',
            'evidence': [
                {'block_id': 'R:p1:b5', 'role': 'statement', 'quote': 'Текст на первой странице.'},
                {'block_id': 'R:p2:b1', 'role': 'context', 'quote': 'Текст на второй странице.'},
            ],
        }
        res = assemble_claim_quote(with_pres, blocks)
        self.assertEqual(res['assembled_page'], 1)
        self.assertEqual(res['assembled_block_ids'], ['R:p1:b5'])
        self.assertEqual(res['assembled_quote'], 'Текст на первой странице.')
        self.assertEqual(res['assembled_origin'], 'single_block')

        without_pres = {
            'statement': 'Сводное утверждение',
            'evidence': [
                {'block_id': 'R:p1:b5', 'role': 'context', 'quote': 'Текст на первой странице.'},
                {'block_id': 'R:p2:b1', 'role': 'metric', 'quote': 'Текст на второй странице.'},
            ],
        }
        res_no_pres = assemble_claim_quote(without_pres, blocks)
        self.assertIsNone(res_no_pres['assembled_page'])
        self.assertEqual(res_no_pres['assembled_block_ids'], [])
        self.assertEqual(res_no_pres['assembled_quote'], 'Сводное утверждение')
        self.assertEqual(res_no_pres['assembled_origin'], 'non_contiguous_or_table_kept_single')

    def test_does_not_merge_when_span_exceeds_max_span(self):
        blocks = {f'R:p3:b{k}': f'<p>Блок {k}</p>' for k in range(1, 16)}
        claim = {
            'presentation_block_id': 'R:p3:b1',
            'presentation_quote': 'Блок 1',
            'evidence': [
                {'block_id': 'R:p3:b1', 'role': 'statement', 'quote': 'Блок 1'},
                {'block_id': 'R:p3:b15', 'role': 'context', 'quote': 'Блок 15'},
            ],
        }
        res = assemble_claim_quote(claim, blocks, max_span=12)
        self.assertEqual(res['assembled_origin'], 'non_contiguous_or_table_kept_single')
        self.assertEqual(res['assembled_block_ids'], ['R:p3:b1'])
        self.assertEqual(res['assembled_page'], 3)
        self.assertEqual(res['assembled_quote'], 'Блок 1')

    def test_does_not_merge_when_intermediate_block_is_missing(self):
        blocks = {
            'R:p3:b1': '<p>Первый блок</p>',
            'R:p3:b3': '<p>Третий блок</p>',
        }
        claim = {
            'presentation_block_id': 'R:p3:b1',
            'presentation_quote': 'Первый блок',
            'evidence': [
                {'block_id': 'R:p3:b1', 'role': 'statement', 'quote': 'Первый блок'},
                {'block_id': 'R:p3:b3', 'role': 'context', 'quote': 'Третий блок'},
            ],
        }
        res = assemble_claim_quote(claim, blocks)
        self.assertEqual(res['assembled_origin'], 'non_contiguous_or_table_kept_single')
        self.assertEqual(res['assembled_block_ids'], ['R:p3:b1'])
        self.assertEqual(res['assembled_quote'], 'Первый блок')

    def test_single_paragraph_block_returns_single_block_origin(self):
        blocks = {'R:p4:b7': '<p>Полный одиночный абзац с показателем 42.</p>'}
        claim = {
            'presentation_block_id': 'R:p4:b7',
            'presentation_quote': 'показателем 42.',
            'evidence': [{'block_id': 'R:p4:b7', 'role': 'statement', 'quote': 'показателем 42.'}],
        }
        res = assemble_claim_quote(claim, blocks)
        self.assertEqual(res['assembled_origin'], 'single_block')
        self.assertEqual(res['assembled_block_ids'], ['R:p4:b7'])
        self.assertEqual(res['assembled_page'], 4)
        self.assertEqual(res['assembled_quote'], 'Полный одиночный абзац с показателем 42.')


class QuoteAssemblyExportIntegrationTests(unittest.TestCase):
    def test_export_writes_assembled_columns_without_mutating_claims_json_or_response(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'source.md'
            src.write_text(
                '<!-- pdf_page: 1 --><p>В 2023 году компания обучила</p>\n\n'
                '<p>более 220 сотрудников</p>\n\n'
                '<p>в рамках программы развития.</p>\n\n'
                'Оглавление',
                encoding='utf-8',
            )
            prompt = root / 'prompt.md'
            prompt.write_text('Read all', encoding='utf-8')
            taxonomy = root / 'taxonomy.csv'
            taxonomy.write_text('block;topic\nS;обучение\n', encoding='utf-8')
            rules = root / 'rules.json'
            agent.base.write(
                rules,
                {
                    'version': '3.1',
                    'sources': {'GRI': {'url': 'https://example.test/gri'}},
                    'inclusion_rules': {'I1': {'description': 'Assertion'}},
                    'classification_rules': {'S1': {'block': 'S', 'description': 'People', 'source_refs': ['GRI']}},
                    'exclusion_rules': {'X1': {'description': 'Navigation'}},
                },
            )
            work = root / 'work'
            manifest = agent.prepare(src, work, 'SIBR-TEST', prompt, taxonomy, rules)
            batch = agent.base.read(work / manifest['batches'][0]['file'])
            b1, b2, b3, b4 = batch['target_block_ids']
            response_data = {
                'schema_version': agent.base.VERSION,
                'source_sha256': manifest['source_sha256'],
                'batch_id': batch['batch_id'],
                'reviewer': 'Test model',
                'claims': [
                    {
                        'id': 'c1',
                        'type': 'результат',
                        'block': 'S',
                        'topic': 'обучение',
                        'block2': '',
                        'statement': 'В 2023 году обучено более 220 сотрудников.',
                        'source_kind': 'text',
                        'source_status': 'md_only',
                        'reason': 'Обучение сотрудников',
                        'quantitative': True,
                        'metric': 'обучила',
                        'value': 'более 220',
                        'unit': 'сотрудников',
                        'period': 'В 2023 году',
                        'entity_scope': 'компания',
                        'presentation_quote': 'более 220 сотрудников',
                        'presentation_block_id': b2,
                        'evidence': [
                            {'block_id': b1, 'quote': 'В 2023 году', 'role': 'period'},
                            {'block_id': b1, 'quote': 'компания', 'role': 'subject'},
                            {'block_id': b1, 'quote': 'обучила', 'role': 'metric'},
                            {'block_id': b2, 'quote': 'более 220', 'role': 'value'},
                            {'block_id': b2, 'quote': 'сотрудников', 'role': 'unit'},
                            {'block_id': b2, 'quote': 'более 220 сотрудников', 'role': 'statement'},
                            {'block_id': b3, 'quote': 'в рамках программы развития.', 'role': 'context'},
                        ],
                        'decision': {
                            'inclusion_rule': 'I1',
                            'classification_rule': 'S1',
                            'subject': 'компания',
                            'proposition': 'обучила более 220 сотрудников',
                            'esg_object': 'Обучение персонала',
                            'source_refs': ['GRI'],
                            'secondary_blocks': [],
                            'classification_status': 'resolved',
                            'ambiguity_note': '',
                        },
                    }
                ],
                'coverage': [
                    {'block_id': bid, 'status': 'extracted', 'reason': 'Claim', 'claim_ids': ['c1']}
                    for bid in (b1, b2, b3)
                ] + [{'block_id': b4, 'status': 'excluded', 'reason': 'Navigation', 'claim_ids': [], 'exclusion_rule': 'X1'}],
            }
            resp_path = root / 'response.json'
            agent.base.write(resp_path, response_data)
            before_bytes = resp_path.read_bytes()

            out, _ = agent.export(work, [resp_path], root / 'out')
            self.assertEqual(resp_path.read_bytes(), before_bytes)

            exported_json = agent.base.read(out / 'claims.json')
            self.assertNotIn('assembled_quote', exported_json['claims'][0])

            for csv_name in ('claims.csv', 'S.csv'):
                with (out / csv_name).open(encoding='utf-8-sig', newline='') as f:
                    rows = list(csv.DictReader(f, delimiter=';'))
                self.assertEqual(len(rows), 1)
                row = rows[0]
                self.assertEqual(
                    row['assembled_quote'],
                    'В 2023 году компания обучила более 220 сотрудников в рамках программы развития.',
                )
                self.assertEqual(row['assembled_block_ids'], f'{b1},{b2},{b3}')
                self.assertEqual(row['assembled_page'], '1')
                self.assertEqual(row['assembled_origin'], 'contiguous_paragraph_blocks')


class RealSiburQuoteAssemblyTests(unittest.TestCase):
    def test_sibur_p94_c034_assembles_coherent_paragraph(self):
        root = _workspace_root()
        if root is None:
            self.skipTest('Workspace root with outputs/ is unavailable')
        resp_path = root / 'outputs/iteration3-delivery/precision-ab-20261214/run/sibr-a/response.json'
        batch_path = root / 'outputs/iteration3-delivery/precision-ab-20261214/packets/SIBR-2023-ИО/candidate/batch.json'
        if not (resp_path.exists() and batch_path.exists()):
            self.skipTest('Real SIBUR response/batch artifacts not found')

        response_data = json.loads(resp_path.read_text(encoding='utf-8-sig'))
        batch_data = json.loads(batch_path.read_text(encoding='utf-8-sig'))
        before_response = copy.deepcopy(response_data)
        before_batch = copy.deepcopy(batch_data)

        assembled = assemble_batch_quotes(batch_data, response_data)
        self.assertEqual(response_data, before_response)
        self.assertEqual(batch_data, before_batch)

        c034 = assembled['SIBR-2023-ИО_b0094-c034']
        self.assertEqual(c034['assembled_page'], 94)
        self.assertEqual(c034['assembled_origin'], 'contiguous_paragraph_blocks')
        self.assertEqual(
            c034['assembled_block_ids'],
            [f'SIBR-2023-ИО:p94:b{k}' for k in range(81, 89)],
        )
        quote = c034['assembled_quote']
        self.assertIn('2023', quote)
        self.assertIn('ежегодное обучение', quote)
        self.assertIn('более 220', quote)
        self.assertIn('оценки соответствия готовой продукции', quote)
        self.assertNotIn('<p>', quote)
        self.assertNotIn('</p>', quote)

        # Also check a claim that includes a p93 running header in evidence alongside p94 blocks.
        c003 = assembled['SIBR-2023-ИО_b0094-c003']
        self.assertEqual(c003['assembled_page'], 94)
        self.assertEqual(c003['assembled_origin'], 'contiguous_paragraph_blocks')
        self.assertEqual(
            c003['assembled_block_ids'],
            ['SIBR-2023-ИО:p94:b20', 'SIBR-2023-ИО:p94:b21', 'SIBR-2023-ИО:p94:b22'],
        )


if __name__ == '__main__':
    unittest.main()
