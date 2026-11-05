"""Default Thinking control loop, exact bindings and no classifier dependency."""
import pytest

from agent.config.settings import settings
from agent.evidence.binding_gate import SourceBindingGate
from agent.runtime.runner import AgentRunner
from agent.runtime.state import StopReason
from agent.schemas.query_plan import QueryPlan
from tests.unit.test_agent_runner import Model, Registry, Executor, tool, draft


@pytest.mark.parametrize('semantic_flag', [False, True])
def test_default_thinking_uses_binding_only_even_with_legacy_semantic_flag(monkeypatch, semantic_flag):
    import agent.evidence.gate as legacy
    monkeypatch.setattr(settings, 'CLAIM_SEMANTIC_VERIFICATION_ENABLED', semantic_flag)
    monkeypatch.setattr(legacy, 'local_minicheck', lambda *a: pytest.fail('Thinking must never load MiniCheck'))
    model = Model(tool(query='release', mode='hybrid'), '{"action":"answer"}', draft())
    executor = Executor()
    result = AgentRunner(model, Registry()).run(QueryPlan(original_query='What is the release status?', standalone_query='What is the release status?'),
        trace_id='thinking-lightweight', tool_executor=executor, allowed_tools=('search_documents',))
    assert result.stop_reason == StopReason.FINAL_ANSWER
    assert result.verification['method'] == 'source_binding_only'
    assert result.verification['claims'][0]['verdict'] == 'not_evaluated'
    assert result.budget['verifications'] == 0
    assert executor.calls[0]['arguments']['mode'] == 'hybrid'


def test_invalid_quote_is_repaired_within_same_lightweight_loop():
    model = Model(tool(query='release'), '{"action":"answer"}', draft(quote='Fabricated source quote.'),
                  '{"action":"answer"}', draft())
    result = AgentRunner(model, Registry()).run(QueryPlan(original_query='What is the release status?', standalone_query='What is the release status?'),
        trace_id='thinking-binding-repair', tool_executor=Executor(), allowed_tools=('search_documents',))
    assert result.stop_reason == StopReason.FINAL_ANSWER and len(model.calls) == 5
    assert 'invalid_source_binding' in model.calls[3][0][-1]['content']
    assert result.verification['method'] == 'source_binding_only'


def test_lightweight_gate_keeps_current_access_checks_and_deadline(monkeypatch):
    import agent.evidence.binding_gate as module
    from agent.runtime.budget import RunBudget
    from agent.service.permission_service import PermissionResolutionError
    checks = []
    def revoked():
        checks.append(True)
        if len(checks) == 2:
            raise PermissionResolutionError('document_version_changed', 409)
    monkeypatch.setattr(module, 'check_model_access', revoked)
    with pytest.raises(PermissionResolutionError):
        SourceBindingGate().evaluate({'valid': True, 'claims': [{'claim_id': 'claim_1'}]}, [],
            budget=RunBudget(5, 5, 20000, 100000, 1, 60))
    assert len(checks) == 2


def test_lightweight_gate_never_accepts_invalid_binding():
    with pytest.raises(ValueError, match='valid_binding_required'):
        SourceBindingGate().evaluate({'valid': False, 'claims': []}, [], budget=None)
