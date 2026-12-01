"""Isolated observability contracts; no live database, credentials or models."""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from data_persistence import retrieval_audit as audit


@pytest.fixture
def setup(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("RETRIEVAL_AUDIT_ENABLED", "true")
    monkeypatch.delenv("RETRIEVAL_AUDIT_LABELS_PATH", raising=False)
    caplog.set_level(logging.INFO, logger="retrieval.audit")
    return tmp_path


def events(caplog):
    return [json.loads(r.getMessage().split("RETRIEVAL_AUDIT ", 1)[1])
            for r in caplog.records if r.name == "retrieval.audit"]


def labels(tmp_path, monkeypatch, *, version="v1", relevant=None):
    doc = {"doc_id": "doc", "version_id": "v1", "active_version": True,
           "chunks": [{"chunk_id": "doc_chunk_0"}, {"chunk_id": "doc_chunk_1"}]}
    (tmp_path / "doc.json").write_text(json.dumps(doc))
    record = {"id": "Q1", "query_hash": audit.query_hash("Who owns retrieval?"),
              "relevant": relevant if relevant is not None else [
                  {"doc_id": "doc", "chunk_id": "doc_chunk_0", "version_id": version}]}
    path = tmp_path / "labels.json"
    path.write_text(json.dumps({"queries": [record]}))
    monkeypatch.setenv("RETRIEVAL_AUDIT_LABELS_PATH", str(path))
    return path


class FakeSearch:
    def __init__(self, path):
        self.documents_dir = path

    @audit.observe_search
    def search(self, query, top_k=1, mode="hybrid", filters=None, trace_id=None):
        rows = [{"doc_id": "doc", "chunk_index": 1, "chunk_text": "PRIVATE EXCERPT", "score": .9},
                {"doc_id": "doc", "chunk_index": 0, "chunk_text": "PRIVATE EXCERPT", "score": .8}]
        audit.stage("fused_candidates", rows)
        audit.stage("rerank_input", rows)
        ranked = rows[:top_k]
        audit.stage("ranked_results", ranked)
        return ranked


def test_known_positive_lost_by_rerank_is_observable(setup, monkeypatch, caplog):
    labels(setup, monkeypatch)
    result = FakeSearch(setup).search("Who owns retrieval?", filters={"doc_ids": ["doc"]})
    rows = {e["stage"]: e for e in events(caplog) if e["event"] == "retrieval_stage"}
    assert result[0]["chunk_index"] == 1
    assert rows["rerank_input"]["metrics"]["anchor_recall"] == 1
    assert rows["rerank_input"]["metrics"]["anchor_reciprocal_rank"] == .5
    assert rows["ranked_results"]["metrics"]["anchor_recall"] == 0
    assert rows["ranked_results"]["metrics"]["anchor_hit"] is False


def test_unlabelled_is_null_not_zero(setup, caplog):
    FakeSearch(setup).search("Unlabelled question", filters={"doc_ids": ["doc"]})
    stage = next(e for e in events(caplog) if e["event"] == "retrieval_stage")
    assert stage["label_status"] == "unlabelled"
    assert stage["metrics"] is None


@pytest.mark.parametrize("filters,status", [({}, "scope_unknown"), ({"doc_ids": []}, "out_of_scope"),
                                                         ({"doc_ids": ["other"]}, "out_of_scope")])
def test_missing_or_denied_scope_is_not_a_recall_failure(setup, monkeypatch, caplog, filters, status):
    labels(setup, monkeypatch)
    FakeSearch(setup).search("Who owns retrieval?", filters=filters)
    stage = next(e for e in events(caplog) if e["event"] == "retrieval_stage")
    assert stage["label_status"] == status
    assert stage["metrics"] is None
    assert stage["label_id"] is None


def test_changed_version_invalidates_labels(setup, monkeypatch, caplog):
    labels(setup, monkeypatch, version="old")
    FakeSearch(setup).search("Who owns retrieval?", filters={"doc_ids": ["doc"]})
    stage = next(e for e in events(caplog) if e["event"] == "retrieval_stage")
    assert stage["label_status"] == "stale_labels"
    assert stage["metrics"] is None


def test_deleted_chunk_invalidates_labels(setup, monkeypatch, caplog):
    labels(setup, monkeypatch, relevant=[{"doc_id": "doc", "chunk_id": "missing", "version_id": "v1"}])
    FakeSearch(setup).search("Who owns retrieval?", filters={"doc_ids": ["doc"]})
    assert next(e for e in events(caplog) if e["event"] == "retrieval_stage")["label_status"] == "stale_labels"


def test_duplicate_hits_do_not_inflate_recall():
    rows = [{"rank": 1, "doc_id": "doc", "chunk_id": "a"},
            {"rank": 2, "doc_id": "doc", "chunk_id": "a"}]
    value = audit.anchor_metrics(rows, {("doc", "a"), ("doc", "b")})
    assert value["anchor_recall"] == .5
    assert value["matched_anchors"] == 1
    assert value["anchor_reciprocal_rank"] == 1


def test_log_contains_no_question_or_evidence_text(setup, caplog):
    FakeSearch(setup).search("PRIVATE QUESTION", filters={"doc_ids": ["doc"]})
    encoded = json.dumps(events(caplog))
    assert "PRIVATE QUESTION" not in encoded
    assert "PRIVATE EXCERPT" not in encoded
    assert "question_hash" in encoded


def test_broken_labels_are_best_effort(setup, monkeypatch, caplog):
    path = setup / "broken.json"
    path.write_text("not json")
    monkeypatch.setenv("RETRIEVAL_AUDIT_LABELS_PATH", str(path))
    assert FakeSearch(setup).search("Who owns retrieval?")[0]["chunk_index"] == 1
    assert next(e for e in events(caplog) if e["event"] == "retrieval_stage")["label_status"] == "labels_unavailable"


def test_failing_log_sink_does_not_fail_business_operation(setup, monkeypatch):
    monkeypatch.setattr(audit.LOGGER, "info", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    assert FakeSearch(setup).search("Who owns retrieval?")[0]["chunk_index"] == 1


def test_disabled_audit_is_a_noop(setup, monkeypatch, caplog):
    monkeypatch.setenv("RETRIEVAL_AUDIT_ENABLED", "false")
    FakeSearch(setup).search("Who owns retrieval?")
    assert not events(caplog)


def test_business_exception_and_context_are_preserved(setup, caplog):
    class Failing(FakeSearch):
        @audit.observe_search
        def search(self, query, top_k=1, mode="hybrid", filters=None, trace_id=None):
            raise LookupError("PRIVATE DETAIL")
    with pytest.raises(LookupError, match="PRIVATE DETAIL"):
        Failing(setup).search("Question")
    assert audit._SEARCH.get() is None
    assert "PRIVATE DETAIL" not in json.dumps(events(caplog))
    assert any(e["event"] == "retrieval_error" for e in events(caplog))


def test_turn_context_crosses_worker_and_resets(setup, caplog):
    class Pipeline:
        @audit.observe_turn
        def run(self, request, *, trace_id):
            with ThreadPoolExecutor(1) as pool:
                pool.submit(copy_context().run, FakeSearch(setup).search, request.query).result()
            return SimpleNamespace(response=SimpleNamespace(status="success"),
                                   result=SimpleNamespace(answer_grounding={}, evidence=[], error_code=""))
    Pipeline().run(SimpleNamespace(query="Question", weight_mode="fast"), trace_id="turn-1")
    assert {e["trace_id"] for e in events(caplog)} == {"turn-1"}
    assert audit._TURN.get() is None


def test_parallel_turns_do_not_share_identifiers(setup, caplog):
    class Pipeline:
        @audit.observe_turn
        def run(self, request, *, trace_id):
            FakeSearch(setup).search(request.query)
            return SimpleNamespace(response=SimpleNamespace(status="success"),
                                   result=SimpleNamespace(answer_grounding={}, evidence=[], error_code=""))
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(Pipeline().run, SimpleNamespace(query=q, weight_mode="thinking"), trace_id=t)
                   for q, t in [("Question A", "turn-a"), ("Question B", "turn-b")]]
        for f in futures:
            f.result()
    for e in events(caplog):
        assert e["question_hash"] == audit.query_hash("Question A" if e["trace_id"] == "turn-a" else "Question B")


def test_original_question_labels_survive_thinking_query_rewrite(setup, monkeypatch, caplog):
    labels(setup, monkeypatch)
    class Pipeline:
        @audit.observe_turn
        def run(self, request, *, trace_id):
            FakeSearch(setup).search("Rewritten search", filters={"doc_ids": ["doc"]})
            return SimpleNamespace(run_result=SimpleNamespace(stop_reason="final_answer", answer_grounding={}, evidence=[]))
    Pipeline().run(SimpleNamespace(query="Who owns retrieval?", weight_mode="thinking"), trace_id="turn-1")
    stage = next(e for e in events(caplog) if e["event"] == "retrieval_stage")
    assert stage["label_id"] == "Q1"
    assert stage["question_hash"] != stage["search_query_hash"]


def test_binding_errors_are_logged_without_draft_or_quote(setup, caplog):
    class Pipeline:
        @audit.observe_turn
        def run(self, request, *, trace_id):
            audit.binding({"valid": False, "errors": ["claim_1:reference_2:quote_not_in_source"],
                           "model_answer": "PRIVATE DRAFT"})
            return SimpleNamespace(result=SimpleNamespace(answer_grounding={
                "errors": ["claim_1:reference_2:quote_not_in_source"], "model_answer": "PRIVATE DRAFT"},
                evidence=[], error_code="claim_binding_validation_failed"),
                response=SimpleNamespace(status="quality_validation_failed"))
    Pipeline().run(SimpleNamespace(query="Question", weight_mode="fast"), trace_id="turn-1")
    result = next(e for e in events(caplog) if e["event"] == "qa_end")
    assert result["binding_errors"] == ["claim_1:reference_2:quote_not_in_source"]
    assert "PRIVATE DRAFT" not in json.dumps(events(caplog))


def test_truncated_diagnostics_do_not_claim_full_metrics(setup, monkeypatch, caplog):
    labels(setup, monkeypatch)
    monkeypatch.setenv("RETRIEVAL_AUDIT_MAX_ROWS", "20")
    class Large(FakeSearch):
        @audit.observe_search
        def search(self, query, top_k=1, mode="hybrid", filters=None, trace_id=None):
            return [{"doc_id": "doc", "chunk_index": i} for i in range(30)]
    assert len(Large(setup).search("Who owns retrieval?", filters={"doc_ids": ["doc"]})) == 30
    stage = next(e for e in events(caplog) if e["event"] == "retrieval_stage")
    assert stage["truncated"] and stage["metrics"] is None
    assert len(stage["rows"]) == 20 and stage["row_count"] == 30


def test_optional_null_neighbor_metadata_does_not_break_search(setup, caplog):
    class OptionalContext(FakeSearch):
        @audit.observe_search
        def search(self, query, top_k=1, mode="hybrid", filters=None, trace_id=None):
            return [{"doc_id": "doc", "chunk_id": "doc_chunk_0", "context_chunks": None}]
    result = OptionalContext(setup).search("Question")
    assert result[0]["context_chunks"] is None
    assert any(e.get("stage") == "expanded_context" for e in events(caplog))
