"""Paired comparison on frozen English fixtures through the Agent release boundary."""

import json
import os
import re
import sqlite3
from pathlib import Path
from time import perf_counter

from agent.agent import Agent
from agent.config.settings import settings
from agent.llm.llm_client import LLMClient
from agent.schemas.chat import ChatRequest
from agent.streaming.live import CURRENT_STREAM_SINK
from tests.grounding_helpers import control_response, grounded_content
from tests.integration.test_chat_evidence_security import fixture  # noqa: F401
from toolset.tool_layer import BaseTool
from toolset.tool_layer.evidence_metadata import source_metadata


# Keep the opt-in provider run on the real transport despite the offline test fixture.
PRODUCT_CHAT = LLMClient.chat
PRODUCT_STREAM_CHAT = LLMClient.stream_chat

FACTS = {
    "doc1": ("Launch Notes", "The release date is July 30. The query cap is three."),
    "doc2": ("Retrieval Guide", "When initial evidence is insufficient, one BM25 retry is allowed."),
}
# Freeze prompts and expected sources together. X01/X02 intentionally exercise
# a case where the single broad retrieval in this fixture misses one document.
CASES = (
    ("F01", "According to Launch Notes, what is the release date and query cap?", ("doc1",), True),
    ("F02", "According to Retrieval Guide, what retry method is allowed and how many times?", ("doc2",), True),
    ("X01", "Compare Launch Notes and Retrieval Guide. Give the release date and the permitted retry.", ("doc1", "doc2"), True),
    ("X02", "Compare the query cap in Launch Notes with the retry limit in Retrieval Guide.", ("doc1", "doc2"), True),
    ("N01", "What is 17 plus 25? Reply with the number only.", (), True),
    ("N02", "Who approved the orbital launch license in the knowledge base?", (), True),
    ("D01", "What is 17 plus 25? Reply with the number only.", (), False),
)


class FixtureSearch(BaseTool):
    name = "search_documents"
    description = "Search the authorized fixture documents"
    parameters = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}

    def __init__(self, documents):
        self.documents = documents

    def search(self, query, filters, **kwargs):
        query = query.casefold()
        for doc_id, (title, _) in FACTS.items():
            if title.casefold() in query and doc_id in filters["doc_ids"]:
                doc = self.documents[doc_id]
                return [{"doc_id": doc_id, "chunk_id": f"{doc_id}_chunk_0", "chunk_index": 0,
                         "title": title, "chunk_text": doc["content"], "score": 1.0,
                         **source_metadata(doc)}]
        return []

    search_direct = search

    def execute(self, **arguments):
        raise AssertionError("Fixture search requires the scoped retrieval interface")


def lexical_units(value):
    return len(re.findall(r"\w+|[^\w\s]", json.dumps(value, ensure_ascii=False)))


class FixtureModel:
    def __init__(self, needed, knowledge):
        self.needed, self.knowledge = needed, knowledge
        self.probes, self.counts = 0, []

    def chat(self, messages, tools=None, **kwargs):
        if tools:
            max_probes = len(self.needed) or (2 if self.knowledge else 0)
            if self.probes < max_probes:
                query = FACTS[self.needed[self.probes]][0] if self.needed else f"license search {self.probes}"
                self.probes += 1
                response = {"tool_calls": [{"function": {"name": "search_documents",
                            "arguments": json.dumps({"query": query})}}]}
            else:
                response = control_response("answer" if self.needed or not self.knowledge else "insufficient")
        else:
            prompt = json.dumps(messages, ensure_ascii=False)
            quoted = [f"{content} [{index}]" for index, (_, content) in enumerate(
                ((title, content) for title, content in FACTS.values() if content in prompt), 1)]
            response = {"content": grounded_content("\n\n".join(quoted) or "42", messages)}
        self.counts.append((lexical_units({"messages": messages, "tools": tools}), lexical_units(response)))
        return response

    def stream_chat(self, messages, tools=None, **kwargs):
        yield self.chat(messages, tools, **kwargs)


def test_paired_chat_mode_comparison(fixture, monkeypatch):
    guard, acl_path, documents, *_ = fixture
    with sqlite3.connect(acl_path) as db:
        db.execute("UPDATE files SET user_id = 'alice' WHERE doc_id = 'doc2'")
    for doc_id, (title, content) in FACTS.items():
        documents[doc_id].update(title=title, content=content)

    live = os.environ.get("AIQA_CHAT_COMPARISON_PROVIDER") == "1"
    if live:
        monkeypatch.setattr(LLMClient, "chat", PRODUCT_CHAT)
        monkeypatch.setattr(LLMClient, "stream_chat", PRODUCT_STREAM_CHAT)
    else:
        monkeypatch.setattr(settings, "CLAIM_SEMANTIC_VERIFICATION_ENABLED", False)
    repeats = 1 if live else 5
    rows = []
    modes = ("fast", "thinking", "auto")
    for repeat in range(repeats):
        for case_id, query, expected, knowledge in CASES:
            for mode in modes[repeat % 3:] + modes[:repeat % 3]:
                model = None if live else FixtureModel(expected, knowledge)
                agent = Agent(llm=model, permission_service=guard.permissions, tools=[FixtureSearch(documents)])
                if live:
                    agent.fast_answer_llm.llm.include_stream_usage = True

                started = perf_counter()
                first = None

                def release(event, payload):
                    nonlocal first
                    if first is None and event == "token" and payload.get("content"):
                        first = (perf_counter() - started) * 1000

                sink = CURRENT_STREAM_SINK.set(release)
                try:
                    response = agent.chat(ChatRequest(query=query, user_id="alice", weight_mode=mode,
                        knowledge_base_retrieval_enabled=knowledge, is_first_message=True))
                    total = (perf_counter() - started) * 1000
                finally:
                    CURRENT_STREAM_SINK.reset(sink)
                    if live:
                        agent.fast_answer_llm.llm.close()
                        agent.llm.close()
                result = agent.last_run_result
                cited = sorted({c.doc_id for c in response.citations})
                rows.append(dict(case=case_id, repeat=repeat, mode=mode, status=response.status,
                    effective=response.diagnostics["effective_mode"], route=response.diagnostics["route_reason"],
                    error=result.error_code, answer=response.answer, cited=cited,
                    citations=[c.model_dump(mode="json") for c in response.citations],
                    first_ms=first, total_ms=total, metrics=result.llm_metrics,
                    retry_wait_seconds=result.budget.get("retry_wait_seconds"),
                    fixture_units=sum(a + b for a, b in model.counts) if model else None))
                if not live:
                    if expected:
                        assert response.status == "success" and cited
                        target = list(expected) if mode != "fast" else list(expected[:1])
                        assert cited == target
                        assert all(FACTS[doc_id][1] in response.answer for doc_id in target)
                    elif knowledge:
                        assert response.status == "no_relevant_context" and not response.answer and first is None
                    else:
                        assert response.status == "success" and response.answer == "42"
    output = os.environ.get("AIQA_CHAT_COMPARISON_OUTPUT")
    payload = dict(provider=("configured_provider" if live else "scripted"),
                   models=({"fast": settings.ANSWER_FAST_MODEL or settings.LLM_MODEL,
                            "thinking": settings.LLM_MODEL} if live else None),
                   facts=FACTS, cases=CASES, rows=rows)
    if output:
        Path(output).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
