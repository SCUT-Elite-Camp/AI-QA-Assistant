"""Request-local retrieval diagnostics; never change ranking or authorization.

Only server-owned, version-bound labels permit relevance measurements. Text,
prompts, excerpts, secrets and actor identifiers are deliberately not logged.
"""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
import hashlib
import inspect
import json
import logging
import math
import os
from pathlib import Path
import re
import time
import uuid

LOGGER = logging.getLogger("retrieval.audit")
_TURN = ContextVar("retrieval_audit_turn", default=None)
_SEARCH = ContextVar("retrieval_audit_search", default=None)


def query_hash(query):
    """Normalize whitespace only; never silently translate or match aliases."""
    return hashlib.sha256(" ".join(str(query).split()).encode()).hexdigest()


def enabled():
    return os.getenv("RETRIEVAL_AUDIT_ENABLED", "true").lower() in {"1", "true", "yes"}


def _code(value):
    value = str(getattr(value, "value", value) or "")
    return value if re.fullmatch(r"[A-Za-z0-9_:.-]{0,160}", value) else "redacted"


def _emit(event, **fields):
    try:
        if enabled():
            LOGGER.info("RETRIEVAL_AUDIT %s", json.dumps(
                {"schema_version": 1, "event": event, **fields},
                ensure_ascii=True, allow_nan=False, separators=(",", ":")))
    except Exception:
        # Observability is best effort, including failing application log sinks.
        pass


def _row(item, rank):
    get = item.get if isinstance(item, dict) else lambda k, d=None: getattr(item, k, d)
    doc = str(get("doc_id") or "")[:256]
    chunk = get("chunk_id")
    index = get("chunk_index", get("index"))
    if not chunk and doc and isinstance(index, int):
        chunk = f"{doc}_chunk_{index}"
    row = {"rank": rank, "doc_id": doc, "chunk_id": str(chunk or "")[:512],
           "version_id": str(get("version_id") or get("source_version") or "")[:160]}
    for key in ("score", "vector_score", "bm25_score", "rerank_score", "ranking_score"):
        value = get(key)
        if isinstance(value, (int, float)) and math.isfinite(value):
            row[key] = float(value)
    for key in ("read_status", "rerank_status", "rerank_error", "ranking_policy"):
        if get(key):
            row[key] = _code(get(key))
    return row


@dataclass(frozen=True)
class Turn:
    trace_id: str
    question_hash: str
    mode: str


def _labels(question, filters, documents_dir):
    """Return known-positive anchors only when all labels are in current scope."""
    path = os.getenv("RETRIEVAL_AUDIT_LABELS_PATH", "")
    if not path:
        return "unlabelled", None, None
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        entries = payload["queries"]
        matches = [x for x in entries if x["query_hash"] == question]
        if not matches:
            return "unlabelled", None, None
        if len(matches) != 1:
            return "invalid_labels", None, None
        entry = matches[0]
        relevant = entry["relevant"]
        if not relevant:
            return "invalid_labels", None, None
        allowed = filters.get("doc_ids", filters.get("doc_id"))
        if isinstance(allowed, str):
            allowed = [allowed]
        if not isinstance(allowed, (list, tuple)):
            return "scope_unknown", None, None
        if any(x["doc_id"] not in allowed for x in relevant):
            return "out_of_scope", None, None
        root = Path(documents_dir).resolve()
        expected = set()
        for item in relevant:
            doc_id = item["doc_id"]
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", doc_id):
                return "invalid_labels", None, None
            document = json.loads((root / (doc_id + ".json")).read_text(encoding="utf-8"))
            if not document.get("active_version", False):
                return "stale_labels", None, None
            if not item.get("version_id") or document.get("version_id") != item["version_id"]:
                return "stale_labels", None, None
            if item["chunk_id"] not in {c.get("chunk_id") for c in document.get("chunks", [])}:
                return "stale_labels", None, None
            expected.add((doc_id, item["chunk_id"]))
        return "labelled_anchors", _code(entry["id"]), frozenset(expected)
    except Exception:
        return "labels_unavailable", None, None


def anchor_metrics(rows, expected):
    """Measure annotated anchors, not exhaustive corpus relevance or answer truth."""
    ranks = [x["rank"] for x in rows if (x["doc_id"], x["chunk_id"]) in expected]
    found = {(x["doc_id"], x["chunk_id"]) for x in rows} & set(expected)
    return {"anchor_recall": len(found) / len(expected), "anchor_hit": bool(found),
            "anchor_reciprocal_rank": 1 / min(ranks) if ranks else 0.0,
            "matched_anchors": len(found), "expected_anchors": len(expected),
            "cutoff": len(rows)}


def stage(name, items, **metadata):
    """Record immutable metadata snapshots; failures never affect business code."""
    try:
        search = _SEARCH.get()
        if not enabled() or search is None:
            return
        rows = [_row(item, i) for i, item in enumerate(items, 1)]
        # Retain every business candidate up to the explicit logging bound. Never
        # calculate a metric on truncated diagnostics as if it were the full set.
        limit = max(20, min(16384, int(os.getenv("RETRIEVAL_AUDIT_MAX_ROWS", "1000"))))
        truncated = len(rows) > limit
        metric = anchor_metrics(rows, search["expected"]) if search["expected"] and not truncated else None
        _emit("retrieval_stage", **search["identity"], stage=name,
              rows=rows[:limit], row_count=len(rows), truncated=truncated,
              label_status=search["label_status"], label_id=search["label_id"],
              metrics=metric, metric_basis="known_positive_chunk_ids_only",
              **metadata)
    except Exception:
        pass


def observe_stage(name):
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            result = fn(*args, **kwargs)
            stage(name, result)
            return result
        return wrapped
    return decorate


def observe_search(fn):
    signature = inspect.signature(fn)

    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not enabled():
            return fn(*args, **kwargs)
        token = None
        search = None
        started = time.perf_counter()
        try:
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            values = bound.arguments
            turn = _TURN.get()
            question = turn.question_hash if turn else query_hash(values.get("query", ""))
            filters = values.get("filters") or {}
            label_status, label_id, expected = _labels(question, filters, args[0].documents_dir)
            identity = {"trace_id": turn.trace_id if turn else str(values.get("trace_id") or "audit-" + uuid.uuid4().hex),
                        "search_id": uuid.uuid4().hex, "question_hash": question,
                        "search_query_hash": query_hash(values.get("query", "")),
                        "retrieval_mode": _code(values.get("mode")), "requested_top_k": values.get("top_k"),
                        "entrypoint": fn.__name__}
            search = {"identity": identity, "label_status": label_status, "label_id": label_id, "expected": expected}
            token = _SEARCH.set(search)
        except Exception:
            # Malformed metadata must not replace the original parameter error.
            token = _SEARCH.set(None)
        try:
            result = fn(*args, **kwargs)
            try:
                stage("returned_results", result)
                expanded = [*result, *[neighbor for parent in result
                            for neighbor in (parent.get("context_chunks") or [])]]
                stage("expanded_context", expanded)
            except Exception:
                pass
            return result
        except Exception as exc:
            if search:
                _emit("retrieval_error", **search["identity"], error_type=_code(type(exc).__name__))
            raise
        finally:
            if search:
                _emit("retrieval_end", **search["identity"], elapsed_ms=int((time.perf_counter() - started) * 1000))
            if token is not None:
                _SEARCH.reset(token)
    return wrapped


def observe_turn(fn):
    @wraps(fn)
    def wrapped(self, request, *args, **kwargs):
        if not enabled():
            return fn(self, request, *args, **kwargs)
        turn = Turn(str(kwargs.get("trace_id") or "audit-" + uuid.uuid4().hex),
                    query_hash(request.query), _code(request.weight_mode))
        token = _TURN.set(turn)
        started = time.perf_counter()
        _emit("qa_start", **turn.__dict__)
        try:
            result = fn(self, request, *args, **kwargs)
            run = getattr(result, "result", None) or getattr(result, "run_result", None)
            response = getattr(result, "response", None)
            grounding = getattr(run, "answer_grounding", None) or {}
            if not isinstance(grounding, dict):
                grounding = {}
            errors = grounding.get("errors", []) if isinstance(grounding, dict) else []
            _emit("qa_end", **turn.__dict__, elapsed_ms=int((time.perf_counter() - started) * 1000),
                  status=_code(getattr(response, "status", None) or getattr(run, "stop_reason", None)),
                  error_code=_code(getattr(run, "error_code", "")),
                  binding_errors=[_code(e) for e in errors[:100]],
                  semantic_validation=_code(grounding.get("semantic_validation", "not_recorded")),
                  evidence_count=len(getattr(run, "evidence", []) or []))
            return result
        except Exception as exc:
            _emit("qa_error", **turn.__dict__, error_type=_code(type(exc).__name__))
            raise
        finally:
            _TURN.reset(token)
    return wrapped


def context(items):
    try:
        turn = _TURN.get()
        if turn:
            _emit("model_context", **turn.__dict__, rows=[_row(x, i) for i, x in enumerate(items, 1)],
                  metrics=None, metric_status="compare_with_version_bound_labels_offline")
    except Exception:
        pass


def binding(result):
    try:
        turn = _TURN.get()
        if turn:
            _emit("answer_binding", **turn.__dict__, valid=result.get("valid"),
                  errors=[_code(x) for x in result.get("errors", [])[:100]],
                  semantic_validation=_code(result.get("semantic_validation", "not_recorded")))
    except Exception:
        pass
