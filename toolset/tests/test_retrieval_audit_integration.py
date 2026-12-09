"""Exercise real search/ranking orchestration with fake backend and reranker."""
import json
import logging
from types import SimpleNamespace

from data_persistence.retrieval_audit import query_hash
from tool_layer.search_tool import SearchTool
import tool_layer.search_tool as search_module
import retrieval.reranker as ranking


class Backend:
    def __init__(self):
        self.calls = 0

    def search(self, query, top_k, mode, filters=None):
        self.calls += 1
        return [{"doc_id": "doc", "chunk_index": i, "chunk_text": text, "score": .9 - i / 10}
                for i, text in enumerate(["The retrieval owner is Alice.", "Unrelated deployment notes."])]


def build(tmp_path, monkeypatch, caplog):
    # This diagnostic fixture deliberately exercises pure neural ranking loss.
    monkeypatch.setenv('RETRIEVAL_RANKING_POLICY', 'neural')
    monkeypatch.setenv("RETRIEVAL_AUDIT_ENABLED", "true")
    monkeypatch.setenv("RERANK_ENABLED", "true")
    caplog.set_level(logging.INFO, logger="retrieval.audit")
    (tmp_path / "doc.json").write_text(json.dumps({"doc_id": "doc", "title": "Project ownership",
        "active_version": True, "version_id": "v1", "chunks": [
            {"chunk_id": "doc_chunk_0", "index": 0, "text": "The retrieval owner is Alice."},
            {"chunk_id": "doc_chunk_1", "index": 1, "text": "Unrelated deployment notes."}]}))
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"queries": [{"id": "Q1", "query_hash": query_hash("Who owns retrieval?"),
        "relevant": [{"doc_id": "doc", "chunk_id": "doc_chunk_0", "version_id": "v1"}]}]}))
    monkeypatch.setenv("RETRIEVAL_AUDIT_LABELS_PATH", str(labels))
    fake = SimpleNamespace(tokenizer=lambda *a, **k: {"input_ids": [1]},
                           predict=lambda pairs, **k: [.1, .9])
    monkeypatch.setattr(ranking, "_load_model", lambda *a: fake)
    return SearchTool(backend=Backend(), documents_dir=str(tmp_path))


def records(caplog):
    return [json.loads(r.getMessage().split("RETRIEVAL_AUDIT ", 1)[1])
            for r in caplog.records if r.name == "retrieval.audit"]


def test_actual_search_reports_evidence_lost_by_reranking(tmp_path, monkeypatch, caplog):
    tool = build(tmp_path, monkeypatch, caplog)
    result = tool.search_direct("Who owns retrieval?", top_k=1, filters={"doc_ids": ["doc"]}, trace_id="test-request")
    assert result[0]["chunk_index"] == 1
    stages = {e["stage"]: e for e in records(caplog) if e["event"] == "retrieval_stage"}
    assert stages["fused_candidates"]["metrics"]["anchor_recall"] == 1
    assert stages["rerank_input"]["metrics"]["anchor_recall"] == 1
    assert stages["ranked_results"]["metrics"]["anchor_recall"] == 0
    assert stages["ranked_results"]["rows"][0]["rerank_score"] == .9
    assert tool.backend.calls == 1


def test_cache_hit_still_records_candidates_and_reranking(tmp_path, monkeypatch, caplog):
    tool = build(tmp_path, monkeypatch, caplog)
    monkeypatch.setattr(search_module, "cache_enabled", lambda name: True)
    monkeypatch.setattr(tool, "_cache_identity", lambda *args: {"key": "test"})
    cache = {}
    def get_or_load(namespace, identity, loader, **kwargs):
        if "rows" not in cache:
            cache["rows"] = loader()
        return cache["rows"]
    monkeypatch.setattr(search_module, "get_or_load", get_or_load)
    for _ in range(2):
        tool.search_direct("Who owns retrieval?", top_k=1, filters={"doc_ids": ["doc"]})
    entries = records(caplog)
    assert tool.backend.calls == 1
    assert [e["cache_hit"] for e in entries if e.get("stage") == "candidate_cache"] == [False, True]
    assert len([e for e in entries if e.get("stage") == "rerank_input"]) == 2
    assert len({e["search_id"] for e in entries}) == 2
