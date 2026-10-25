"""Resource usage is measured at execution boundaries, never self-reported."""
from unittest.mock import Mock
from types import SimpleNamespace
import requests
import pytest
from agent.schemas.research import ResearchJob, ResearchRequest
from deep_research.repository import SQLiteResearchRepository
from deep_research.model_budget import completion_budget_scope, post_completion, ResearchTokenBudgetExceeded
from deep_research.metering import agent_meter_scope


def response(used=100, prompt=200, reasoning=60):
    return SimpleNamespace(status_code=200, raise_for_status=lambda: None,
        json=lambda: {'choices': [], 'usage': {'completion_tokens': used, 'prompt_tokens': prompt,
                    'completion_tokens_details': {'reasoning_tokens': reasoning}}})


def test_role_accounting_survives_restart_and_reasoning_is_a_subset(tmp_path, monkeypatch):
    path = tmp_path / 'meter.db'
    repo = SQLiteResearchRepository(path)
    repo.create_job(ResearchJob(research_id='r1', user_id='alice', request=ResearchRequest(query='Explore access behavior.')))
    monkeypatch.setattr(requests.Session, 'post', Mock(return_value=response()))
    with completion_budget_scope(4000,
        request_reserve_hook=lambda cap, inputs: repo.reserve_model_tokens('r1', cap, 4000, input_tokens=inputs),
        request_settle_hook=repo.settle_model_tokens), agent_meter_scope(repo, 'r1', 'a1', 'explorer', 't1', 2000):
        post_completion('https://model.test', 'test', {'max_tokens': 500, 'messages': []}, 1)
    repo.close()
    repo = SQLiteResearchRepository(path)
    try:
        meter = repo.agent_meter_summary('r1')[0]
        assert meter['model_calls'] == 1 and meter['reported_completion_tokens'] == 100
        assert meter['reasoning_tokens_included_in_completion'] == 60
        assert meter['unknown_completion_reservations'] == 0
        with agent_meter_scope(repo, 'r1', 'a1', 'explorer', 't1', 99999):
            assert repo.agent_stage_remaining('r1', 'a1') == 1900  # Startup never grants a fresh allowance.
            with pytest.raises(ResearchTokenBudgetExceeded, match='stage_token'):
                repo.reserve_model_tokens('r1', 2000, 4000)
    finally:
        repo.close()


def test_unknown_transport_is_attributed_to_the_agent_and_not_zeroed(tmp_path, monkeypatch):
    repo = SQLiteResearchRepository(tmp_path / 'meter.db')
    repo.create_job(ResearchJob(research_id='r1', user_id='alice', request=ResearchRequest(query='Explore access behavior.')))
    monkeypatch.setattr(requests.Session, 'post', Mock(side_effect=requests.ReadTimeout('unknown usage')))
    try:
        with completion_budget_scope(4000,
            request_reserve_hook=lambda cap, inputs: repo.reserve_model_tokens('r1', cap, 4000, input_tokens=inputs),
            request_settle_hook=repo.settle_model_tokens), agent_meter_scope(repo, 'r1', 'a1', 'explorer', 't1', 2000):
            with pytest.raises(requests.ReadTimeout):
                post_completion('https://model.test', 'test', {'max_tokens': 500, 'messages': []}, 1)
        meter = repo.agent_meter_summary('r1')[0]
        assert meter['unknown_completion_reservations'] == 500 and meter['reported_completion_tokens'] == 0
        assert meter['input_tokens_committed'] > 0
    finally:
        repo.close()


def test_two_connections_cannot_both_take_the_last_tool_action(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from deep_research.team_contracts import AgentStep
    path = tmp_path / 'tools.db'
    first, second = SQLiteResearchRepository(path), SQLiteResearchRepository(path)
    first.create_job(ResearchJob(research_id='r1', user_id='alice', request=ResearchRequest(query='Explore access behavior.')))
    gate = Barrier(2)
    def reserve(repo, agent):
        gate.wait(timeout=5)
        step = AgentStep(step_id=agent, research_id='r1', agent_id=agent, role='explorer', action='search')
        try:
            repo.reserve_team_action(step, 1, 1)
            return True
        except RuntimeError as exc:
            assert str(exc) == 'research_tool_budget_exceeded'
            return False
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = [pool.submit(reserve, first, 'a1'), pool.submit(reserve, second, 'a2')]
            assert sum(f.result() for f in pending) == 1
        assert len(first.list_team_entities('agent_step', 'r1')) == 1
    finally:
        first.close()
        second.close()
