"""Shared budget regressions retained after retiring the v2 checklist workflow.

Discovery/repair/permission/recovery coverage lives in test_research_discovery.py.
"""
import pytest
from agent.schemas.research import ResearchRequest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from deep_research.execution import ResearchRuntimeService
from deep_research.repository import ResearchNotFoundError
from deep_research.repository import SQLiteResearchRepository
from deep_research.model_budget import completion_budget_scope, ResearchTokenBudgetExceeded
from tests.integration.test_research_discovery import service, approve, DiscoveryPlanner as TeamPlanner, DiscoveryModel as TeamModel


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


@pytest.mark.parametrize('always_invalid', [False, True])
@pytest.mark.parametrize('code', ['research_role_json_invalid', 'research_role_output_truncated', 'research_role_json_required'])
def test_reviewer_parse_failures_use_the_same_durable_protocol_limit(tmp_path, always_invalid, code):
    from deep_research.team import ResearchTeamProtocolError
    class BadAudit(TeamModel):
        audits = 0
        def json(self, role, instructions, data):
            if role == 'reviewer':
                self.audits += 1
                if always_invalid or self.audits == 1:
                    raise ResearchTeamProtocolError(code)
                assert data['json_protocol_recovery'] is True
            return super().json(role, instructions, data)
    model = BadAudit()
    runtime, job = service(tmp_path, model)
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert model.audits == (2 if always_invalid else 3)
        invalid = [s for s in repo.list_team_entities('agent_step', job.research_id) if s.action == 'invalid_verdict']
        assert len(invalid) == (2 if always_invalid else 1)
        if always_invalid:
            assert repo.get_job(job.research_id).error_code == 'research_review_protocol_invalid'
            with pytest.raises(ResearchNotFoundError):
                repo.get_report(job.research_id)
        else:
            assert repo.get_report(job.research_id).review_status == 'passed'
    finally:
        runtime.close()


@pytest.mark.parametrize('bad_binding', ['boolean_block', 'string_block', 'float_block', 'unread_evidence'])
def test_review_bindings_cannot_be_coerced_or_point_to_unread_evidence(tmp_path, bad_binding):
    class BadBindings(TeamModel):
        def json(self, role, instructions, data):
            verdict = super().json(role, instructions, data)
            if role == 'reviewer' and not data.get('protocol_error'):
                verdict['status'] = 'not_passed'
                evidence_ids = []
                if bad_binding == 'unread_evidence':
                    evidence_ids = ['unread-evidence']
                verdict['issues'] = [{'issue_id': 'issue-1', 'kind': 'citation', 'description': 'Check support.',
                    'suggestion': 'Use the read evidence.', 'block_ids': [{'boolean_block': False, 'string_block': '0', 'float_block': 0.0}.get(bad_binding, 0)],
                    'evidence_ids': evidence_ids}]
            elif role == 'reviewer':
                assert data['protocol_error']['code'] == 'research_review_invalid_bindings'
            return verdict
    runtime, job = service(tmp_path, BadBindings())
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_report(job.research_id).revision == 1
        assert len([s for s in repo.list_team_entities('agent_step', job.research_id) if s.action == 'invalid_verdict']) == 1
    finally:
        runtime.close()


@pytest.mark.parametrize('always_invalid', [False, True])
def test_repair_json_failures_are_charged_and_recover_without_an_extra_revision(tmp_path, always_invalid):
    from deep_research.team import ResearchTeamProtocolError
    class BadRepair(TeamModel):
        repairs = 0
        def json(self, role, instructions, data):
            if role == 'repair':
                self.repairs += 1
                if always_invalid or self.repairs == 1:
                    raise ResearchTeamProtocolError('research_role_json_invalid')
                assert data['json_protocol_recovery'] is True
                assert {b for issue in data['issues'] for b in issue['block_ids']} == {0}
            return super().json(role, instructions, data)
    model = BadRepair(reject=True)
    runtime, job = service(tmp_path, model)
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        if always_invalid:
            assert model.repairs == 6
            assert repo.get_job(job.research_id).error_code == 'research_repair_protocol_invalid'
            assert len(repo.list_team_entities('report_draft', job.research_id)) == 1
        else:
            assert model.repairs == 2 and repo.get_report(job.research_id).revision == 2
    finally:
        runtime.close()


@pytest.mark.parametrize('stop_after', ['search', 'finish'])
def test_repair_restart_restores_search_or_replays_saved_finish(tmp_path, monkeypatch, stop_after):
    class ProcessStopped(BaseException):
        pass
    class SearchRepair(TeamModel):
        def json(self, role, instructions, data):
            if role == 'repair' and stop_after == 'search':
                candidates = [o for o in data['observations'] if 'candidates_not_evidence' in o]
                if not candidates:
                    return {'action': 'search', 'query': 'native permission access procedure'}
                if not any('evidence' in o for o in data['observations']):
                    row = candidates[-1]['candidates_not_evidence'][0]
                    return {'action': 'read', 'doc_id': row['doc_id'], 'locator': row['locator']}
            return super().json(role, instructions, data)
    runtime, job = service(tmp_path, SearchRepair(reject=True))
    repo = runtime.control_plane.repository
    save = repo.save_team_entity
    tool = runtime.team._tool
    def save_then_stop(kind, entity_id, item):
        result = save(kind, entity_id, item)
        if stop_after == 'finish' and kind == 'agent_step' and item.role == 'repair' and item.detail.get('action') == 'finish':
            raise ProcessStopped()
        return result
    def search_then_stop(context, agent_id, role, task_id, action, *args):
        result = tool(context, agent_id, role, task_id, action, *args)
        if role == 'repair' and action == 'search':
            raise ProcessStopped()
        return result
    monkeypatch.setattr(repo, 'save_team_entity', save_then_stop)
    monkeypatch.setattr(runtime.team, '_tool', search_then_stop)
    approve(runtime, job)
    try:
        with pytest.raises(ProcessStopped):
            runtime.scan_once()
    finally:
        runtime.close()
    model = SearchRepair(follow=False)
    resumed = ResearchRuntimeService.from_local_catalog(database_path=tmp_path / 'research.db',
        documents_dir=tmp_path / 'documents', planner=TeamPlanner(), team_model=model)
    try:
        resumed.scan_once()
        repo = resumed.control_plane.repository
        assert repo.get_report(job.research_id).revision == 2
        steps = repo.list_team_entities('agent_step', job.research_id)
        if stop_after == 'finish':
            assert not any(role == 'repair' for role, _ in model.calls)
        else:
            assert sum(s.role == 'repair' and s.action == 'search' for s in steps) == 1
            assert sum(s.role == 'repair' and s.action == 'read' for s in steps) == 1
    finally:
        resumed.close()


@pytest.mark.parametrize('kind', ['tokens', 'actions'])
def test_budget_reservations_are_atomic_across_repository_connections(tmp_path, kind):
    from deep_research.team_contracts import AgentStep
    from agent.schemas.research import ResearchJob
    repositories = [SQLiteResearchRepository(tmp_path / 'shared.db') for _ in range(2)]
    repositories[0].create_job(ResearchJob(research_id='research-race', user_id='alice',
        request=ResearchRequest(query='Check current permissions.', source_scope={'document_ids': ['alpha']})))
    barrier = Barrier(2)
    def reserve(index):
        barrier.wait(timeout=5)
        repo = repositories[index]
        try:
            if kind == 'tokens':
                repo.reserve_model_tokens('research-race', 700, 1000)
            else:
                repo.reserve_team_action(AgentStep(step_id=f'action-{index}', research_id='research-race',
                    agent_id=f'agent-{index}', role='explorer', action='read'), 1, 1)
            return True
        except (ResearchTokenBudgetExceeded, RuntimeError) as exc:
            assert str(exc) in {'research_completion_budget_exceeded', 'research_tool_budget_exceeded'}
            return False
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sum(pool.map(reserve, [0, 1])) == 1
        if kind == 'tokens':
            assert repositories[0].model_tokens_used('research-race') == 700
        else:
            assert len(repositories[0].list_team_entities('agent_step', 'research-race')) == 1
    finally:
        for repo in repositories:
            repo.close()
