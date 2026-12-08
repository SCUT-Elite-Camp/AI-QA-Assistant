from retrieval.bm25_index import BM25Index


def test_document_scope_is_applied_before_top_k_ranking():
    index = BM25Index()
    index._chunk_meta = [
        {"doc_id": "other", "chunk_id": f"other-{i}", "text": "alpha"}
        for i in range(30)
    ] + [{"doc_id": "target", "chunk_id": "target-0", "text": "beta"}]
    index._tokenized_corpus = [index._analyzer.analyze(row["text"]) for row in index._chunk_meta]
    from rank_bm25 import BM25Okapi
    index._bm25 = BM25Okapi(index._tokenized_corpus)

    rows = index.search("alpha", top_k=5, filters={"doc_ids": ["target"]})

    assert [row["doc_id"] for row in rows] == ["target"]


def test_search_matched_retains_negative_idf_hits_and_excludes_padding():
    index = BM25Index()
    index._chunk_meta = [
        {"doc_id": "d1", "chunk_id": "d1-0", "chunk_index": 0, "text": "retry policy alpha"},
        {"doc_id": "d2", "chunk_id": "d2-0", "chunk_index": 0, "text": "retry policy beta"},
        {"doc_id": "d3", "chunk_id": "d3-0", "chunk_index": 0, "text": "retry policy gamma"},
    ]
    index._tokenized_corpus = [index._analyzer.analyze(row["text"]) for row in index._chunk_meta]
    from rank_bm25 import BM25Okapi
    index._bm25 = BM25Okapi(index._tokenized_corpus)

    raw_rows = index.search("retry", top_k=5)
    assert len(raw_rows) == 3
    assert all(row["score"] < 0 for row in raw_rows)

    matched_rows = index.search_matched("retry", top_k=5)
    assert len(matched_rows) == 3
    assert [row["doc_id"] for row in matched_rows] == [row["doc_id"] for row in raw_rows]

    # When unmatched 0.0 rows outnumber top_k, search_matched still returns the negative-IDF matches
    index._chunk_meta = [
        {"doc_id": f"m{i}", "chunk_id": f"m{i}-0", "chunk_index": 0, "text": "retry common"}
        for i in range(4)
    ] + [
        {"doc_id": f"pad{i}", "chunk_id": f"pad{i}-0", "chunk_index": 0, "text": "common"}
        for i in range(3)
    ]
    index._tokenized_corpus = [index._analyzer.analyze(row["text"]) for row in index._chunk_meta]
    index._bm25 = BM25Okapi(index._tokenized_corpus)

    unfiltered = index.search("retry", top_k=2)
    assert all(row["doc_id"].startswith("pad") and row["score"] == 0.0 for row in unfiltered)

    filtered = index.search_matched("retry", top_k=2)
    assert len(filtered) == 2
    assert all(row["doc_id"].startswith("m") and row["score"] < 0 for row in filtered)
