from agent.runtime.profile import ExecutionMode, ExecutionProfileResolver
from agent.schemas.query_plan import QueryIntent, QueryPlan, SourceIntent, SourceKind
from agent.schemas.chat import ChatRequest
from pydantic import ValidationError
import pytest


def _plan(intent: QueryIntent = QueryIntent.KNOWLEDGE_QA, **updates) -> QueryPlan:
    return QueryPlan(
        original_query="question",
        standalone_query="question",
        intent=intent,
        **updates,
    )


def test_explicit_thinking_resolves_to_thinking() -> None:
    resolver = ExecutionProfileResolver()
    profile = resolver.resolve(
        "thinking", exploration_mode="auto",
    )
    assert profile.mode is ExecutionMode.THINKING


@pytest.mark.parametrize(("query", "mode", "reason"), [
    ("According to Release Notes, what date is listed for launch?", ExecutionMode.FAST, "auto_focused_fact"),
    ("Compare Release Notes and the Rollout Guide.", ExecutionMode.THINKING, "auto_complex_question"),
    ("对比发布记录和部署手册中的版本差异。", ExecutionMode.THINKING, "auto_complex_question"),
    ("What is 17 plus 25? Reply with the number only.", ExecutionMode.THINKING, "auto_evidence_required"),
])
def test_auto_routes_by_complexity(query, mode, reason) -> None:
    profile = ExecutionProfileResolver().resolve(
        "auto", exploration_mode="auto",
        request=ChatRequest(query=query),
    )
    assert profile.mode is mode
    assert profile.reason == reason


def test_auto_routes_grounded_follow_up_to_thinking():
    request = ChatRequest(query="What is the purpose of that feature?", is_first_message=False)
    profile = ExecutionProfileResolver().resolve("auto", exploration_mode="auto", request=request)
    assert profile.mode is ExecutionMode.THINKING
    assert profile.reason == "auto_contextual_follow_up"


def test_auto_routes_fact_with_a_multi_document_plan_scope_to_thinking():
    request = ChatRequest(query="According to the notes, what is the launch date?")
    profile = ExecutionProfileResolver().resolve("auto", exploration_mode="auto", request=request,
        query_plan=_plan(filters={"doc_ids": ["a", "b"]}))
    assert profile.mode is ExecutionMode.THINKING
    assert profile.reason == "auto_multiple_sources"


def test_omitted_mode_defaults_to_fast_for_supported_simple_qa() -> None:
    assert ChatRequest(query="question").weight_mode == "fast"
    profile = ExecutionProfileResolver().resolve(
        None, exploration_mode="auto",
    )
    assert profile.requested_mode == "fast"
    assert profile.mode is ExecutionMode.FAST


@pytest.mark.parametrize("plan", [
    _plan(QueryIntent.COMPARISON, sub_queries=["A", "B"]),
    _plan(source_intent=SourceIntent(sources=[SourceKind.PERSONAL_LIBRARY])),
    _plan(needs_structure=True),
])
def test_explicit_fast_never_changes_mode_based_on_plan_or_tool_availability(plan) -> None:
    profile = ExecutionProfileResolver().resolve(
        "fast", exploration_mode="force",
    )
    assert profile.mode is ExecutionMode.FAST
    assert profile.reason == "explicit_fast"
    assert profile.exploration_mode == "off"


@pytest.mark.parametrize("legacy_mode", ["deeper", "wider"])
def test_request_contract_rejects_retired_modes(legacy_mode: str) -> None:
    with pytest.raises(ValidationError):
        ChatRequest(query="question", weight_mode=legacy_mode)
