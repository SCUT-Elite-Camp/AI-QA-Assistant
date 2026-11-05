"""Small-catalog exact cosine search and FTS5, filtered before ranking."""
from __future__ import annotations

import json
import hashlib
import math
import re
import sqlite3
import struct
from pathlib import Path
from contextlib import contextmanager

from storage.filtering import normalize_filters


def vector_blob(vector, dimension=384):
    values = [float(v) for v in vector]
    if len(values) != dimension or not all(math.isfinite(v) for v in values) or not any(values):
        raise ValueError('invalid_vector')
    return struct.pack('<' + 'f' * dimension, *values)


@contextmanager
def connect(path, *, readonly=True):
    import sqlite_vec
    resolved = Path(path).resolve()
    db = sqlite3.connect(resolved.as_uri() + '?mode=ro' if readonly else str(resolved), uri=readonly, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.enable_load_extension(True)
        sqlite_vec.load(db)
        db.enable_load_extension(False)
    except BaseException:
        db.close()
        raise
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize(db, profile, fingerprint):
    db.executescript('''
        CREATE TABLE index_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE chunks (id INTEGER PRIMARY KEY, doc_id TEXT NOT NULL, chunk_id TEXT NOT NULL,
            chunk_index INTEGER NOT NULL, space TEXT NOT NULL, doc_type TEXT NOT NULL,
            payload TEXT NOT NULL, embedding BLOB NOT NULL CHECK(vec_length(embedding)=384),
            UNIQUE(doc_id,chunk_index));
        CREATE INDEX chunks_doc ON chunks(doc_id);
        CREATE VIRTUAL TABLE lexical USING fts5(text, tokenize='porter unicode61');
    ''')
    db.executemany('INSERT INTO index_metadata VALUES (?,?)', [('schema', 'sqlite-vec-fts-v1'),
        ('embedding_fingerprint', fingerprint), ('embedding_profile', json.dumps(profile, sort_keys=True))])


def insert_chunk(db, row, embedding):
    index = db.execute('INSERT INTO chunks(doc_id,chunk_id,chunk_index,space,doc_type,payload,embedding) VALUES (?,?,?,?,?,?,?)',
        (row['doc_id'], row['chunk_id'], row['chunk_index'], row.get('space', ''), row.get('doc_type', ''),
         json.dumps(row, ensure_ascii=False, allow_nan=False), vector_blob(embedding))).lastrowid
    db.execute('INSERT INTO lexical(rowid,text) VALUES (?,?)', (index, row.get('index_text') or row['chunk_text']))


class LightweightIndex:
    """No stored ACL decisions. The caller supplies its current allowed scope."""
    def __init__(self, path, embedder, documents_dir=None):
        self.path, self.embedder = Path(path), embedder
        self.documents_dir = Path(documents_dir) if documents_dir is not None else None
        self.cache_identity = 'sqlite-vec-fts-v1'
        with connect(self.path) as db:
            metadata = dict(db.execute('SELECT key,value FROM index_metadata'))
        if (metadata.get('schema') != self.cache_identity
                or metadata.get('embedding_fingerprint') != embedder.fingerprint):
            raise ValueError('index_embedding_profile_mismatch')

    def _check_profile(self, db):
        metadata = dict(db.execute('SELECT key,value FROM index_metadata'))
        if metadata.get('schema') != 'sqlite-vec-fts-v1' or metadata.get('embedding_fingerprint') != self.embedder.fingerprint:
            raise ValueError('index_embedding_profile_mismatch')

    @staticmethod
    def _scope(filters):
        filters = normalize_filters(filters)
        clauses, values = [], []
        for key in ('doc_ids', 'chunk_ids'):
            if key in filters:
                if not filters[key]:
                    return '0', []
                column = 'doc_id' if key == 'doc_ids' else 'chunk_id'
                clauses.append('c.' + column + ' IN (' + ','.join('?' for _ in filters[key]) + ')')
                values.extend(filters[key])
        for key in ('space', 'doc_type'):
            if key in filters:
                clauses.append('c.' + key + '=?')
                values.append(filters[key])
        return ' AND '.join(clauses) or '1', values

    def search(self, query, top_k=5, mode='hybrid', filters=None):
        if mode not in {'hybrid', 'vector', 'bm25'} or type(top_k) is not int or not 1 <= top_k <= 100:
            raise ValueError('invalid_lightweight_search')
        scope, arguments = self._scope(filters)
        if scope == '0':
            return []
        limit = max(20, top_k)
        vector, lexical = [], []
        # This scalar KNN scans only the SQL-filtered candidates. It deliberately
        # avoids a global TopK followed by an ACL post-filter that loses recall.
        with connect(self.path) as db:
            self._check_profile(db)
            if mode != 'bm25':
                blob = vector_blob(self.embedder.encode([query])[0])
                vector = db.execute('SELECT c.id,c.payload,vec_distance_cosine(c.embedding,?) AS distance '
                    'FROM chunks c WHERE ' + scope + ' ORDER BY distance,c.id LIMIT ?', [blob, *arguments, limit]).fetchall()
            terms = list(dict.fromkeys(re.findall(r'[^\W_]+', query, re.UNICODE)))[:64]
            if mode != 'vector' and terms:
                expression = ' OR '.join('"' + term.replace('"', '""') + '"' for term in terms)
                lexical = db.execute('SELECT c.id,c.payload,bm25(lexical) AS distance FROM lexical '
                    'JOIN chunks c ON c.id=lexical.rowid WHERE lexical MATCH ? AND ' + scope +
                    ' ORDER BY distance,c.id LIMIT ?', [expression, *arguments, limit]).fetchall()
        candidates = {}
        for channel, hits in [('vector', vector), ('bm25', lexical)]:
            for rank, hit in enumerate(hits, 1):
                row = candidates.setdefault(hit['id'], {**json.loads(hit['payload']), 'score': 0.0,
                    'vector_score': 0.0, 'bm25_score': 0.0, 'rerank_status': 'algorithmic_rrf'})
                row['score'] += 1.0 / (60 + rank)
                row[channel + '_score'] = (1.0 - hit['distance']) if channel == 'vector' else -hit['distance']
        current = {}
        if self.documents_dir is not None:
            for row in candidates.values():
                doc_id = row['doc_id']
                if doc_id not in current:
                    if not re.fullmatch(r'[A-Za-z0-9_.-]+', doc_id) or doc_id in {'.', '..'}:
                        raise ValueError('invalid_index_document_id')
                    source = json.loads((self.documents_dir / (doc_id + '.json')).read_text(encoding='utf-8'))
                    metadata = source.get('metadata') or {}
                    version = source.get('source_version') or source.get('version') or metadata.get('version') or source.get('last_updated')
                    body_hash = hashlib.sha256(source['content'].encode('utf-8')).hexdigest()
                    current[doc_id] = (str(version), body_hash, source.get('active_version', True))
                if current[doc_id] != (row.get('source_version'), row.get('content_hash'), True):
                    raise ValueError('index_source_version_changed')
        return sorted(candidates.values(), key=lambda r: (-r['score'], r['doc_id'], r['chunk_index']))[:top_k]
