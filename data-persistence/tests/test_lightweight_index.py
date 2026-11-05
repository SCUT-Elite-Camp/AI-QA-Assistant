import hashlib
import json

import pytest

from data_persistence.lightweight_index import connect, initialize, insert_chunk, LightweightIndex, vector_blob


class Embeddings:
    fingerprint = 'fixture-embedding-profile'
    calls = 0
    def encode(self, texts):
        self.calls += 1
        return [[1.0, 0.0] + [0.0] * 382 for _ in texts]


@pytest.fixture
def index(tmp_path):
    path = tmp_path / 'index.sqlite'
    docs = tmp_path / 'documents'
    docs.mkdir()
    with connect(path, readonly=False) as db:
        initialize(db, {'dimension': 384}, Embeddings.fingerprint)
        for i, (doc_id, text, first) in enumerate([
                ('denied', 'Restricted deployment instructions.', 1.0),
                ('allowed', 'Deployment requires current permission.', 0.8),
                ('other', 'Library storage belongs to its owner.', 0.1)]):
            source = {'content': text, 'version': 1, 'active_version': True}
            (docs / (doc_id + '.json')).write_text(json.dumps(source), encoding='utf-8')
            insert_chunk(db, {'doc_id': doc_id, 'chunk_id': doc_id + '-0', 'chunk_index': 0,
                'chunk_text': text, 'space': 'Enterprise', 'doc_type': 'md', 'source_version': '1',
                'content_hash': hashlib.sha256(text.encode()).hexdigest()},
                [first, (1 - first * first) ** 0.5] + [0.0] * 382)
    return LightweightIndex(path, Embeddings(), docs)


@pytest.mark.parametrize('mode', ['vector', 'bm25', 'hybrid'])
def test_scope_is_applied_before_topk(index, mode):
    rows = index.search('deployment', top_k=1, mode=mode, filters={'doc_ids': ['allowed']})
    assert [r['doc_id'] for r in rows] == ['allowed']
    assert rows[0]['chunk_text'] == 'Deployment requires current permission.'
    assert rows[0]['content_hash']


def test_empty_allowlist_does_not_embed_or_search(index):
    assert index.search('deployment', filters={'doc_ids': []}) == []
    assert index.embedder.calls == 0


def test_sql_literals_cannot_widen_scope(index):
    assert index.search('deployment', filters={'doc_ids': ["allowed') OR 1=1 --"]}) == []
    with pytest.raises(ValueError):
        index.search('deployment', filters={'expression': '1=1'})


def test_hybrid_deduplicates_channel_hits_and_handles_fts_punctuation(index):
    rows = index.search('"deployment" OR (permission): *', filters={'doc_ids': ['allowed', 'other']})
    assert rows[0]['doc_id'] == 'allowed'
    assert len({(r['doc_id'], r['chunk_index']) for r in rows}) == len(rows)


def test_model_profile_changes_are_rejected_on_each_search(index):
    with connect(index.path, readonly=False) as db:
        db.execute("UPDATE index_metadata SET value='another-model' WHERE key='embedding_fingerprint'")
    with pytest.raises(ValueError, match='index_embedding_profile_mismatch'):
        index.search('deployment')


def test_source_drift_cannot_rebind_old_vectors_to_new_provenance(index):
    (index.documents_dir / 'allowed.json').write_text(json.dumps({'content': 'Changed source.', 'version': 2}))
    with pytest.raises(ValueError, match='index_source_version_changed'):
        index.search('deployment', filters={'doc_ids': ['allowed']})


@pytest.mark.parametrize('vector', [[0.0] * 384, [float('nan')] * 384, [float('inf')] * 384, [1.0]])
def test_invalid_vectors_cannot_enter_the_index(vector):
    with pytest.raises(ValueError, match='invalid_vector'):
        vector_blob(vector)
