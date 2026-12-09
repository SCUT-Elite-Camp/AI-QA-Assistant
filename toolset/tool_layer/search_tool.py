from contextvars import ContextVar
import json
import logging
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional
from data_persistence.retrieval_audit import observe_search, observe_stage, stage as audit_stage
from data_persistence.vector import matches_filters, normalize_filters
from .base_tool import BaseTool
from .evidence_metadata import chunk_metadata, source_metadata
from retrieval.reranker import candidate_count, enabled as rerank_enabled, rerank
from retrieval.rank_fusion import ranking_policy, select_ranked
from data_persistence.content_cache import (current_actor,enabled as cache_enabled,
    get_or_load,file_stamp,load_projection,skip_write,projection_scope)
from data_persistence.static_resources import resource,RETRIEVAL_RULES,RETRIEVAL_CONSTANTS


logging.getLogger(__name__).addHandler(logging.NullHandler())

_PUBLIC_FILTER_KEYS = frozenset({"doc_id", "doc_ids", "space", "doc_type"})
_PROVENANCE_RESULT_FIELDS = (
    "chunk_type", "block_id", "table_id", "page_number", "bbox_json", "metadata_json",
    "page_regions",
)
_DEFAULT_RRF_K = 30
_FUSION_AUDIT_META: ContextVar[Optional[Dict[str, Any]]] = ContextVar("search_tool_fusion_audit_meta", default=None)
_ACTIVE_FUSION_CONFIG: ContextVar[Optional[Dict[str, Any]]] = ContextVar("search_tool_active_fusion_config", default=None)


class RetrievalError(Exception):
    """Raised when the retrieval tool cannot complete a search."""
    pass


class RetrievalParameterError(ValueError):
    """Raised when the caller passes invalid retrieval parameters."""
    pass


def _normalize_scores(scores: Iterable[float]) -> List[float]:
    values = []
    for score in scores:
        try:
            values.append(float(score))
        except (TypeError, ValueError):
            values.append(0.0)

    if not values:
        return []

    if all(0.0 <= score <= 1.0 for score in values):
        return values

    mn = min(values)
    mx = max(values)
    if abs(mx - mn) < 1e-12:
        return [1.0 if mx > 0 else 0.0 for _ in values]

    return [(score - mn) / (mx - mn) for score in values]


def _safe_float(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _bbox_list(value) -> list[float] | None:
    if isinstance(value, dict):
        value = [value.get(key) for key in ("x0", "y0", "x1", "y1")]
    if not isinstance(value, list) or len(value) != 4:
        return None
    try:
        result = [float(item) for item in value]
    except (TypeError, ValueError):
        return None
    return result if all(math.isfinite(item) for item in result) and result[2] >= result[0] and result[3] >= result[1] else None


def _string_list(value) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(str(item) for item in value if item not in (None, "")))


def _page_regions_from_provenance(page_number, bbox_json, metadata_json) -> list[dict]:
    """Normalize structured regions, falling back to legacy scalar provenance."""
    metadata: dict = {}
    if isinstance(metadata_json, str) and metadata_json:
        try:
            parsed = json.loads(metadata_json)
            metadata = parsed if isinstance(parsed, dict) else {}
        except (json.JSONDecodeError, TypeError):
            metadata = {}

    normalized: list[dict] = []
    raw_regions = metadata.get("page_regions", [])
    if isinstance(raw_regions, list):
        for item in raw_regions:
            if not isinstance(item, dict):
                continue
            bbox = _bbox_list(item.get("bbox"))
            try:
                region_page = int(item.get("page_number", 0))
                confidence = float(item.get("confidence", 1.0))
            except (TypeError, ValueError):
                continue
            if region_page < 1 or bbox is None or not math.isfinite(confidence) or not 0 <= confidence <= 1:
                continue
            normalized.append({
                "page_number": region_page,
                "bbox": bbox,
                "block_ids": _string_list(item.get("block_ids", [])),
                "table_ids": _string_list(item.get("table_ids", [])),
                "sources": _string_list(item.get("sources", [])),
                "confidence": confidence,
            })
    if normalized:
        return sorted(normalized, key=lambda item: item["page_number"])

    try:
        scalar_page = int(page_number or 0)
        scalar_bbox = _bbox_list(json.loads(bbox_json)) if bbox_json else None
    except (json.JSONDecodeError, TypeError, ValueError):
        return []
    if scalar_page < 1 or scalar_bbox is None:
        return []
    source = metadata.get("source")
    return [{
        "page_number": scalar_page,
        "bbox": scalar_bbox,
        "block_ids": [],
        "table_ids": [],
        "sources": [source] if isinstance(source, str) and source else [],
        "confidence": 1.0,
    }]


def _chunk_key(row: Dict) -> tuple:
    return (str(row.get("doc_id")), int(row.get("chunk_index", 0)))


def _matches_filters(item: Dict, filters: Dict, doc_meta: Optional[Dict] = None) -> bool:
    combined = dict(doc_meta or {})
    combined.update(
        {key: value for key, value in item.items() if value not in (None, "")}
    )
    return matches_filters(combined, filters)


def _normalize_public_filters(filters: Optional[Dict]) -> Dict:
    if isinstance(filters, dict):
        unknown = set(filters) - _PUBLIC_FILTER_KEYS
        if unknown:
            names = ", ".join(sorted(unknown))
            raise RetrievalParameterError(
                f"invalid_filters: unsupported filter keys: {names}"
            )
        if "doc_id" in filters and not isinstance(filters["doc_id"], str):
            raise RetrievalParameterError("invalid_filters: doc_id must be a string")
        if "doc_ids" in filters and not isinstance(filters["doc_ids"], list):
            raise RetrievalParameterError("invalid_filters: doc_ids must be an array")
    try:
        return normalize_filters(filters)
    except ValueError as exc:
        raise RetrievalParameterError(f"invalid_filters: {exc}") from exc


def _hybrid_search(vector_rows: list[dict], bm25_rows: list[dict], top_k: int, rrf_k: int = _DEFAULT_RRF_K, bm25_weight: float = 1.0) -> list[dict]:
    vector_rank = {_chunk_key(row): rank for rank, row in enumerate(vector_rows, start=1)}
    bm25_rank = {_chunk_key(row): rank for rank, row in enumerate(bm25_rows, start=1)}
    vector_scores = {_chunk_key(row): row["vector_score"] for row in vector_rows}
    bm25_scores = {_chunk_key(row): row["bm25_score"] for row in bm25_rows}

    merged = {}
    for row in vector_rows + bm25_rows:
        key = _chunk_key(row)
        if key not in merged:
            merged[key] = dict(row)

        rrf_score = 0.0
        if key in vector_rank:
            rrf_score += 1.0 / (rrf_k + vector_rank[key])
        if key in bm25_rank:
            rrf_score += bm25_weight / (rrf_k + bm25_rank[key])

        merged[key]["score"] = rrf_score
        merged[key]["vector_score"] = vector_scores.get(key, 0.0)
        merged[key]["bm25_score"] = bm25_scores.get(key, 0.0)

    rows = list(merged.values())
    rows.sort(key=lambda item: item["score"], reverse=True)

    final_scores = _normalize_scores([row["score"] for row in rows])
    for row, score in zip(rows, final_scores):
        row["score"] = score

    rows.sort(key=lambda item: item["score"], reverse=True)
    return rows[:top_k]


class SearchTool(BaseTool):
    """Agent-facing retrieval tool."""

    VALID_MODES = {"vector", "bm25", "hybrid"}

    def __init__(
        self,
        backend=None,
        documents_dir: Optional[str] = None,
        logger: Optional[logging.Logger] = None,
        min_score: float = 0.0,
        rrf_k: Optional[int] = None,
    ):
        from data_persistence.documents import resolve_documents_dir

        if rrf_k is not None:
            self._validate_rrf_k(
                rrf_k,
                exc_type=RetrievalParameterError,
                message="rrf_k must be an integer from 1 to 200",
            )

        default_documents_dir = resolve_documents_dir()
        self.documents_dir = (
            Path(documents_dir) if documents_dir else
            default_documents_dir
        )
        self.bm25_path = Path(os.getenv("BM25_INDEX_PATH", str(default_documents_dir.parent / "bm25_index.pkl")))

        self.backend = backend
        self.logger = logger or logging.getLogger(__name__)
        self.latest_results: List[Dict[str, Any]] = []
        self.min_score = min_score
        self._explicit_rrf_k = rrf_k
        self.rrf_k = _DEFAULT_RRF_K if rrf_k is None else rrf_k

        self._milvus_store = None
        self._bm25_index = None

        vector_backend = os.getenv('VECTOR_STORE_BACKEND', 'milvus')
        if vector_backend not in {'milvus', 'sqlite_vec'}:
            raise ValueError('invalid_VECTOR_STORE_BACKEND')
        if self.backend is None and vector_backend == 'sqlite_vec':
            from data_persistence.lightweight_index import LightweightIndex
            from pipeline.indexing.onnx_embedder import configured_embedder
            if os.getenv('EMBEDDING_PROVIDER') != 'onnx':
                raise ValueError('sqlite_vec_requires_onnx_embedding')
            self.backend = LightweightIndex(os.environ['SQLITE_VECTOR_PATH'], configured_embedder(), self.documents_dir)

    @property
    def milvus_store(self):
        if self._milvus_store is None:
            from data_persistence.vector import MilvusStore
            self._milvus_store = MilvusStore()
        return self._milvus_store

    @property
    def bm25_index(self):
        if self._bm25_index is None:
            from retrieval.bm25_index import BM25Index
            if self.bm25_path.exists():
                self._bm25_index = BM25Index.load_from_file(str(self.bm25_path))
            else:
                self._bm25_index = BM25Index()
        return self._bm25_index

    @property
    def name(self) -> str:
        return "search_documents"

    @property
    def description(self) -> str:
        return (
            "Search the document database for information matching the query. "
            "Use this tool when you need to answer questions about regulations, "
            "rules, project structures, or work divisions."
        )

    @property
    def parameters(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "The search query keywords or question."
                },
                "top_k": {
                    "type": "integer",
                    "description": "Number of document chunks to retrieve (1-20).",
                    "default": 5,
                    "minimum": 1,
                    "maximum": 20,
                },
                "mode": {
                    "type": "string",
                    "description": "Retrieval mode: 'vector', 'bm25', or 'hybrid'.",
                    "default": "hybrid",
                        "enum": self._mode_labels(),
                },
                "filters": {
                    "type": "object",
                    "properties": {
                        "doc_id": {"type": "string"},
                        "doc_ids": {"type": "array", "items": {"type": "string"}},
                        "space": {"type": "string"},
                        "doc_type": {"type": "string"},
                    },
                    "additionalProperties": False,
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        }

    def execute(self, **kwargs: Any) -> Any:
        query = kwargs.get("query")
        top_k = kwargs.get("top_k", 5)
        mode = kwargs.get("mode", "hybrid")
        filters = kwargs.get("filters")

        results = self.search(
            query=query,
            top_k=top_k,
            mode=mode,
            filters=filters,
            min_score=self.min_score,
        )
        self.latest_results = results

        if not results:
            return "No relevant documents found."

        blocks = []
        for index, item in enumerate(results, start=1):
            blocks.append(
                f"[{index}] title: {item.get('title')}\n"
                f"doc_id: {item.get('doc_id')}\n"
                f"chunk_id: {item.get('chunk_id')}\n"
                f"content: {item.get('chunk_text')}\n"
                f"score: {item.get('score'):.4f}"
            )
        return "\n\n".join(blocks)

    def _mode_labels(self):
        labels=resource('retrieval.labels',['vector','bm25','hybrid'],'labels')
        if set(labels)!=self.VALID_MODES:raise ValueError('unsupported_retrieval_labels')
        return labels

    @projection_scope()
    @observe_search
    def search(
        self,
        query: str,
        top_k: int = 5,
        mode: str = "hybrid",
        filters: Optional[Dict] = None,
        min_score: float = 0.0,
        trace_id: Optional[str] = None,
    ) -> List[Dict]:
        self._validate_params(query, top_k, mode, filters, min_score)
        started = time.perf_counter()
        trace = trace_id or "-"
        filters = _normalize_public_filters(filters)
        filters = self._narrow_week_scope(query, filters)
        dated_filters = self._narrow_dated_scope(query, filters)
        focused_doc_id = None
        if len(filters.get("doc_ids") or []) > 1 and len(dated_filters.get("doc_ids") or []) == 1:
            focused_doc_id = dated_filters["doc_ids"][0]
        filters = dated_filters
        if not focused_doc_id:
            named_filters = self._narrow_named_scope(query, filters)
            if len(filters.get("doc_ids") or []) > 1 and len(named_filters.get("doc_ids") or []) == 1:
                focused_doc_id = named_filters["doc_ids"][0]
            filters = named_filters

        try:
            count = self._candidate_count(top_k)
            raw_results = self._search_internal(query.strip(), count, mode, filters)
            if focused_doc_id:
                raw_results = self._focus_scoped_section(query, focused_doc_id, raw_results, count)
            audit_stage("routed_candidates", raw_results)
            results = self._normalize_results(raw_results, filters, float(min_score))
            results = self._complete_table_candidates(results, filters)
            results = self._rank_results(query, results, top_k)
        except Exception as exc:
            if getattr(exc, "source_access_failure", False):
                raise
            latency_ms = int((time.perf_counter() - started) * 1000)
            self._log(trace, mode, top_k, 0, latency_ms, [])
            self.logger.error(
                "[RETRIEVAL_ERROR] trace_id=%s mode=%s error=%s",
                trace,
                mode,
                exc,
            )
            if isinstance(exc, RetrievalParameterError):
                raise
            raise RetrievalError(f"retrieval_error: {exc}") from exc

        latency_ms = int((time.perf_counter() - started) * 1000)
        results = results[:top_k]
        results = self._with_context(results, filters)
        top_scores = [row["score"] for row in results[:5]]
        self._log(trace, mode, top_k, len(results), latency_ms, top_scores)
        return results

    @projection_scope()
    @observe_search
    def search_direct(self, query: str, top_k: int = 5, mode: str = "hybrid",
                      filters: Optional[Dict] = None, min_score: float = 0.0,
                      trace_id: Optional[str] = None) -> List[Dict]:
        """One original-query search, without title/date routing or section expansion."""
        self._validate_params(query, top_k, mode, filters, min_score)
        filters = _normalize_public_filters(filters)
        started = time.perf_counter()
        try:
            count = self._candidate_count(top_k)
            raw = self._search_internal(query, count, mode, filters)
            normalized = self._normalize_results(raw, filters, float(min_score))
            rows = self._rank_results(query, self._complete_table_candidates(normalized, filters), top_k)
            rows = self._with_context(rows, filters)
        except Exception as exc:
            if getattr(exc, "source_access_failure", False):
                raise
            if isinstance(exc, RetrievalParameterError):
                raise
            self._log(trace_id or "-", mode, top_k, 0, int((time.perf_counter() - started) * 1000), [])
            raise RetrievalError("retrieval_error: direct search failed") from exc
        self._log(trace_id or "-", mode, top_k, len(rows), int((time.perf_counter() - started) * 1000),
                  [row["score"] for row in rows[:5]])
        return rows

    @staticmethod
    def _candidate_count(top_k):
        configured = os.getenv("RETRIEVAL_CANDIDATE_K")
        if configured is None:
            return candidate_count(top_k) if rerank_enabled() else top_k
        try:
            count = int(configured)
        except ValueError as exc:
            raise RetrievalParameterError("RETRIEVAL_CANDIDATE_K must be an integer from 1 to 100") from exc
        if not 1 <= count <= 100:
            raise RetrievalParameterError("RETRIEVAL_CANDIDATE_K must be an integer from 1 to 100")
        return max(top_k, count)

    @observe_stage("ranked_results")
    def _rank_results(self, query, rows, top_k):
        audit_stage("normalized_candidates", rows)
        if rerank_enabled():
            # A stale vector hit must not become an input to a semantic model
            # before it has matched a current authoritative source chunk.
            trusted = [row for row in rows if row.get('read_status') == 'original_excerpt_loaded']
            if len(trusted) != len(rows):
                self.logger.warning('RERANK_UNTRUSTED_HITS_EXCLUDED count=%d', len(rows)-len(trusted))
            rows = trusted
        policy = ranking_policy()
        rank_count = min(200, len(rows)) if policy == 'ensemble' else top_k
        if rerank_enabled() and len(rows) > candidate_count(top_k):
            ranked = rerank(query, rows, rank_count, pool_limit=len(rows))
        else:
            ranked = rerank(query, rows, rank_count)
        return select_ranked(ranked, top_k, policy=policy)

    def _complete_table_candidates(self, rows, filters):
        if not rerank_enabled():
            return rows
        # Row groups must compete on their own text. A title/header hit should
        # not hide a matching row that fell outside both channel cutoffs.
        tables = [row for row in rows if row.get('table_id')]
        seen = {_chunk_key(row) for row in rows}
        expanded = list(rows)
        for parent in self._with_context(tables, filters):
            for context in parent.get('context_chunks', []):
                key = _chunk_key(context)
                if context.get('table_id') == parent['table_id'] and key not in seen:
                    expanded.append(context)
                    seen.add(key)
        audit_stage('table_candidates', expanded)
        return expanded

    def _with_context(self, rows, filters):
        from retrieval.context import attach_context
        documents = {}
        def document_for(parent):
            doc_id = parent['doc_id']
            if doc_id not in documents:
                documents[doc_id] = self._load_document_meta(doc_id)
            return documents[doc_id]

        def lookup(parent, neighbor_id):
            doc_id = parent['doc_id']
            document = document_for(parent)
            for chunk in document.get('chunks') or []:
                if chunk.get('chunk_id') == neighbor_id:
                    raw = {'doc_id':doc_id, 'chunk_index':chunk['index'],
                           'chunk_text':chunk.get('text') or '', 'score':parent['score']}
                    normalized = self._normalize_results([raw], filters, 0)
                    return normalized[0] if normalized else None
            return None

        def related_ids(parent):
            # A small table is an evidence unit even when ingestion split it
            # into several row groups. Only follow an explicit current table ID;
            # never infer relationships across documents or unnamed sections.
            table_id = parent.get('table_id')
            if not table_id:
                return []
            chunks = [chunk for chunk in document_for(parent).get('chunks') or []
                      if chunk.get('table_id') == table_id and chunk.get('chunk_id')]
            chunks.sort(key=lambda chunk: (abs(int(chunk['index']) - parent['chunk_index']), int(chunk['index'])))
            return [chunk['chunk_id'] for chunk in chunks[:20]]

        return attach_context(rows, lookup, related_ids=related_ids)

    def _focus_scoped_section(self, query: str, doc_id: str, raw: List[Dict], top_k: int) -> List[Dict]:
        """Keep the relevant section together after selecting one authorized page."""
        document = self._load_document_meta(doc_id)
        chunks = document.get("chunks") or []
        sections: Dict[str, List[Dict]] = {}
        for chunk in chunks:
            if not isinstance(chunk, dict):
                continue
            path = chunk.get("section_path") or []
            if not isinstance(path, list) or not path:
                continue
            heading = str(path[-1]).strip()
            if not heading or heading == document.get("title"):
                continue
            sections.setdefault(heading, []).append(chunk)
        query_words = set(re.findall(r"[a-z]{3,}", query.casefold()))
        title_text = str(document.get("title") or "").casefold()
        title_words = set(re.findall(r"[a-z]{3,}", title_text))
        rules=resource('retrieval.rules',RETRIEVAL_RULES,'dictionary')
        words=rules.get('scope_stop_words')
        if not isinstance(words,list) or not all(isinstance(word,str) for word in words):raise ValueError('invalid_retrieval_rules')
        stopwords = set(words)
        meaningful_words = query_words - title_words - stopwords
        ordered_words = re.findall(r"[a-z]{3,}", query.casefold())
        query_bigrams = {
            " ".join(pair) for pair in zip(ordered_words, ordered_words[1:])
            if pair[0] not in stopwords and pair[1] not in stopwords
        }
        best: List[Dict] = []
        best_score = 0
        for heading, group in sections.items():
            section_text = " ".join(str(item.get("text") or "") for item in group).casefold()
            heading_text = heading.casefold()
            heading_matches = query_words & set(re.findall(r"[a-z]{3,}", heading_text))
            score = 4 * len(heading_matches - title_words) + len(heading_matches & title_words)
            score += 2 * len(meaningful_words & set(re.findall(r"[a-z]{3,}", section_text)))
            score += sum(
                (4 if phrase in title_text else 20)
                for phrase in query_bigrams
                if phrase in heading_text or phrase in section_text
            )
            if score > best_score:
                best_score, best = score, group
        if best_score < 6:
            return raw
        focused = []
        for position, chunk in enumerate(best[:top_k]):
            focused.append({
                "doc_id": doc_id,
                "chunk_index": chunk.get("index"),
                "chunk_text": chunk.get("text", ""),
                "title": document.get("title", ""),
                "source_url": document.get("source_url", ""),
                "score": 1.0 - position * 0.001,
            })
        selected = {(str(row.get("doc_id")), row.get("chunk_index")) for row in focused}
        return (focused + [row for row in raw if (str(row.get("doc_id")), row.get("chunk_index")) not in selected])[:top_k]

    def _narrow_named_scope(self, query: str, filters: Dict) -> Dict:
        """Match a full document title only within the caller's authorized allowlist."""
        allowed = filters.get("doc_ids") or []
        if len(allowed) < 2:
            return filters
        from tool_layer.document_matching import named_document_ids
        matching = named_document_ids(query, [{"doc_id": i, "title": self._load_document_meta(i).get("title", "")} for i in allowed])
        return {**filters, "doc_ids": matching} if matching else filters

    def _narrow_week_scope(self, query: str, filters: Dict) -> Dict:
        """Resolve a single named sprint inside an explicit document allowlist."""
        weeks = set(re.findall(r"(?<!\w)W\d{2}(?!\w)", query, re.IGNORECASE))
        allowed = filters.get("doc_ids") or []
        if len(weeks) != 1 or len(allowed) < 2:
            return filters
        week = next(iter(weeks)).casefold()
        matching = [doc_id for doc_id in allowed if week in str(self._load_document_meta(doc_id).get("title", "")).casefold()]
        return {**filters, "doc_ids": matching} if matching else filters

    def _narrow_dated_scope(self, query: str, filters: Dict) -> Dict:
        """Resolve a dated comparison target within its authorized documents."""
        dates = {(int(y), int(m), int(d)) for y, m, d in re.findall(
            r"(?<!\d)(\d{4})[-_/ +](\d{1,2})[-_/ +](\d{1,2})(?!\d)", query
        )}
        months = {name: i for i, name in enumerate(
            ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"), 1
        )}
        for name, day, year in re.findall(
            r"\b(" + "|".join(months) + r")\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b", query, re.IGNORECASE
        ):
            dates.add((int(year or 0), months[name.casefold()], int(day)))
        allowed = filters.get("doc_ids") or []
        if len(dates) != 1 or len(allowed) < 2:
            return filters
        year, month, day = next(iter(dates))
        matching = []
        for doc_id in allowed:
            title = str(self._load_document_meta(doc_id).get("title", ""))
            title_dates = re.findall(r"(?<!\d)(\d{4})[-_/ +](\d{1,2})[-_/ +](\d{1,2})(?!\d)", title)
            if any(int(m) == month and int(d) == day and (not year or int(y) == year) for y, m, d in title_dates):
                matching.append(doc_id)
        return {**filters, "doc_ids": matching} if matching else filters

    @staticmethod
    def _validate_rrf_k(value: Any, *, exc_type: type[Exception], message: str) -> int:
        if type(value) is not int or not 1 <= value <= 200:
            raise exc_type(message)
        return value

    @staticmethod
    def _validate_weight(value: Any, *, exc_type: type[Exception], message: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise exc_type(message)
        try:
            numeric = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise exc_type(message) from exc
        if not math.isfinite(numeric) or not 0.1 <= numeric <= 10.0:
            raise exc_type(message)
        return numeric

    @classmethod
    def _parse_env_rrf_k(cls, name: str, default: int) -> int:
        raw = os.getenv(name)
        if raw is None:
            return default
        stripped = raw.strip()
        message = f"{name} must be an integer from 1 to 200"
        if not re.fullmatch(r"[+-]?\d+", stripped):
            raise RetrievalParameterError(message)
        try:
            parsed = int(stripped)
        except ValueError as exc:
            raise RetrievalParameterError(message) from exc
        return cls._validate_rrf_k(parsed, exc_type=RetrievalParameterError, message=message)

    @classmethod
    def _parse_env_weight(cls, name: str, default: float) -> float:
        raw = os.getenv(name)
        if raw is None:
            return default
        stripped = raw.strip()
        message = f"{name} must be a number from 0.1 to 10.0"
        if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", stripped):
            raise RetrievalParameterError(message)
        try:
            weight = float(stripped)
        except (ValueError, OverflowError) as exc:
            raise RetrievalParameterError(message) from exc
        return cls._validate_weight(weight, exc_type=RetrievalParameterError, message=message)

    def _resolve_fusion_config(self) -> Dict[str, Any]:
        active = _ACTIVE_FUSION_CONFIG.get()
        if active is not None:
            return active
        constants = resource('retrieval.constants', RETRIEVAL_CONSTANTS, 'constants')
        if not isinstance(constants, dict):
            raise ValueError('invalid_retrieval_constants')
        cjk_w = self._validate_weight(
            constants.get('cjk_bm25_weight'),
            exc_type=ValueError,
            message='invalid_retrieval_constants',
        )
        default_w = self._validate_weight(
            constants.get('default_bm25_weight'),
            exc_type=ValueError,
            message='invalid_retrieval_constants',
        )
        db_rrf_k = self._validate_rrf_k(
            constants['rrf_k'] if 'rrf_k' in constants else _DEFAULT_RRF_K,
            exc_type=ValueError,
            message='invalid_retrieval_constants',
        )
        base_rrf_k = self._explicit_rrf_k if self._explicit_rrf_k is not None else db_rrf_k
        effective_rrf_k = self._parse_env_rrf_k("RETRIEVAL_RRF_K", base_rrf_k)

        return {
            'rrf_k': effective_rrf_k,
            'cjk_bm25_weight': self._parse_env_weight("RETRIEVAL_CJK_BM25_WEIGHT", cjk_w),
            'default_bm25_weight': self._parse_env_weight("RETRIEVAL_DEFAULT_BM25_WEIGHT", default_w),
        }

    def _search_internal(self, query: str, top_k: int, mode: str, filters: Dict) -> List[Dict]:
        fusion_meta: Dict[str, Any] = {}
        active_fusion: Optional[Dict[str, Any]] = None
        if mode == "hybrid" and self.backend is None and not self._has_empty_doc_id_allowlist(filters):
            active_fusion = self._resolve_fusion_config()
            fusion_meta["rrf_k"] = active_fusion["rrf_k"]
            fusion_meta["lexical_weight"] = (
                active_fusion["cjk_bm25_weight"] if re.search(r"[\u3400-\u9fff]", query) else active_fusion["default_bm25_weight"]
            )
        audit_token = _FUSION_AUDIT_META.set(fusion_meta)
        fusion_token = _ACTIVE_FUSION_CONFIG.set(active_fusion)
        try:
            identity=self._cache_identity(query,top_k,mode,filters) if cache_enabled('rag') else None
            if identity is None:
                rows = self._search_uncached(query,top_k,mode,filters)
                audit_stage("candidate_cache", rows, cache_hit=False)
            else:
                # Cache raw candidates, never permission decisions or released answers.
                # Normalization, current-source matching, reranking and AccessGuard
                # capture still execute after every cache hit.
                loaded = []
                def load_candidates():
                    loaded.append(True)
                    return self._search_uncached(query,top_k,mode,filters)
                rows = get_or_load('rag',identity,load_candidates,
                    cache_when=lambda rows:isinstance(rows,list) and bool(rows))
                audit_stage("candidate_cache", rows, cache_hit=not bool(loaded))
            audit_stage("fused_candidates", rows, **fusion_meta)
            return rows
        finally:
            _ACTIVE_FUSION_CONFIG.reset(fusion_token)
            _FUSION_AUDIT_META.reset(audit_token)

    def _cache_identity(self,query,top_k,mode,filters):
        actor=current_actor()
        ids=filters.get('doc_ids',filters.get('doc_id'))
        if isinstance(ids,str):ids=[ids]
        if not actor or not isinstance(ids,list) or not ids or len(ids)>5000:return None
        if self.backend is not None and not getattr(self.backend,'cache_identity',None):return None
        stamps=[]
        for doc_id in sorted(set(ids)):
            if not isinstance(doc_id,str) or any(char in doc_id for char in ('/', '\\', ':')) or doc_id in {'.','..'}:return None
            stamps.append([doc_id,file_stamp(self.documents_dir/f'{doc_id}.json')])
        config={name:os.getenv(name,'') for name in ('MILVUS_HOST','MILVUS_PORT','MILVUS_COLLECTION','LOCAL_EMBEDDING_MODEL_PATH','LOCAL_EMBEDDING_MODEL_NAME','LOCAL_EMBEDDING_MODEL_DIM','EMBEDDING_PROVIDER','EMBEDDING_MODEL','EMBEDDING_DIM','EMBEDDING_DIMENSION','OPENAI_BASE_URL','LLM_API_BASE','RERANK_ENABLED','RERANK_CANDIDATE_K','RETRIEVAL_CANDIDATE_K','RETRIEVAL_RRF_K','RETRIEVAL_CJK_BM25_WEIGHT','RETRIEVAL_DEFAULT_BM25_WEIGHT','RAG_CACHE_INDEX_VERSION','VECTOR_STORE_BACKEND','SQLITE_VECTOR_PATH','ONNX_EMBEDDING_MODEL_PATH')}
        if os.getenv('VECTOR_STORE_BACKEND') == 'sqlite_vec':
            config['sqlite_index_stamp'] = file_stamp(Path(os.environ['SQLITE_VECTOR_PATH']))
        fusion = self._resolve_fusion_config() if (mode == 'hybrid' and self.backend is None) else None
        return {'candidate_policy':'channel_union_v2_no_entity_rule','actor':actor,'query':query,'top_k':top_k,'mode':mode,'filters':filters,'rrf_k':fusion['rrf_k'] if fusion else self.rrf_k,
                'catalog':str(self.documents_dir.resolve()),'documents':stamps,'config':config,
                'bm25':[str(self.bm25_path.resolve()),file_stamp(self.bm25_path)],
                'ranking_constants':fusion if fusion is not None else (resource('retrieval.constants',RETRIEVAL_CONSTANTS,'constants') if mode=='hybrid' else None),
                'backend':getattr(self.backend,'cache_identity','milvus-bm25')}

    def _search_uncached(self, query: str, top_k: int, mode: str, filters: Dict) -> List[Dict]:
        # 空白名单短路：doc_ids 显式为空列表表示用户无可访问文件，直接返回空结果。
        if self._has_empty_doc_id_allowlist(filters):
            return []

        if self.backend is not None:
            return self.backend.search(query, top_k=top_k, mode=mode, filters=filters)

        candidate_limit = candidate_count(top_k) if rerank_enabled() else max(top_k * 5, 20)
        if mode == "vector":
            return self._vector_search(query, candidate_limit, filters)[:top_k]
        if mode == "bm25":
            return [
                {k: v for k, v in row.items() if k not in {"raw_bm25_score", "_bm25_matched"}}
                for row in self._bm25_search(query, candidate_limit, filters)[:top_k]
            ]

        fusion = self._resolve_fusion_config()
        lexical_weight = float(
            fusion['cjk_bm25_weight'] if re.search(r"[\u3400-\u9fff]", query) else fusion['default_bm25_weight']
        )

        vector_rows = []
        try:
            vector_rows = self._vector_search(query, candidate_limit, filters)
        except Exception as e:
            skip_write()  # Do not keep a degraded fallback after recovery.
            self.logger.warning(f"Vector search failed, falling back to BM25: {e}")

        bm25_rows = self._bm25_search(query, candidate_limit, filters, only_matched=True)
        # Filter unmatched BM25 padding BEFORE RRF while retaining real lexical
        # hits (including non-positive BM25 scores when query terms are common).
        matched_bm25_rows = []
        matched_raw_scores = []
        for row in bm25_rows:
            if row.get("_bm25_matched"):
                clean_row = {
                    k: v for k, v in row.items()
                    if k not in {"raw_bm25_score", "_bm25_matched"}
                }
                matched_bm25_rows.append(clean_row)
                matched_raw_scores.append(_safe_float(row.get("raw_bm25_score", row.get("bm25_score", 0.0))))
        if matched_bm25_rows and len(matched_bm25_rows) != len(bm25_rows):
            norm_bm25 = _normalize_scores(matched_raw_scores)
            for row, score in zip(matched_bm25_rows, norm_bm25):
                row["score"] = score
                row["bm25_score"] = score

        audit_meta = _FUSION_AUDIT_META.get()
        if audit_meta is not None:
            audit_meta["rrf_k"] = fusion["rrf_k"]
            audit_meta["lexical_weight"] = lexical_weight
            audit_meta["bm25_matched_count"] = len(matched_bm25_rows)

        if not vector_rows:
            return matched_bm25_rows[:top_k]
        if not matched_bm25_rows:
            return vector_rows[:top_k]
        # Preserve each channel's candidates until reranking. RRF still defines
        # the input/fallback order, but must not eliminate a unique channel hit.
        pool_size = len(vector_rows) + len(matched_bm25_rows) if rerank_enabled() else top_k
        return _hybrid_search(vector_rows, matched_bm25_rows, pool_size, fusion["rrf_k"], lexical_weight)

    @staticmethod
    def _has_empty_doc_id_allowlist(filters: Dict) -> bool:
        """判断 filters 是否携带显式空白名单（doc_ids 为空列表）。"""
        if not filters:
            return False
        for key in ("doc_ids", "doc_id"):
            if key in filters:
                value = filters[key]
                return isinstance(value, (list, tuple, set)) and len(value) == 0
        return False

    @observe_stage("vector_candidates")
    def _vector_search(self, query: str, top_k: int, filters: Dict) -> List[Dict]:
        from pipeline.indexing.embedder import embed_texts

        query_vector = embed_texts([query])[0]

        try:
            hits = self.milvus_store.search_similar(
                query_vector=query_vector,
                top_k=top_k,
                filters=filters,
            )
        except Exception as e:
            raise RetrievalError(f"milvus_search_failed: {e}") from e

        rows = []
        for hit in hits:
            entity = hit.entity
            row = {
                "doc_id": entity.get("doc_id"),
                "chunk_index": entity.get("chunk_index"),
                "chunk_text": entity.get("chunk_text") or entity.get("text") or "",
                "score": hit.distance,
                "vector_score": hit.distance,
                "bm25_score": 0.0,
                "title": entity.get("title") or "",
                "space": entity.get("space") or "",
                "doc_type": entity.get("doc_type") or "",
                "source_url": entity.get("source_url") or "",
                **{field: entity.get(field) for field in _PROVENANCE_RESULT_FIELDS},
            }
            row["page_regions"] = _page_regions_from_provenance(
                row.get("page_number"),
                row.get("bbox_json"),
                row.get("metadata_json"),
            )
            if not _matches_filters(row, filters):
                continue
            if re.fullmatch(r"(?:表格|Table)[:：]\s*[^\n]+", str(row['chunk_text']).strip(), re.I):
                continue
            rows.append(row)

        scores = _normalize_scores([row["vector_score"] for row in rows])
        for row, score in zip(rows, scores):
            row["score"] = score
            row["vector_score"] = score

        return rows

    @observe_stage("bm25_candidates")
    def _bm25_search(self, query: str, top_k: int, filters: Dict, *, only_matched: bool = False) -> List[Dict]:
        try:
            search_matched = getattr(self.bm25_index, "search_matched", None) if only_matched else None
            if callable(search_matched):
                hits = search_matched(query, top_k=top_k, filters=filters)
                from_matched = True
            else:
                hits = self.bm25_index.search(query, top_k=top_k, filters=filters)
                from_matched = False
        except Exception as e:
            raise RetrievalError(f"bm25_search_failed: {e}") from e

        rows = []
        for hit in hits:
            doc_id = hit.get("doc_id")
            chunk_index = hit.get("chunk_index")
            raw_score = _safe_float(hit.get("score", 0.0))
            lexical_match = True if from_matched else (
                bool(hit["lexical_match"]) if "lexical_match" in hit else (raw_score > 0.0)
            )
            row = {
                "doc_id": doc_id,
                "chunk_index": chunk_index,
                "chunk_text": hit.get("chunk_text", hit.get("text")),
                "score": raw_score,
                "vector_score": 0.0,
                "bm25_score": raw_score,
                "raw_bm25_score": raw_score,
                "_bm25_matched": lexical_match,
            }

            doc_meta = self._load_document_meta(str(doc_id))
            if not _matches_filters(row, filters, doc_meta):
                continue
            if re.fullmatch(r"(?:表格|Table)[:：]\s*[^\n]+", str(row['chunk_text']).strip(), re.I):
                continue
            rows.append(row)

        bm25_scores = _normalize_scores([row["bm25_score"] for row in rows])
        for row, score in zip(rows, bm25_scores):
            row["score"] = score
            row["bm25_score"] = score

        return rows

    def _validate_params(
        self,
        query: str,
        top_k: int,
        mode: str,
        filters: Optional[Dict],
        min_score: float,
    ) -> None:
        if type(query) is not str or not query.strip():
            raise RetrievalParameterError(
                "invalid_query: query must be a non-empty string"
            )

        if type(top_k) is not int or not 1 <= top_k <= 20:
            raise RetrievalParameterError("invalid_top_k: top_k must be an integer from 1 to 20")

        if type(mode) is not str or mode not in self.VALID_MODES:
            allowed = ", ".join(sorted(self.VALID_MODES))
            raise RetrievalParameterError(f"invalid_mode: mode must be one of {allowed}")

        _normalize_public_filters(filters)

        try:
            float(min_score)
        except (TypeError, ValueError) as exc:
            raise RetrievalParameterError("invalid_min_score: min_score must be numeric") from exc

    def _normalize_results(self, raw_results: List[Dict], filters: Dict, min_score: float) -> List[Dict]:
        if not raw_results:
            return []

        scores = _normalize_scores([item.get("score", 0.0) for item in raw_results])
        normalized: List[Dict] = []

        for item, score in zip(raw_results, scores):
            doc_id = item.get("doc_id")
            chunk_index = item.get("chunk_index")
            chunk_text = item.get("chunk_text", item.get("text", ""))

            if doc_id is None or chunk_index is None:
                raise RetrievalError("retrieval_error: result missing doc_id or chunk_index")

            doc_id = str(doc_id)
            chunk_index = int(chunk_index)

            doc_meta = self._load_document_meta(doc_id)
            if doc_meta.get("active_version", True) is not True:
                continue
            if not _matches_filters(item, filters, doc_meta):
                continue

            if float(score) < min_score:
                continue

            title = item.get("title") or doc_meta.get("title") or doc_id
            source_url = item.get("source_url") or doc_meta.get("source_url") or ""
            provenance = self._read_provenance(doc_meta, chunk_index, str(chunk_text))

            normalized.append(
                {
                    **source_metadata(doc_meta),
                    **provenance,
                    "doc_id": doc_id,
                    "chunk_id": provenance.get("locator", {}).get("chunk_id") if provenance.get("locator") else item.get("chunk_id") or f"{doc_id}::chunk_{chunk_index}",
                    "chunk_index": chunk_index,
                    "chunk_text": str(chunk_text),
                    "title": str(title),
                    "score": float(score),
                    "vector_score": _safe_float(item.get("vector_score")),
                    "bm25_score": _safe_float(item.get("bm25_score")),
                    "source_url": str(source_url),
                }
            )

        normalized.sort(key=lambda row: row["score"], reverse=True)
        return normalized

    @staticmethod
    def _read_provenance(document: Dict, chunk_index: int, text: str) -> Dict:
        for chunk in document.get("chunks") or []:
            if not isinstance(chunk, dict):
                continue
            try:
                matches_index = int(chunk.get("index", -1)) == chunk_index
            except (TypeError, ValueError):
                continue
            if matches_index and str(chunk.get("text") or chunk.get("chunk_text") or "") == text:
                # Geometry comes from the current authoritative projection,
                # after the hit's exact text has matched, never from stale vectors.
                metadata = chunk.get("metadata")
                metadata = dict(metadata) if isinstance(metadata, dict) else {}
                metadata.update({
                    "source": chunk.get("source"),
                    "source_pages": chunk.get("source_pages", []),
                    "section_path": chunk.get("section_path", []),
                    "index_text": chunk.get("index_text") or text,
                    "page_regions": chunk.get("page_regions", []),
                })
                bbox = _bbox_list(chunk.get("bbox"))
                return {
                    **chunk_metadata(document, chunk),
                    "chunk_type": chunk.get("chunk_type", "text"),
                    "block_id": chunk.get("block_id", ""),
                    "table_id": chunk.get("table_id", ""),
                    "page_number": chunk.get("page_number"),
                    "page_regions": _page_regions_from_provenance(
                        chunk.get("page_number"),
                        json.dumps(bbox) if bbox else "",
                        json.dumps(metadata),
                    ),
                    "source_pages": chunk.get("source_pages", []),
                }
        return {"read_status": "retrieval_hit", "evidence_ref": None, "locator": None}

    def _load_document_meta(self, doc_id: str) -> Dict:
        if not doc_id or doc_id in {".", ".."} or any(char in doc_id for char in ("/", "\\", ":")):
            return {}
        path = self.documents_dir / f"{doc_id}.json"
        if not path.exists():
            return {}

        try:
            data = load_projection(path)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _log(
        self,
        trace_id: str,
        mode: str,
        top_k: int,
        results: int,
        latency_ms: int,
        top_scores: List[float],
    ) -> None:
        score_text = ",".join(f"{score:.4f}" for score in top_scores)
        self.logger.info(
            "[RETRIEVAL] trace_id=%s mode=%s top_k=%s results=%s latency=%sms top_scores=%s",
            trace_id,
            mode,
            top_k,
            results,
            latency_ms,
            score_text,
        )
