"""Shared budget regressions retained after retiring the v2 checklist workflow.

Discovery/repair/permission/recovery coverage lives in test_research_discovery.py.
"""
import pytest
from agent.schemas.research import ResearchRequest
from concurrent.futures import ThreadPoolExecutor
from deep_research.repository import SQLiteResearchRepository
from deep_research.model_budget import completion_budget_scope, ResearchTokenBudgetExceeded
from tests.integration.test_research_discovery import service, DiscoveryModel as TeamModel


def test_parallel_completion_reservations_are_atomic_and_survive_restart(tmp_path):
    repo = SQLiteResearchRepository(tmp_path / 'quota.db')
    from agent.schemas.research import ResearchJob
    request = ResearchRequest(query='Check current permission.', source_scope={'document_ids': ['alpha']})
    repo.create_job(ResearchJob(research_id='research-quota', user_id='alice', request=request))
    def reserve():
        try:
            return repo.reserve_model_tokens('research-quota', 700, 1000)
        except ResearchTokenBudgetExceeded:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _: reserve(), range(2)))
    assert sum(i is not None for i in ids) == 1
    repo.close()
    repo = SQLiteResearchRepository(tmp_path / 'quota.db')
    assert repo.model_tokens_used('research-quota') == 700
    with pytest.raises(ResearchTokenBudgetExceeded):
        repo.reserve_model_tokens('research-quota', 400, 1000)
    repo.close()



def test_low_token_balance_requests_finish_before_the_last_iteration(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from agent.config.settings import settings
    from deep_research.model_budget import completion_headroom_scope
    monkeypatch.setattr(settings, 'RESEARCH_MODEL_REASONING_TOKENS', 512)
    monkeypatch.setattr(settings, 'RESEARCH_MODEL_OUTPUT_TOKENS', 1000)
    monkeypatch.setattr(settings, 'LLM_THINKING_MODE', 'enabled')
    runtime, job = service(tmp_path, TeamModel())
    try:
        plan = runtime.control_plane.get_plan(job.research_id)
        context = SimpleNamespace(job=job, plan=plan)
        with completion_budget_scope(6000, spent=1000) as shared:
            state = runtime.team._agent_budget(context, 'explorer', 0, 'explorer-test', 4)
            assert state['iterations_remaining'] > 1
            assert state['must_finish'] and state['allowed_actions'] == ['finish']
            with completion_headroom_scope(state['completion_tokens_reserved_for_later_roles']):
                shared.reserve(runtime.team._model_call_cap())  # Finalization still fits.
            assert shared.limit - shared.spent >= state['completion_tokens_reserved_for_later_roles']
    finally:
        runtime.close()



def test_repair_can_submit_before_future_reserve_uses_the_remaining_balance(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from agent.config.settings import settings
    from deep_research.model_budget import completion_headroom_scope
    monkeypatch.setattr(settings, 'RESEARCH_MODEL_REASONING_TOKENS', 512)
    monkeypatch.setattr(settings, 'RESEARCH_MODEL_OUTPUT_TOKENS', 1000)
    monkeypatch.setattr(settings, 'LLM_THINKING_MODE', 'enabled')
    runtime, job = service(tmp_path, TeamModel())
    try:
        context = SimpleNamespace(job=job, plan=runtime.control_plane.get_plan(job.research_id))
        with completion_budget_scope(10000, spent=6000) as shared:
            state = runtime.team._agent_budget(context, 'repair', 0, 'repair-test', 8)
            assert state['must_finish']
            with completion_headroom_scope(state['completion_tokens_reserved_for_later_roles']):
                shared.reserve(min(runtime.team._model_call_cap('repair'),
                    shared.limit - shared.spent - state['completion_tokens_reserved_for_later_roles']))
            assert 0 < shared.limit - shared.spent < 4000
    finally:
        runtime.close()



def test_reviewer_keeps_final_coordinator_capacity_when_its_normal_cap_no_longer_fits(tmp_path):
    runtime, _ = service(tmp_path, TeamModel())
    try:
        with completion_budget_scope(48000, spent=34709):
            reserve = runtime.team._model_headroom('reviewer')
            assert reserve >= 1024
            assert 48000 - 34709 - reserve >= 1024
    finally:
        runtime.close()
