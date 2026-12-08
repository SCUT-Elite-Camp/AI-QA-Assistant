import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from tool_layer import RetrievalError, RetrievalParameterError, SearchTool


class FakeBackend:
    def __init__(self):
        self.calls = []

    def search(self, query, top_k, mode, filters=None):
        self.calls.append({"query": query, "top_k": top_k, "mode": mode, "filters": filters})
        return [
            {
                "doc_id": "doc_001",
                "chunk_index": 0,
                "text": "first chunk",
                "score": 3.0,
                "vector_score": 0.9,
                "bm25_score": 0.4,
            },
            {
                "doc_id": "doc_002",
                "chunk_index": 2,
                "chunk_text": "second chunk",
                "chunk_id": "custom_chunk",
                "title": "Inline title",
                "score": 1.0,
                "vector_score": 0.3,
                "bm25_score": 0.8,
                "source_url": "https://example.test/doc",
            },
        ]


class SearchToolTest(unittest.TestCase):
    def test_direct_search_preserves_query_scope_and_does_not_expand_sections(self):
        backend = FakeBackend()
        tool = SearchTool(backend=backend)
        question = "  Compare all tasks in Meeting 2026/05/18 and last week  "
        filters = {"doc_ids": ["doc_001", "doc_002"]}
        with patch.object(tool, "_narrow_week_scope", side_effect=AssertionError("scope changed")), \
             patch.object(tool, "_narrow_dated_scope", side_effect=AssertionError("scope changed")), \
             patch.object(tool, "_narrow_named_scope", side_effect=AssertionError("scope changed")), \
             patch.object(tool, "_focus_scoped_section", side_effect=AssertionError("extra context")):
            rows = tool.search_direct(question, top_k=2, filters=filters)
        self.assertEqual(backend.calls, [{"query": question, "top_k": 2, "mode": "hybrid", "filters": filters}])
        self.assertEqual([row["chunk_index"] for row in rows], [0, 2])

    def test_named_authorized_page_expands_relevant_section(self):
        class OpeningOnlyBackend:
            def search(self, query, top_k, mode, filters=None):
                return [{"doc_id": "access", "chunk_index": 0, "text": "Purpose", "score": 0.5}]

        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            (docs / "access.json").write_text(json.dumps({
                "doc_id": "access", "title": "Source Access and Citation System", "active_version": True,
                "chunks": [
                    {"index": 0, "text": "Purpose: access and citation remain bound", "section_path": ["Purpose"]},
                    {"index": 1, "text": "Local permission and native permission intersect", "section_path": ["Design"]},
                    {"index": 2, "text": "Retrieval and generation recheck permissions", "section_path": ["Design"]},
                    {"index": 3, "text": "History and Reader check version and hash", "section_path": ["Design"]},
                    {"index": 4, "text": "Inputs and Outputs include current source state", "section_path": ["Inputs and Outputs"]},
                ],
            }), encoding="utf-8")
            (docs / "other.json").write_text(json.dumps({"title": "03 Technical Design"}), encoding="utf-8")
            tool = SearchTool(backend=OpeningOnlyBackend(), documents_dir=str(docs))
            rows = tool.search(
                "How does Source Access and Citation System check permissions for retrieval, generation, history and Reader?",
                filters={"doc_ids": ["access", "other"]},
            )
        self.assertEqual([row["chunk_index"] for row in rows[:3]], [1, 2, 3])

    def test_dated_page_keeps_matching_section_evidence_together(self):
        class TitleOnlyBackend:
            def search(self, query, top_k, mode, filters=None):
                return [{"doc_id": "meeting", "chunk_index": 0, "text": "Meeting 2026/05/18", "score": 0.5}]

        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            (docs / "meeting.json").write_text(json.dumps({
                "doc_id": "meeting", "title": "Meeting 2026/05/18 - Plan Sharing", "active_version": True,
                "chunks": [
                    {"index": 0, "text": "Meeting 2026/05/18", "section_path": ["Meeting 2026/05/18 - Plan Sharing"]},
                    {"index": 1, "text": "Mu proposed memory", "section_path": ["Plan Sharing"]},
                    {"index": 2, "text": "Song proposed RAG", "section_path": ["Plan Sharing"]},
                    {"index": 3, "text": "Action Items: first", "section_path": ["Discussion Summary"]},
                    {"index": 4, "text": "second action", "section_path": ["Discussion Summary"]},
                ],
            }), encoding="utf-8")
            (docs / "other.json").write_text(json.dumps({"title": "Meeting 2026/06/01"}), encoding="utf-8")
            tool = SearchTool(backend=TitleOnlyBackend(), documents_dir=str(docs))
            allowed = {"doc_ids": ["meeting", "other"]}
            proposal = tool.search("What did they propose in May 18 Plan Sharing?", filters=allowed)
            actions = tool.search("List all four action items from the May 18 Plan Sharing meeting", filters=allowed)
        self.assertEqual([row["chunk_index"] for row in proposal[:2]], [1, 2])
        self.assertEqual([row["chunk_index"] for row in actions[:2]], [3, 4])
        self.assertEqual(allowed, {"doc_ids": ["meeting", "other"]})


    def test_search_schema_does_not_advertise_automatic_navigation(self):
        self.assertNotIn("navigation_mode", SearchTool(backend=FakeBackend()).parameters["properties"])

    def test_search_schema_matches_top_k_and_mode_constraints(self):
        properties = SearchTool(backend=FakeBackend()).parameters["properties"]

        self.assertEqual(properties["top_k"]["minimum"], 1)
        self.assertEqual(properties["top_k"]["maximum"], 20)
        self.assertEqual(properties["mode"]["enum"], ["vector", "bm25", "hybrid"])
        self.assertIn(properties["mode"]["default"], properties["mode"]["enum"])

    def test_accepts_all_cp1_modes(self):
        backend = FakeBackend()
        tool = SearchTool(backend=backend)

        tool.search("query", mode="vector")
        tool.search("query", mode="bm25")
        tool.search("query", mode="hybrid")

        self.assertEqual([call["mode"] for call in backend.calls], ["vector", "bm25", "hybrid"])

    def test_invalid_modes_raise_stable_parameter_error_before_backend(self):
        backend = FakeBackend()
        tool = SearchTool(backend=backend)

        for mode in ("dense", True, 1, [], {}):
            with self.subTest(mode=mode):
                with self.assertRaises(RetrievalParameterError):
                    tool.search("query", mode=mode)

        self.assertEqual(backend.calls, [])

    def test_rejects_internal_chunk_filter_at_public_search_boundary(self):
        backend = FakeBackend()
        tool = SearchTool(backend=backend)

        for filters in (
            {"chunk_ids": ["chunk-1"]},
            {"space": "HR", "chunk_ids": ["chunk-1"]},
        ):
            with self.subTest(filters=filters):
                with self.assertRaisesRegex(RetrievalParameterError, "unsupported filter keys: chunk_ids"):
                    tool.search("query", filters=filters)

        self.assertEqual(backend.calls, [])

    def test_rejects_filter_shapes_outside_public_schema_before_backend(self):
        backend = FakeBackend()
        tool = SearchTool(backend=backend)

        invalid_filters = (
            {"doc_id": ["doc_001"]},
            {"doc_id": ("doc_001",)},
            {"doc_id": {"doc_001"}},
            {"doc_ids": "doc_001"},
            {"doc_ids": ("doc_001",)},
            {"doc_ids": {"doc_001"}},
        )
        for filters in invalid_filters:
            with self.subTest(filters=filters):
                with self.assertRaises(RetrievalParameterError):
                    tool.search("query", filters=filters)

        self.assertEqual(backend.calls, [])


    def test_returns_agent_contract_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs_dir = Path(tmp)
            (docs_dir / "doc_001.json").write_text(
                json.dumps({"title": "Title doc_001", "source_url": ""}, ensure_ascii=False),
                encoding="utf-8",
            )

            tool = SearchTool(backend=FakeBackend(), documents_dir=str(docs_dir))
            results = tool.search("query", top_k=2, trace_id="trace-test")

        self.assertEqual(results[0]["doc_id"], "doc_001")
        self.assertEqual(results[0]["chunk_id"], "doc_001::chunk_0")
        self.assertEqual(results[0]["chunk_text"], "first chunk")
        self.assertEqual(results[0]["title"], "Title doc_001")
        self.assertEqual(results[0]["source_url"], "")
        self.assertTrue(0.0 <= results[0]["score"] <= 1.0)
        self.assertEqual(results[0]["vector_score"], 0.9)
        self.assertEqual(results[0]["bm25_score"], 0.4)

        self.assertEqual(results[1]["chunk_id"], "custom_chunk")
        self.assertEqual(results[1]["title"], "Inline title")
        self.assertEqual(results[1]["source_url"], "https://example.test/doc")

    def test_empty_retrieval_returns_empty_list(self):
        class EmptyBackend:
            def search(self, *args, **kwargs):
                return []

        self.assertEqual(SearchTool(backend=EmptyBackend()).search("unknown"), [])

    def test_validates_parameters(self):
        tool = SearchTool(backend=FakeBackend())

        with self.assertRaises(RetrievalParameterError):
            tool.search("")
        with self.assertRaises(RetrievalParameterError):
            tool.search("query", top_k=0)
        with self.assertRaises(RetrievalParameterError):
            tool.search("query", mode="dense")
        with self.assertRaises(RetrievalParameterError):
            tool.search("query", filters={"unsupported": "value"})

    def test_rejects_non_string_query_before_backend(self):
        backend = FakeBackend()
        tool = SearchTool(backend=backend)

        for query in (None, 1, True, ["query"]):
            with self.subTest(query=query):
                with self.assertRaises(RetrievalParameterError):
                    tool.search(query)

        self.assertEqual(backend.calls, [])

    def test_top_k_rejects_bool_and_accepts_integer_boundaries(self):
        backend = FakeBackend()
        tool = SearchTool(backend=backend)

        with self.assertRaises(RetrievalParameterError):
            tool.search("query", top_k=True)

        tool.search("query", top_k=1)
        tool.search("query", top_k=20)

        self.assertEqual([call["top_k"] for call in backend.calls], [1, 20])

    def test_normalizes_filters_before_backend_call(self):
        backend = FakeBackend()
        tool = SearchTool(backend=backend)

        tool.search(
            "query",
            filters={"doc_id": " doc_001 ", "doc_type": "application/PDF"},
        )

        self.assertEqual(
            backend.calls[0]["filters"],
            {"doc_ids": ["doc_001"], "doc_type": "pdf"},
        )

    def test_public_doc_id_aliases_keep_intersection_semantics(self):
        backend = FakeBackend()
        tool = SearchTool(backend=backend)

        tool.search(
            "query",
            filters={"doc_id": "doc_001", "doc_ids": ["doc_001", "doc_002"]},
        )

        self.assertEqual(backend.calls[0]["filters"], {"doc_ids": ["doc_001"]})

    def test_empty_doc_allowlist_does_not_call_backend(self):
        backend = FakeBackend()
        tool = SearchTool(backend=backend)

        self.assertEqual(tool.search("query", filters={"doc_ids": []}), [])
        self.assertEqual(backend.calls, [])

    def test_vector_search_passes_all_filters_to_milvus(self):
        class FakeMilvus:
            def __init__(self):
                self.filters = None

            def search_similar(self, query_vector, top_k, filters):
                self.filters = filters
                return []

        tool = SearchTool()
        milvus = FakeMilvus()
        tool._milvus_store = milvus

        from unittest.mock import patch

        with patch("pipeline.indexing.embedder.embed_texts", return_value=[[0.1, 0.2]]):
            tool.search("query", mode="vector", filters={"space": "HR"})

        self.assertEqual(milvus.filters, {"space": "HR"})

    def test_wraps_backend_failures(self):
        class BrokenBackend:
            def search(self, *args, **kwargs):
                raise RuntimeError("backend down")

        with self.assertRaises(RetrievalError):
            SearchTool(backend=BrokenBackend()).search("query")

    def test_logs_trace_mode_latency_result_count_and_top_scores(self):
        tool = SearchTool(backend=FakeBackend())

        with self.assertLogs("tool_layer.search_tool", level="INFO") as logs:
            tool.search("query", top_k=2, mode="hybrid", trace_id="trace-log")

        line = "\n".join(logs.output)
        self.assertIn("trace_id=trace-log", line)
        self.assertIn("mode=hybrid", line)
        self.assertIn("results=2", line)
        self.assertIn("latency=", line)
        self.assertIn("top_scores=1.0000,0.0000", line)

    def test_min_score_filters_normalized_results(self):
        tool = SearchTool(backend=FakeBackend())
        results = tool.search("query", min_score=0.5)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["doc_id"], "doc_001")

    def test_chinese_hybrid_preserves_top_vector_hit_against_bm25(self):
        """[Language/Unicode capability regression test — Issue #76]"""
        class FakeBM25:
            def __init__(self, hits):
                self.hits = hits

            def search(self, query, top_k=10, filters=None):
                return self.hits[:top_k]

        with tempfile.TemporaryDirectory() as tmp:
            docs_dir = Path(tmp)
            vector_rows = []
            bm25_hits = []
            for i in range(1, 22):
                vid = f"vec_{i:02d}"
                bid = f"bm25_{i:02d}"
                (docs_dir / f"{vid}.json").write_text(json.dumps({"title": vid, "active_version": True}), encoding="utf-8")
                (docs_dir / f"{bid}.json").write_text(json.dumps({"title": bid, "active_version": True}), encoding="utf-8")
                vscore = 1.0 - (i - 1) * 0.04
                vector_rows.append({
                    "doc_id": vid, "chunk_index": 0, "chunk_text": f"vector hit {i}",
                    "score": vscore, "vector_score": vscore, "bm25_score": 0.0,
                })
                bm25_hits.append({
                    "doc_id": bid, "chunk_index": 0, "chunk_text": f"bm25 hit {i}",
                    "score": 10.0 - (i - 1) * 0.2,
                })

            tool = SearchTool(documents_dir=str(docs_dir))
            tool._bm25_index = FakeBM25(bm25_hits)
            with patch.object(tool, "_vector_search", return_value=vector_rows), \
                 patch.dict("os.environ", {"RERANK_ENABLED": "false"}, clear=False):
                results = tool.search_direct("混合检索是谁实现的？", top_k=20, mode="hybrid")

        doc_ids = [row["doc_id"] for row in results]
        self.assertEqual(results[0]["doc_id"], "vec_01")
        self.assertIn("vec_01", doc_ids[:5])
        self.assertIn("vec_10", doc_ids)
        self.assertTrue(all("raw_bm25_score" not in row for row in results))

    def test_hybrid_filters_zero_bm25_padding_but_keeps_lowest_positive_hit(self):
        """[Language/Unicode capability regression test — Issue #76]"""
        with tempfile.TemporaryDirectory() as tmp:
            docs_dir = Path(tmp)
            vector_rows = []
            for i in range(1, 21):
                vid = f"vec_{i:02d}"
                (docs_dir / f"{vid}.json").write_text(json.dumps({"title": vid, "active_version": True}), encoding="utf-8")
                score = 1.0 - (i - 1) * 0.04
                vector_rows.append({
                    "doc_id": vid, "chunk_index": 0, "chunk_text": f"vector hit {i}",
                    "score": score, "vector_score": score, "bm25_score": 0.0,
                })

            bm25_hits = []
            for i in range(1, 23):
                bid = f"bm_{i:02d}"
                (docs_dir / f"{bid}.json").write_text(json.dumps({"title": bid, "active_version": True}), encoding="utf-8")
                bm25_hits.append({
                    "doc_id": bid, "chunk_index": 0, "chunk_text": f"bm hit {i}",
                    "score": (10.0 - i) if i <= 2 else 0.0,
                })

            class FakeBM25:
                def __init__(self, hits):
                    self.hits = hits
                def search(self, query, top_k=10, filters=None):
                    return self.hits[:top_k]

            tool = SearchTool(documents_dir=str(docs_dir))
            tool._bm25_index = FakeBM25(bm25_hits)
            with patch.object(tool, "_vector_search", return_value=vector_rows), \
                 patch.dict("os.environ", {"RERANK_ENABLED": "false"}, clear=False):
                partial_results = tool.search_direct("第一季度 Fast 模式", top_k=20, mode="hybrid")

            partial_ids = [row["doc_id"] for row in partial_results]
            self.assertIn("bm_01", partial_ids)
            self.assertIn("bm_02", partial_ids)
            self.assertNotIn("bm_03", partial_ids)
            self.assertTrue(all("raw_bm25_score" not in row for row in partial_results))

            # Pure Chinese query: 100% zero-score BM25 must fall back cleanly to vector order
            zero_hits = [
                {"doc_id": f"bm_{i:02d}", "chunk_index": 0, "chunk_text": f"zero {i}", "score": 0.0}
                for i in range(1, 21)
            ]
            tool._bm25_index = FakeBM25(zero_hits)
            with patch.object(tool, "_vector_search", return_value=vector_rows), \
                 patch.dict("os.environ", {"RERANK_ENABLED": "false"}, clear=False):
                pure_zh_results = tool.search_direct("第一季度现金流是多少？", top_k=5, mode="hybrid")
            self.assertEqual([r["doc_id"] for r in pure_zh_results], [f"vec_{i:02d}" for i in range(1, 6)])

            # 20 strictly positive BM25 hits: lowest positive score normalizes to 0.0 yet MUST be kept
            pos_hits = [
                {"doc_id": f"bm_{i:02d}", "chunk_index": 0, "chunk_text": f"pos {i}", "score": float(21 - i)}
                for i in range(1, 21)
            ]
            tool._bm25_index = FakeBM25(pos_hits)
            with patch.object(tool, "_vector_search", return_value=[]), \
                 patch.dict("os.environ", {"RERANK_ENABLED": "false"}, clear=False):
                pos_results = tool.search_direct("all positive query", top_k=20, mode="hybrid")
            self.assertEqual(len(pos_results), 20)
            self.assertEqual(pos_results[-1]["doc_id"], "bm_20")

    def test_fusion_env_overrides_validation_cache_behavior_and_audit(self):
        """[Language/Unicode capability regression test — Issue #76]"""
        from rank_bm25 import BM25Okapi
        from retrieval.bm25_index import BM25Index
        from data_persistence import content_cache as cache

        class MemoryRedis:
            def __init__(self):
                self.data = {}
                self.ttl = {}

            def get(self, key):
                return self.data.get(key)

            def set(self, key, value, ex=None, px=None, nx=False):
                if nx and self.get(key) is not None:
                    return False
                self.data[key] = value
                return True

            def delete(self, key):
                self.data.pop(key, None)

            def eval(self, script, count, key, owner):
                if self.get(key) == owner:
                    self.delete(key)

        class FakeBM25:
            def search(self, query, top_k=10, filters=None):
                return [{"doc_id": "doc_001", "chunk_index": 0, "chunk_text": "hit", "score": 3.5}]

        with tempfile.TemporaryDirectory() as tmp:
            docs_dir = Path(tmp)
            for idx in range(1, 4):
                doc_id = f"doc_00{idx}"
                (docs_dir / f"{doc_id}.json").write_text(
                    json.dumps({"title": f"Doc {idx}", "active_version": True, "chunks": [{"index": 0, "text": "retry policy"}]}),
                    encoding="utf-8",
                )

            # Real BM25Index where 'retry' appears in all 3 chunks -> raw BM25 score is negative (~-0.8108)
            real_bm25 = BM25Index()
            real_bm25._chunk_meta = [
                {"doc_id": f"doc_00{idx}", "chunk_id": f"doc_00{idx}-0", "chunk_index": 0, "text": "retry policy"}
                for idx in range(1, 4)
            ]
            real_bm25._tokenized_corpus = [real_bm25._analyzer.analyze(row["text"]) for row in real_bm25._chunk_meta]
            real_bm25._bm25 = BM25Okapi(real_bm25._tokenized_corpus)

            tool = SearchTool(documents_dir=str(docs_dir))
            tool._bm25_index = real_bm25
            with patch.object(tool, "_vector_search", return_value=[]), \
                 patch.dict("os.environ", {"RERANK_ENABLED": "false"}, clear=False):
                bm25_only = tool.search_direct("retry", top_k=5, mode="bm25")
                hybrid_neg = tool.search_direct("retry", top_k=5, mode="hybrid")
            self.assertEqual(len(bm25_only), 3)
            self.assertEqual(len(hybrid_neg), 3)

            # Behavioral cache test via search_direct + MemoryRedis (no private _cache_identity assertions)
            client = MemoryRedis()
            vector_calls = 0

            def fake_vector(query, top_k, filters):
                nonlocal vector_calls
                vector_calls += 1
                return [{"doc_id": "doc_001", "chunk_index": 0, "chunk_text": "retry policy", "score": 1.0, "vector_score": 1.0, "bm25_score": 0.0}]

            tool._bm25_index = FakeBM25()
            cache._retry_after.clear()
            try:
                with patch.object(cache, "_client", lambda *_: client), \
                     patch.object(tool, "_vector_search", side_effect=fake_vector), \
                     patch.dict("os.environ", {
                         "RAG_CACHE_ENABLED": "true",
                         "REDIS_CACHE_URL": "redis://cache.test.invalid:6379/0",
                         "CACHE_SIGNING_KEY": "test-only-signing-key-with-32-characters",
                         "RUNTIME_NAMESPACE": "test-search-tool-cache",
                         "RERANK_ENABLED": "false",
                     }, clear=False), \
                     cache.actor_scope("user-1"):
                    first = tool.search_direct("中文问题", top_k=5, mode="hybrid", filters={"doc_ids": ["doc_001"]})
                    second = tool.search_direct("中文问题", top_k=5, mode="hybrid", filters={"doc_ids": ["doc_001"]})
                    self.assertEqual(vector_calls, 1)
                    self.assertTrue(all("raw_bm25_score" not in r and "_bm25_matched" not in r for r in first))
                    strip_ts = lambda rows: [{k: v for k, v in r.items() if k != "read_at"} for r in rows]
                    self.assertEqual(strip_ts(first), strip_ts(second))

                    with patch.dict("os.environ", {"RETRIEVAL_RRF_K": "45"}, clear=False):
                        tool.search_direct("中文问题", top_k=5, mode="hybrid", filters={"doc_ids": ["doc_001"]})
                    self.assertEqual(vector_calls, 2)

                    with patch.dict("os.environ", {"RETRIEVAL_CJK_BM25_WEIGHT": "0.6"}, clear=False):
                        tool.search_direct("中文问题", top_k=5, mode="hybrid", filters={"doc_ids": ["doc_001"]})
                    self.assertEqual(vector_calls, 3)
            finally:
                cache._retry_after.clear()

            for bad_env in (
                {"RETRIEVAL_RRF_K": "0"},
                {"RETRIEVAL_RRF_K": "201"},
                {"RETRIEVAL_RRF_K": "1_0"},
                {"RETRIEVAL_RRF_K": "9" * 5000},
                {"RETRIEVAL_RRF_K": "bad"},
                {"RETRIEVAL_CJK_BM25_WEIGHT": "0.05"},
                {"RETRIEVAL_CJK_BM25_WEIGHT": "10.5"},
                {"RETRIEVAL_CJK_BM25_WEIGHT": "1_0"},
                {"RETRIEVAL_CJK_BM25_WEIGHT": ""},
                {"RETRIEVAL_DEFAULT_BM25_WEIGHT": "nan"},
            ):
                with self.subTest(bad_env=bad_env):
                    with patch.dict("os.environ", bad_env, clear=False):
                        with self.assertRaises(RetrievalParameterError):
                            tool.search_direct("query", top_k=5, mode="hybrid", filters={"doc_ids": ["doc_001"]})

            # DB validation: huge DB weight raises ValueError (not OverflowError), explicit rrf_k does not mask invalid DB rrf_k,
            # and legacy DB constants without rrf_k fall back to 30 while preserving DB weights.
            with patch("tool_layer.search_tool.resource", return_value={"rrf_k": 30, "cjk_bm25_weight": 10**400, "default_bm25_weight": 1.0}):
                with self.assertRaises(ValueError):
                    tool._resolve_fusion_config()

            explicit_tool = SearchTool(documents_dir=str(docs_dir), rrf_k=50)
            with patch("tool_layer.search_tool.resource", return_value={"rrf_k": "bad", "cjk_bm25_weight": 0.7, "default_bm25_weight": 1.0}):
                with self.assertRaises(ValueError):
                    explicit_tool._resolve_fusion_config()

            with patch("tool_layer.search_tool.resource", return_value={"cjk_bm25_weight": 2.0, "default_bm25_weight": 1.0}):
                legacy_cfg = tool._resolve_fusion_config()
            self.assertEqual(legacy_cfg["rrf_k"], 30)
            self.assertEqual(legacy_cfg["cjk_bm25_weight"], 2.0)

            vector_rows = [{"doc_id": "doc_001", "chunk_index": 0, "chunk_text": "hit", "score": 1.0, "vector_score": 1.0, "bm25_score": 0.0}]
            tool._bm25_index = FakeBM25()
            with self.assertLogs("retrieval.audit", level="INFO") as logs, \
                 patch.dict("os.environ", {"RETRIEVAL_AUDIT_ENABLED": "true", "RERANK_ENABLED": "false"}, clear=False), \
                 patch.object(tool, "_vector_search", return_value=vector_rows):
                tool.search_direct("中文查询", top_k=5, mode="hybrid", filters={"doc_ids": ["doc_001"]})

            audit_events = [
                json.loads(line.split("RETRIEVAL_AUDIT ", 1)[1])
                for line in logs.output
                if "RETRIEVAL_AUDIT " in line
            ]
            fused = next(e for e in audit_events if e.get("stage") == "fused_candidates")
            self.assertEqual(fused["rrf_k"], 30)
            self.assertEqual(fused["lexical_weight"], 0.7)
            self.assertEqual(fused["bm25_matched_count"], 1)
            self.assertNotIn("bm25_raw_count", fused)

if __name__ == "__main__":
    unittest.main()
