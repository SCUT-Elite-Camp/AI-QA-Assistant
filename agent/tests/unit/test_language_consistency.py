"""[Language/Unicode capability regression test — Issue #73] Query/answer language consistency across Chat prompts & errors."""

from __future__ import annotations

from types import SimpleNamespace
import json
import pytest

from tests.grounding_helpers import grounded_model
from agent.agent import Agent
from agent.chat.fast import FastPipeline
from agent.evidence.answer_grounding import GROUNDING_INSTRUCTION
from agent.evidence.citation import CitationChecker
from agent.memory.coordinator import MemoryCoordinator
from agent.prompt.language import (
    core_question_text,
    explicit_language_preference,
    localized_text,
    resolve_response_language,
    response_language_directive,
)
from agent.prompt.templates import DIRECT_ANSWER_INSTRUCTION, FAST_SYSTEM_ROLE, SYSTEM_ROLE
from agent.chat.thinking_prompt import AGENT_INSTRUCTION, ANSWER_INSTRUCTION
from agent.runtime.runner import AgentRunner
from agent.runtime.state import AgentRunResult, StopReason
from agent.schemas.chat import ChatRequest
from agent.schemas.common import StatusCode
from agent.schemas.query_plan import QueryPlan
from agent.schemas.tool_execution import Evidence, ToolExecutionResult


def test_language_resolution_covers_chinese_english_mixed_and_selection():
    assert resolve_response_language("第一季度现金流是多少？") == "zh"
    assert resolve_response_language("Multi-Query Fusion 是谁完成的？") == "zh"
    assert resolve_response_language("英文金融信息检索测试集包含多少条查询？") == "zh"
    assert resolve_response_language("这个字段是什么意思？\nUser-selected phrase (not source evidence): vector_score") == "zh"
    assert core_question_text("What does this mean?\nUser-selected phrase (not source evidence): 中文术语") == "What does this mean?"
    assert resolve_response_language("What does this mean?\nUser-selected phrase (not source evidence): 中文术语") == "en"

    assert resolve_response_language("What is the Atlas retry limit?") == "en"
    assert resolve_response_language("How many queries are in the Chinese benchmark?") == "en"

    assert explicit_language_preference("请用英文回答第一季度营收。") == "en"
    assert resolve_response_language("请用英文回答第一季度营收。") == "en"
    assert resolve_response_language("What is the W30 commit count? Please reply in Chinese.") == "zh"
    assert resolve_response_language("给出结论。Answer in English.") == "en"
    assert resolve_response_language("为什么文档是用英文写的？") == "zh"
    assert resolve_response_language("为什么系统会用英文回答？") == "zh"
    assert resolve_response_language("Why did the model reply in Chinese?") == "en"
    assert resolve_response_language("给出结论，用英文回答") == "en"
    assert resolve_response_language("第一季度营收是多少 请用英文") == "en"
    assert "Simplified Chinese" in response_language_directive("混合检索如何工作？")
    assert response_language_directive("How does hybrid search work?") == "Response language: English."
    assert localized_text("为什么失败？", zh="中文", en="English") == "中文"
    assert localized_text("Why failed?", zh="中文", en="English") == "English"


def test_language_resolution_quotes_boundaries_variants_and_latency():
    from pathlib import Path
    import time

    root = Path(__file__).resolve().parents[3]
    cases = json.loads((root / "frontend/tests/fixtures/language_cases.json").read_text("utf-8"))
    for case in cases:
        query = case["query"]
        assert resolve_response_language(query) == case["lang"], f"lang mismatch for {query!r}"
        assert explicit_language_preference(core_question_text(query)) == case["explicit"], f"explicit mismatch for {query!r}"
        if case["variant"] == "zh-Hant":
            directive = response_language_directive(query)
            assert "Traditional Chinese (繁體中文)" in directive
            assert "Simplified Chinese" not in directive
        elif case["variant"] == "zh-Hans":
            assert "Simplified Chinese (简体中文)" in response_language_directive(query)

    # O(N) performance on 16,000-character adversarial inputs (whitespace, quotes, nested openers)
    for worst_case in (
        "a" + (" " * 15998) + "b",
        '"' * 16000,
        "“" * 8000 + "”" * 8000,
        '"' * 8000 + "”" * 8000,
        "请" + (" " * 15998),
    ):
        started = time.perf_counter()
        resolve_response_language(worst_case)
        elapsed = time.perf_counter() - started
        assert elapsed < 0.2, f"language detection took {elapsed:.3f}s"


def test_prompt_templates_do_not_force_english_and_preserve_grounding_quote_rule():
    for prompt in (SYSTEM_ROLE, FAST_SYSTEM_ROLE, DIRECT_ANSWER_INSTRUCTION, AGENT_INSTRUCTION, ANSWER_INSTRUCTION):
        assert "Answer in English" not in prompt
        assert "Write in English" not in prompt
    assert GROUNDING_INSTRUCTION.splitlines()[0] == "[ANSWER_GROUNDING_V5]"
    assert "NEVER translate supports[].quote" in GROUNDING_INSTRUCTION


def test_fast_pipeline_injects_language_directive_and_localizes_errors():
    class SpyLLM:
        def __init__(self):
            self.calls = []

        @grounded_model
        def chat(self, messages, tools=None, **kwargs):
            self.calls.append(messages)
            return {"content": "根据文档，默认重试次数为 3 次 [1]。"}

    class FakeExecutor:
        def __init__(self, *, empty=False, fail=False):
            self.empty = empty
            self.fail = fail

        def execute(self, *, tool_call_id, tool_name, arguments, trace_id="", retrieval_attempt=1, direct_retrieval=False):
            if self.fail:
                return ToolExecutionResult(tool_call_id=tool_call_id, tool_name=tool_name, success=False, error_code="retrieval_error")
            if self.empty:
                return ToolExecutionResult(tool_call_id=tool_call_id, tool_name=tool_name, success=True, evidence=[])
            item = Evidence(
                doc_id="doc-1", chunk_id="doc-1::chunk_0", title="Atlas Policy",
                content="Atlas retries up to 3 times.", score=0.9, source_type="knowledge",
                retrieval_query=arguments["query"], retrieval_mode="hybrid",
                evidence_ref="doc-1-ref", content_hash="doc-1-hash",
            )
            return ToolExecutionResult(tool_call_id=tool_call_id, tool_name=tool_name, success=True, evidence=[item])

    llm = SpyLLM()
    pipeline = FastPipeline(llm=llm, executor=FakeExecutor(), memory=MemoryCoordinator(), citations=CitationChecker())
    turn = pipeline.run(ChatRequest(query="Atlas 最多允许重试几次？"), trace_id="lang-zh")
    assert turn.response.status == StatusCode.SUCCESS
    assert "Response language: Simplified Chinese" in llm.calls[0][-1]["content"]

    en_llm = SpyLLM()
    en_pipe = FastPipeline(llm=en_llm, executor=FakeExecutor(), memory=MemoryCoordinator(), citations=CitationChecker())
    en_pipe.run(ChatRequest(query="Atlas 最多允许重试几次？请用英文回答。"), trace_id="lang-en-override")
    assert "Response language: English." in en_llm.calls[0][-1]["content"]

    empty_pipe = FastPipeline(llm=llm, executor=FakeExecutor(empty=True), memory=MemoryCoordinator(), citations=CitationChecker())
    zh_empty = empty_pipe.run(ChatRequest(query="第一季度现金流是多少？"), trace_id="empty-zh")
    en_empty = empty_pipe.run(ChatRequest(query="What is Q1 cash flow?"), trace_id="empty-en")
    assert zh_empty.response.status == StatusCode.NO_RELEVANT_CONTEXT
    assert "未从所需数据源检索到可用证据" in zh_empty.response.message
    assert en_empty.response.message.startswith("No usable evidence from required sources:")


def test_thinking_runner_and_agent_error_mapping_match_query_language(monkeypatch):
    class ScriptedThinkingLLM:
        def __init__(self, responses):
            self.responses = list(responses)
            self.calls = []

        def chat(self, messages, tools=None, **kwargs):
            self.calls.append((messages, tools, kwargs))
            return self.responses.pop(0)

    class NoopExecutor:
        def execute(self, **kwargs):
            return ToolExecutionResult(tool_call_id="c1", tool_name=kwargs["tool_name"], success=True, evidence=[])

    llm = ScriptedThinkingLLM([
        {"tool_calls": [{"id": "ctrl-1", "function": {"name": "report_insufficient", "arguments": json.dumps({"reason": "missing"})}}]}
    ])
    runner = AgentRunner(llm, SimpleNamespace(to_openai_schemas=lambda: []))
    res = runner.run(QueryPlan(original_query="SearchFlow 影响了哪些客户？", standalone_query="SearchFlow"), trace_id="t1", tool_executor=NoopExecutor())
    assert res.stop_reason == StopReason.NO_RELEVANT_CONTEXT
    assert "当前可用资料不足以支持回答该问题" in res.message
    server_scope_msg = llm.calls[0][0][-1]["content"]
    assert '"response_language": "zh"' in server_scope_msg

    # Verify Agent._error_mapping preserves English for English queries and Chinese for Chinese queries
    for reason, err_code, zh_sub, en_sub in (
        (StopReason.NO_RELEVANT_CONTEXT, "model_abstained", "当前知识库没有足够信息", "I cannot confirm this from the authorized documents"),
        (StopReason.LLM_ERROR, "LLMError", "服务异常", "The model service is temporarily unavailable"),
        (StopReason.TOOL_ERROR, "retrieval_error", "检索服务暂时不可用", "The retrieval service is temporarily unavailable"),
        (StopReason.TOOL_ERROR, "tool_error", "工具执行失败", "A required tool is temporarily unavailable"),
        (StopReason.QUALITY_VALIDATION_FAILED, "claim_binding", "未通过证据绑定或语义核验", "source binding or MiniCheck verification"),
        (StopReason.POLICY_LIMIT, "budget", "执行预算上限", "reached its execution limit"),
    ):
        run_res = AgentRunResult(stop_reason=reason, error_code=err_code)
        _, zh_msg, _ = Agent._error_mapping(run_res, query="为什么会失败？")
        _, en_msg, _ = Agent._error_mapping(run_res, query="Why did it fail?")
        _, override_en_msg, _ = Agent._error_mapping(run_res, query="为什么会失败？Answer in English.")
        assert zh_sub in zh_msg
        assert en_sub in en_msg
        assert en_sub in override_en_msg


def test_db_backed_prompts_append_per_turn_language_after_template(tmp_path, monkeypatch):
    import sqlite3
    from pathlib import Path
    from agent.prompt.prompt_builder import PromptBuilder
    from data_persistence.static_resources import publish
    from tests.grounding_helpers import control_response

    root = Path(__file__).resolve().parents[3]
    db_path = tmp_path / "resources.sqlite"
    with sqlite3.connect(db_path) as db:
        db.executescript((root / "frontend/server/database/migrations/0018_application_resources.sql").read_text("utf-8"))

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("WEB_SQLITE_PATH", str(db_path))
    monkeypatch.setenv("STATIC_RESOURCES_DB_ENABLED", "true")
    monkeypatch.setenv("STATIC_CACHE_ENABLED", "false")

    for name in ("prompt.fast.grounded", "prompt.thinking.agent", "prompt.thinking.answer", "prompt.legacy.system"):
        publish(name, "prompt", "Legacy DB template: Always answer in English.")

    # 1. FastPipeline._messages appends trusted Chinese directive after DB template
    ev = [
        SimpleNamespace(title="Doc", content="Fact", doc_id="d1", content_kind="excerpt")
    ]
    fast_msgs = FastPipeline._messages(
        SimpleNamespace(query="请用繁体中文回答", soul_content=None),
        SimpleNamespace(history_for_model=lambda: []),
        ev,
        [],
    )
    assert "Legacy DB template: Always answer in English." in fast_msgs[0]["content"]
    assert "Traditional Chinese (繁體中文)" in fast_msgs[0]["content"]
    assert fast_msgs[0]["content"].index("Legacy DB template") < fast_msgs[0]["content"].index("Traditional Chinese (繁體中文)")

    # 2. Thinking AgentRunner appends trusted directive after DB template in both agent and answer phases
    class SpyThinkingLLM:
        def __init__(self):
            self.calls = []
            self.step = 0

        @grounded_model
        def chat(self, messages, tools=None, **kwargs):
            self.calls.append(messages)
            self.step += 1
            if self.step == 1:
                return control_response("answer")
            return {"content": "回答 [1]"}

    llm = SpyThinkingLLM()
    runner = AgentRunner(llm, SimpleNamespace(to_openai_schemas=lambda: []))
    res = runner.run(
        QueryPlan(original_query="为什么会失败？", standalone_query="为什么会失败？"),
        trace_id="db-prompt-test",
        require_evidence=False,
    )
    assert res.stop_reason == StopReason.FINAL_ANSWER
    agent_sys = llm.calls[0][0]["content"]
    answer_sys = llm.calls[1][0]["content"]
    assert "Legacy DB template" in agent_sys and "Simplified Chinese (简体中文)" in agent_sys
    assert agent_sys.index("Legacy DB template") < agent_sys.index("Simplified Chinese (简体中文)")
    assert "Legacy DB template" in answer_sys and "Simplified Chinese (简体中文)" in answer_sys
    assert answer_sys.index("Legacy DB template") < answer_sys.index("Simplified Chinese (简体中文)")

    # 3. Legacy PromptBuilder appends trusted directive after DB template
    legacy_prompt = PromptBuilder().build(query="第一季度现金流是多少？", context="ctx")
    assert "Legacy DB template" in legacy_prompt and "Simplified Chinese (简体中文)" in legacy_prompt
    assert legacy_prompt.index("Legacy DB template") < legacy_prompt.index("Simplified Chinese (简体中文)")
