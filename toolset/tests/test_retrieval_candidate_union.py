"""Regression coverage for lexical-only evidence and bounded table completion."""
import json

import pytest

from retrieval.reranker import BEFORE_RERANK
from tool_layer.search_tool import SearchTool


def test_lexical_only_tail_reaches_ranker_and_its_access_guard(monkeypatch, tmp_path):
    # Verify channel retention independently of the final ensemble preference.
    monkeypatch.setenv('RETRIEVAL_RANKING_POLICY', 'neural')
    monkeypatch.setenv('RERANK_ENABLED', 'true')
    monkeypatch.setenv('RERANK_CANDIDATE_K', '20')
    monkeypatch.setenv('RETRIEVAL_CANDIDATE_K', '20')
    vector, lexical = [], []
    for channel, rows in [('vector', vector), ('lexical', lexical)]:
        for index in range(20):
            doc_id = f'{channel}_{index}'
            text = 'The required incident evidence' if doc_id == 'lexical_19' else f'Unrelated {doc_id}'
            (tmp_path / f'{doc_id}.json').write_text(json.dumps({
                'doc_id': doc_id, 'content': text,
                'chunks': [{'index': 0, 'chunk_id': f'{doc_id}_chunk_0', 'text': text}],
            }), encoding='utf-8')
            rows.append({'doc_id': doc_id, 'chunk_index': 0, 'text': text,
                         'score': .9, 'vector_score': .9, 'bm25_score': .9,
                         'raw_bm25_score': 10, '_bm25_matched': True})
    tool = SearchTool(documents_dir=str(tmp_path))
    monkeypatch.setattr(tool, '_vector_search', lambda q, k, f: vector[:k])
    monkeypatch.setattr(tool, '_bm25_search', lambda q, k, f, **kw: lexical[:k])
    checked, predicted = [], []

    class Model:
        def tokenizer(self, *args, **kwargs):
            return {'input_ids': [1]}

        def predict(self, pairs, **kwargs):
            predicted.extend(pairs)
            return [10 if 'required incident evidence' in passage else -1 for _, passage in pairs]

    monkeypatch.setattr('retrieval.reranker._load_model', lambda *args: Model())
    token = BEFORE_RERANK.set(lambda rows: checked.extend(row['doc_id'] for row in rows))
    try:
        result = tool.search_direct('Which incident affected the customer?', top_k=1)
    finally:
        BEFORE_RERANK.reset(token)
    assert len(checked) == len(predicted) == 40
    assert 'lexical_19' in checked
    assert result[0]['doc_id'] == 'lexical_19'
    assert result[0]['rerank_status'] == 'completed'

    def deny_tail(rows):
        assert any(row['doc_id'] == 'lexical_19' for row in rows)
        error = PermissionError('revoked lexical source')
        error.source_access_failure = True
        raise error

    token = BEFORE_RERANK.set(deny_tail)
    predicted.clear()
    monkeypatch.setenv('RETRIEVAL_RANKING_POLICY', 'ensemble')
    try:
        with pytest.raises(PermissionError, match='revoked lexical source'):
            tool.search_direct('Which incident affected the customer?', top_k=1)
    finally:
        BEFORE_RERANK.reset(token)
    assert predicted == []


def test_small_table_completion_includes_other_row_groups_without_changing_top_k(monkeypatch, tmp_path):
    monkeypatch.setenv('RERANK_ENABLED', 'false')
    monkeypatch.setenv('RETRIEVAL_CONTEXT_ENABLED', 'true')
    chunks = [{'index': i, 'chunk_id': f'table_chunk_{i}', 'chunk_type': 'table',
               'table_id': 'sheet-one', 'text': f'| Employee | Contribution |\n| Person {i} | Task {i} |',
               'section_path': []} for i in range(3)]
    chunks.append({'index': 3, 'chunk_id': 'unrelated', 'chunk_type': 'table',
                   'table_id': 'sheet-two', 'text': 'Other business table', 'section_path': []})
    (tmp_path / 'table.json').write_text(json.dumps({
        'doc_id': 'table', 'version': 'v1', 'chunks': chunks,
    }), encoding='utf-8')

    class Backend:
        def search(self, *args, **kwargs):
            return [{'doc_id': 'table', 'chunk_index': 0, 'text': chunks[0]['text'], 'score': 1}]

    result = SearchTool(backend=Backend(), documents_dir=str(tmp_path)).search_direct('contributions', top_k=1)
    assert len(result) == 1
    context = result[0]['context_chunks']
    assert [row['chunk_index'] for row in context] == [1, 2]
    assert len({row['evidence_ref'] for row in [result[0], *context]}) == 3
    assert all(row['source_version'] == 'v1' for row in context)
    assert all(row['read_status'] == 'original_excerpt_loaded' for row in context)
    monkeypatch.setenv('RETRIEVAL_CONTEXT_ENABLED', 'false')
    assert 'context_chunks' not in SearchTool(backend=Backend(), documents_dir=str(tmp_path)).search_direct('contributions', top_k=1)[0]


def test_other_table_rows_are_considered_before_semantic_top_k(monkeypatch, tmp_path):
    monkeypatch.setenv('RERANK_ENABLED', 'true')
    monkeypatch.setenv('RETRIEVAL_CONTEXT_ENABLED', 'true')
    chunks = [{'index': i, 'chunk_id': f'row-{i}', 'chunk_type': 'table',
               'table_id': 'contributions', 'text': f'Employee {i}: contribution {i}',
               'section_path': []} for i in range(3)]
    (tmp_path / 'table.json').write_text(json.dumps({'doc_id': 'table', 'chunks': chunks}), encoding='utf-8')
    class Backend:
        def search(self, *args, **kwargs):
            return [{'doc_id': 'table', 'chunk_index': 0, 'text': chunks[0]['text'], 'score': 1}]
    checked = []
    def rank(query, rows, top_k):
        checked.extend(rows)
        return sorted(rows, key=lambda row: row['chunk_index'], reverse=True)[:top_k]
    monkeypatch.setattr('tool_layer.search_tool.rerank', rank)
    result = SearchTool(backend=Backend(), documents_dir=str(tmp_path)).search_direct('Employee 2 contribution', top_k=1)
    assert {row['chunk_index'] for row in checked} == {0, 1, 2}
    assert result[0]['chunk_index'] == 2
