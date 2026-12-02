"""Explicit direct-answer profile, with fake models and source tools only."""
import pytest
from types import SimpleNamespace

from agent.config.settings import Settings, settings
from agent.evidence.answer_annotations import answer_annotations
from agent.runtime.state import StopReason
from agent.streaming.live import CURRENT_STREAM_SINK
from agent.service.access_guard import CURRENT_ACCESS_GUARD
from tests.unit.test_fast_pipeline import run, Model, Executor
from tests.unit.test_agent_runner import run as run_thinking, tool

pytestmark = pytest.mark.no_storage


@pytest.fixture
def direct(monkeypatch):
    monkeypatch.setattr(settings, 'ANSWER_CLAIM_PROTOCOL_ENABLED', False)


def test_profile_defaults_to_existing_protocol(monkeypatch):
    monkeypatch.delenv('ANSWER_CLAIM_PROTOCOL_ENABLED', raising=False)
    assert Settings().ANSWER_CLAIM_PROTOCOL_ENABLED is True
    monkeypatch.setenv('ANSWER_CLAIM_PROTOCOL_ENABLED', 'false')
    assert Settings().ANSWER_CLAIM_PROTOCOL_ENABLED is False


class PlainModel:
    def __init__(self):
        self.calls = []

    def chat(self, messages, tools=None, **kwargs):
        self.calls.append((messages, tools, kwargs))
        return {'content': 'The release is planned [1].'}

    def stream_chat(self, messages, tools=None, **kwargs):
        yield self.chat(messages, tools, **kwargs)


@pytest.mark.parametrize('streaming', [False, True])
def test_fast_direct_prose_skips_claim_protocol_and_json_format(direct, monkeypatch, streaming):
    import agent.chat.fast as fast
    def forbidden(*args, **kwargs):
        pytest.fail('Disabled claim protocol must not execute')
    monkeypatch.setattr(fast, 'parse_grounded_answer', forbidden)
    monkeypatch.setattr(fast, 'validate_grounded_answer', forbidden)
    events = []
    guard_token = CURRENT_ACCESS_GUARD.set(SimpleNamespace(
        check_dependencies=lambda: None,
        provenance=lambda: SimpleNamespace(model_dump=lambda: {'complete': True, 'dependencies': []}))) if streaming else None
    token = CURRENT_STREAM_SINK.set(lambda name, data: events.append((name, data))) if streaming else None
    try:
        model = PlainModel()
        turn, _, _ = run(model=model)
    finally:
        if token is not None:
            CURRENT_STREAM_SINK.reset(token)
        if guard_token is not None:
            CURRENT_ACCESS_GUARD.reset(guard_token)
    assert turn.response.status == 'success'
    assert turn.response.answer == 'The release is planned [1].'
    assert len(turn.response.citations) == 1
    assert 'response_format' not in model.calls[0][2]
    prompt = model.calls[0][0][0]['content']
    assert 'ANSWER_GROUNDING' not in prompt and 'without a JSON envelope' in prompt
    assert turn.result.answer_grounding['valid'] is None
    assert turn.result.verification['accepted'] is None
    assert answer_annotations(turn.result.answer_grounding, turn.response.answer, turn.response.citations) == []
    if streaming:
        assert [data['content'] for name, data in events if name == 'token'] == [turn.response.answer]


@pytest.mark.parametrize('answer', ['Uncited answer', 'Wrong source [99]'])
def test_fast_direct_mode_still_rejects_invalid_citations(direct, answer):
    turn, _, _ = run(model=Model(answer))
    assert turn.response.status == 'quality_validation_failed'
    assert not turn.response.answer


def test_fast_direct_mode_requires_source_evidence(direct):
    turn, model, _ = run(executor=Executor(empty={'search_documents'}))
    assert turn.response.status == 'no_relevant_context' and not model.calls


def test_thinking_direct_answer_has_no_claim_verifier_or_json_envelope(direct):
    result, model, _, verifier = run_thinking(tool(query='release'), '{"action":"answer"}', 'The release is planned [1].')
    assert result.stop_reason == StopReason.FINAL_ANSWER
    assert result.answer == 'The release is planned [1].'
    assert not verifier.inputs
    assert result.budget['verifications'] == 0
    assert 'response_format' not in model.calls[-1][2]
    assert 'ANSWER_GROUNDING' not in model.calls[-1][0][0]['content']
    assert result.answer_grounding['valid'] is None
    assert result.verification['method'] == 'disabled'


def test_disabled_rerank_keeps_configured_candidate_budget_without_loading_model(monkeypatch):
    from tool_layer.search_tool import SearchTool
    from retrieval import reranker
    monkeypatch.setenv('RERANK_ENABLED', 'false')
    monkeypatch.setenv('RETRIEVAL_CANDIDATE_K', '20')
    monkeypatch.setattr(reranker, '_load_model', lambda *a: pytest.fail('Reranker must remain disabled'))
    rows = [{'doc_id': 'doc', 'chunk_id': f'c{i}'} for i in range(20)]
    assert SearchTool._candidate_count(5) == 20
    assert SearchTool._candidate_count(30) == 30
    assert reranker.rerank('release', rows, 5) == rows[:5]


@pytest.mark.parametrize('value', ['bad', '0', '101'])
def test_invalid_candidate_budget_rejected(monkeypatch, value):
    from tool_layer.search_tool import SearchTool, RetrievalParameterError
    monkeypatch.setenv('RETRIEVAL_CANDIDATE_K', value)
    with pytest.raises(RetrievalParameterError):
        SearchTool._candidate_count(5)
