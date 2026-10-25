"""Discovery workflow acceptance with injected roles, real SQLite/tools/graph."""
import json
import re
from pathlib import Path

import pytest
from agent.schemas.research import ResearchRequest, ResearchPlan, ResearchTask, ResearchBudget
from deep_research.execution import ResearchRuntimeService
from deep_research.repository import ResearchNotFoundError


class DiscoveryPlanner:
    def create_plan(self, request, manifest, *, version=1):
        return ResearchPlan(research_id=manifest.research_id, version=version, execution_mode='discovery',
            objective=request.query, manifest_hash=manifest.manifest_hash, source_scope=request.source_scope,
            report_spec=request.report_spec,
            source_files=[{'doc_id': d.doc_id, 'title': d.title, 'version': d.version} for d in manifest.documents],
            budget=ResearchBudget(max_tasks=6, max_actions=60, max_tool_calls=60, max_agent_iterations=6),
            tasks=[ResearchTask(task_id='direction-1', question='Explore access behavior and relationships.',
                purpose='Investigate the topic without assumed answers.', source_ids=['alpha'], hypotheses=['Does another source explain the mechanism?'])])


def chapter(evidence, text='Current permission is required.', section='analysis'):
    return {'title': 'Access findings', 'section': section, 'markdown': text,
        'claims': [{'claim_id': 'local-1', 'text': text, 'statement': text, 'kind': 'direct',
            'supports': [{'evidence_id': evidence['evidence_id'], 'quote': 'Current permission is required.'}]}],
        'uncertainties': [], 'leads': []}


class DiscoveryModel:
    def __init__(self, follow=True, reject=False):
        self.calls = []
        self.follow, self.reject = follow, reject

    def json(self, role, instructions, data):
        self.calls.append((role, data))
        if role == 'explorer':
            if not data['observations'] and not data['evidence']:
                return {'action': 'search', 'query': 'permission'}
            if not data['evidence']:
                candidate = data['observations'][-1]['candidates_not_evidence'][0]
                return {'action': 'read', 'doc_id': candidate['doc_id'], 'locator': candidate['locator']}
            result = chapter(data['evidence'][0])
            if data['task']['task_id'] == 'direction-1':
                result['leads'] = [{'question': 'Investigate the linked access implementation.', 'source_ids': ['beta'],
                    'reason': 'A related authorized source may qualify the initial explanation.',
                    'expected_gain': 'Check whether the access conditions change across sources.', 'method': 'Compare linked original'}]
            return {'action': 'finish', 'chapter': result}
        if role == 'coordinator':
            if data.get('phase') != 'exploration_decision':
                return {'approved': True, 'issues': []}
            count = len([d for r, d in self.calls if r == 'coordinator' and d.get('phase') == 'exploration_decision'])
            if self.follow and count == 1:
                return {'action': 'dispatch', 'reason': 'The linked source can qualify the research conclusion.', 'tasks': [{
                    'task_id': 'proposed', 'question': 'Investigate the linked access implementation.',
                    'purpose': 'Follow a newly discovered relationship.', 'source_ids': ['beta'],
                    'continuation_reason': 'Related source discovered during research.', 'expected_gain': 'Check cross-source conditions.',
                    'method': 'Compare linked original'}]}
            return {'action': 'stop', 'reason': 'Evidence is sufficient for the current scoped conclusion; remaining branches have low gain.', 'tasks': []}
        if role == 'synthesis':
            return {'chapters': [chapter(data['evidence'][0], section='summary'),
                                 chapter(data['evidence'][0], section='limitations')]}
        if role == 'reviewer':
            reject = self.reject and len([r for r, _ in self.calls if r == 'reviewer']) == 1
            claims = {c['claim_id']: c for c in data['atomic_claims']}
            return {'status': 'not_passed' if reject else 'passed',
                'checked_citation_numbers': sorted(set(map(int, re.findall(r'\[(\d+)\]', data['report_markdown'])))),
                'checked_block_ids': [b['block_id'] for b in data['report_blocks']],
                'assertion_checks': [{'assertion_id': t['assertion_id'], 'verdict': 'supported', 'claim_type': 'direct',
                    'evidence_ids': [s['evidence_id'] for s in claims[t['assertion_id']]['supports']],
                    'supporting_quotes': {s['evidence_id']: s['quote'] for s in claims[t['assertion_id']]['supports']},
                    'rationale': 'The permission condition is explicit in the original.', 'scope_note': 'Examined access source.',
                    'counterevidence_checked': 'No additional guarantee is asserted.'} for t in data['assertion_targets']],
                'coverage_checks': [], 'issues': [{'issue_id': 'scope', 'kind': 'unsupported', 'description': 'Clarify this statement.',
                    'suggestion': 'Preserve the precise original condition.', 'block_ids': [0]}] if reject else [],
                'full_text_review': {'checked_block_ids': [b['block_id'] for b in data['report_blocks']],
                    'unmarked_claims': [], 'compound_claims': [], 'consistency_issues': [],
                    'user_goal_assessment': 'The direction is addressed without treating hypotheses as required answers.',
                    'scope_assessment': 'Conclusions stay inside the examined source scope.'}}
        if role == 'repair':
            source = data['evidence'][0]
            text = 'Current permission is required. [1]'
            claim = chapter(source)['claims'][0]
            return {'action': 'finish', 'edits': [{'block_id': 0, 'replacement': text, 'claims': [claim]}]}
        raise AssertionError(role)


def service(tmp_path, model=None, planner=None):
    docs = tmp_path / 'documents'
    docs.mkdir()
    for name in ['alpha', 'beta']:
        (docs / (name + '.json')).write_text(json.dumps({'doc_id': name, 'title': name,
            'content': 'Current permission is required. This source describes a scoped access procedure.'}), encoding='utf-8')
    runtime = ResearchRuntimeService.from_local_catalog(database_path=tmp_path / 'research.db', documents_dir=docs,
        planner=planner or DiscoveryPlanner(), team_model=model or DiscoveryModel())
    job = runtime.control_plane.create_job(ResearchRequest(query='Explore documented access relationships.',
        source_scope={'document_ids': ['alpha', 'beta']}), user_id='alice')
    return runtime, job


def approve(runtime, job):
    plan = runtime.control_plane.get_plan(job.research_id)
    runtime.control_plane.approve_job(job.research_id, plan_version=plan.version, manifest_hash=plan.manifest_hash, approved_by='alice')


def test_discovered_cross_file_branch_chapter_authorship_review_and_release(tmp_path):
    model = DiscoveryModel()
    runtime, job = service(tmp_path, model)
    try:
        assert not model.calls
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_job(job.research_id).status == 'completed'
        report = repo.get_report(job.research_id)
        assert report.atomic_claims and report.review_status == 'passed'
        assert any(e.doc_id == 'beta' for e in repo.list_evidence(job.research_id))
        assert len([r for r, _ in model.calls if r == 'synthesis']) == 1
        assert all(not t.acceptance_criteria for t in runtime.control_plane.get_plan(job.research_id).tasks)
        assert all(report.markdown[c.start:c.end] == c.text for c in report.atomic_claims)
        assert all('criteria' not in data for role, data in model.calls if role == 'reviewer')
        assert len(repo.agent_meter_summary(job.research_id)) >= 4
    finally:
        runtime.close()


def test_repair_rebinds_changed_claims_and_requires_a_fresh_atomic_review(tmp_path):
    runtime, job = service(tmp_path, DiscoveryModel(reject=True))
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_job(job.research_id).status == 'completed'
        assert [r.status for r in repo.list_team_entities('report_review', job.research_id)] == ['not_passed', 'passed']
        assert repo.get_report(job.research_id).revision == 2
    finally:
        runtime.close()


def test_out_of_catalog_branch_cannot_expand_authorization(tmp_path):
    class EscapingModel(DiscoveryModel):
        def json(self, role, instructions, data):
            result = super().json(role, instructions, data)
            if role == 'coordinator' and result.get('action') == 'dispatch':
                result['tasks'][0]['source_ids'] = ['outside']
            return result
    runtime, job = service(tmp_path, EscapingModel())
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_job(job.research_id).status == 'failed'
        with pytest.raises(ResearchNotFoundError):
            repo.get_report(job.research_id)
    finally:
        runtime.close()


def test_repaired_scoped_unknown_cannot_keep_a_complete_result_label(tmp_path):
    class UnknownRepair(DiscoveryModel):
        def json(self, role, instructions, data):
            result = super().json(role, instructions, data)
            if role == 'repair':
                text = 'Exact access timing remains unconfirmed within the examined sources.'
                result['edits'][0].update(replacement=text, claims=[{
                    'claim_id': 'unknown-1', 'text': text, 'statement': text, 'kind': 'unconfirmed',
                    'reasoning_basis': 'The examined permission passage does not establish a time bound.', 'supports': []}])
            return result
    runtime, job = service(tmp_path, UnknownRepair(follow=False, reject=True))
    try:
        approve(runtime, job)
        runtime.scan_once()
        report = runtime.control_plane.repository.get_report(job.research_id)
        assert report.revision == 2 and report.result_status == 'degraded'
        assert report.atomic_claims[0].kind == 'unconfirmed'
    finally:
        runtime.close()


def test_repair_can_expand_paragraphs_and_rebase_untouched_claims(tmp_path):
    class ExpandingRepair(DiscoveryModel):
        def json(self, role, instructions, data):
            result = super().json(role, instructions, data)
            if role == 'repair':
                assert data['citation_map'][0]['number'] == 1
                first = 'Current permission is required.'
                second = 'This source describes a scoped access procedure.'
                source = data['evidence'][0]
                result['edits'][0].update(replacement=first + ' [1]\n\n' + second + ' [1]', claims=[
                    chapter(source)['claims'][0],
                    {'claim_id': 'local-2', 'text': second, 'statement': second, 'kind': 'direct',
                     'supports': [{'evidence_id': source['evidence_id'], 'quote': second}]}])
            return result
    runtime, job = service(tmp_path, ExpandingRepair(follow=False, reject=True))
    try:
        approve(runtime, job)
        runtime.scan_once()
        report = runtime.control_plane.repository.get_report(job.research_id)
        assert report.revision == 2 and len(report.atomic_claims) == 4
        assert all(report.markdown[c.start:c.end] == c.text for c in report.atomic_claims)
        assert len(runtime.control_plane.repository.list_team_entities('report_review', job.research_id)) == 2
    finally:
        runtime.close()


@pytest.mark.parametrize('defect', ['missing_audit', 'unmarked_fact', 'compound', 'false_pass', 'coordinator_reject'])
def test_review_and_release_boundaries_cannot_be_bypassed(tmp_path, defect):
    class DefectiveModel(DiscoveryModel):
        def json(self, role, instructions, data):
            result = super().json(role, instructions, data)
            if role == 'reviewer':
                if defect == 'missing_audit':
                    result['assertion_checks'] = []
                elif defect == 'unmarked_fact':
                    result['full_text_review']['unmarked_claims'] = [{'block_id': 0, 'description': 'Unmarked factual conclusion.', 'suggestion': 'Bind an atomic claim.'}]
                elif defect == 'compound':
                    result['full_text_review']['compound_claims'] = [data['atomic_claims'][0]['claim_id']]
                elif defect == 'false_pass':
                    result['assertion_checks'][0]['verdict'] = 'contradicted'
            if role == 'coordinator' and data.get('phase') != 'exploration_decision' and defect == 'coordinator_reject':
                result = {'approved': False, 'issues': ['The report is not ready for release.']}
            return result
    runtime, job = service(tmp_path, DefectiveModel(follow=False))
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_job(job.research_id).status == 'failed'
        with pytest.raises(ResearchNotFoundError):
            repo.get_report(job.research_id)
    finally:
        runtime.close()


def test_duplicate_branch_without_new_evidence_stops_instead_of_looping(tmp_path):
    class RepeatingModel(DiscoveryModel):
        def json(self, role, instructions, data):
            result = super().json(role, instructions, data)
            if role == 'coordinator' and data.get('phase') == 'exploration_decision':
                first = data['initial_directions'][0]
                return {'action': 'dispatch', 'reason': 'Repeat exploration.', 'tasks': [{
                    'question': first['question'], 'purpose': first['purpose'], 'source_ids': first['source_ids'],
                    'method': first['method'], 'continuation_reason': 'No new evidence yet.', 'expected_gain': 'Check again.'}]}
            return result
    model = RepeatingModel()
    runtime, job = service(tmp_path, model)
    try:
        approve(runtime, job)
        runtime.scan_once()
        assert runtime.control_plane.repository.get_job(job.research_id).status == 'completed'
        assert len([r for r, _ in model.calls if r == 'explorer']) == 6  # New initial evidence permits one continuation, not an endless retry.
        assert any(s.action == 'branch_skipped' for s in runtime.control_plane.repository.list_team_entities('agent_step', job.research_id))
    finally:
        runtime.close()


def test_runtime_word_counter_overrides_a_false_model_pass(tmp_path):
    runtime, job = service(tmp_path, DiscoveryModel(follow=False))
    try:
        plan = runtime.control_plane.get_plan(job.research_id)
        from agent.schemas.research import ResearchPlanRevisionRequest
        revision = runtime.control_plane.revise_plan(job.research_id, ResearchPlanRevisionRequest(base_version=plan.version,
            objective=plan.objective, tasks=plan.tasks, report_spec=plan.report_spec.model_copy(update={'max_words': 1})), revised_by='alice')
        approve(runtime, job)
        runtime.scan_once()
        reviews = runtime.control_plane.repository.list_team_entities('report_review', job.research_id)
        assert reviews and all(r.status == 'not_passed' for r in reviews)
    finally:
        runtime.close()


def test_human_budget_revision_is_versioned_and_applied_to_stage_runtime(tmp_path):
    from agent.schemas.research import ResearchPlanRevisionRequest
    runtime, job = service(tmp_path, DiscoveryModel(follow=False))
    try:
        plan = runtime.control_plane.get_plan(job.research_id)
        budget = plan.budget.model_copy(update={'max_stage_tokens': 12000, 'max_coordination_rounds': 2})
        revised = runtime.control_plane.revise_plan(job.research_id, ResearchPlanRevisionRequest(
            base_version=plan.version, objective=plan.objective, tasks=plan.tasks, report_spec=plan.report_spec,
            budget=budget), revised_by='alice')
        assert revised.version == 2 and revised.budget.max_coordination_rounds == 2
        approve(runtime, job)
        runtime.scan_once()
        meter = next(m for m in runtime.control_plane.repository.agent_meter_summary(job.research_id) if m['role'] == 'explorer')
        assert meter['allowance'] == 12000
    finally:
        runtime.close()


def test_cancellation_during_final_check_cannot_release(tmp_path):
    class CancellingModel(DiscoveryModel):
        runtime = None
        rid = None
        def json(self, role, instructions, data):
            result = super().json(role, instructions, data)
            if role == 'coordinator' and data.get('phase') != 'exploration_decision':
                self.runtime.control_plane.cancel_job(self.rid)
            return result
    model = CancellingModel(follow=False)
    runtime, job = service(tmp_path, model)
    model.runtime, model.rid = runtime, job.research_id
    try:
        approve(runtime, job)
        runtime.scan_once()
        assert runtime.control_plane.repository.get_job(job.research_id).status == 'cancelled'
        with pytest.raises(ResearchNotFoundError):
            runtime.control_plane.repository.get_report(job.research_id)
    finally:
        runtime.close()


def test_recovery_reuses_chapters_and_hash_bound_review_after_interruption(tmp_path):
    class Interrupted(BaseException):
        pass
    model = DiscoveryModel(follow=False)
    runtime, job = service(tmp_path, model)
    repo = runtime.control_plane.repository
    original = repo.save_team_entity
    def interrupt(kind, *args):
        if kind == 'report_review':
            raise Interrupted()
        return original(kind, *args)
    try:
        approve(runtime, job)
        repo.save_team_entity = interrupt
        with pytest.raises(Interrupted):
            runtime.scan_once()
        count = len(model.calls)
        repo.save_team_entity = original
        runtime.scan_once()
        assert repo.get_job(job.research_id).status == 'completed'
        assert len([r for r, _ in model.calls if r == 'reviewer']) == 1
        assert len(model.calls) == count + 1  # Only final coordinator, not repeated research/writing.
    finally:
        runtime.close()


def test_published_atomic_claim_set_cannot_reuse_a_review_after_mutation(tmp_path):
    runtime, job = service(tmp_path, DiscoveryModel(follow=False))
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        report = repo.get_report(job.research_id)
        with pytest.raises(Exception, match='bound_review'):
            repo.save_report(report.model_copy(update={'atomic_claims': report.atomic_claims[:1]}))
    finally:
        runtime.close()


@pytest.mark.parametrize('phase', ['branch', 'synthesis', 'repair'])
def test_partial_stage_recovery_keeps_dispatch_and_replays_paid_output(tmp_path, phase):
    class Interrupted(BaseException):
        pass
    model = DiscoveryModel(follow=phase == 'branch', reject=phase == 'repair')
    runtime, job = service(tmp_path, model)
    repo = runtime.control_plane.repository
    original = repo.save_team_entity
    interrupted = False
    def interrupt(kind, entity_id, item):
        nonlocal interrupted
        target = ((phase == 'branch' and kind == 'chapter_package' and item.task_id.startswith('branch-'))
                  or (phase == 'synthesis' and kind == 'chapter_package' and item.task_id == 'synthesis' and item.section == 'limitations')
                  or (phase == 'repair' and kind == 'report_draft' and item.revision == 2))
        if target and not interrupted:
            interrupted = True
            raise Interrupted()
        return original(kind, entity_id, item)
    try:
        approve(runtime, job)
        repo.save_team_entity = interrupt
        with pytest.raises(Interrupted):
            runtime.scan_once()
        before = {role: len([r for r, _ in model.calls if r == role]) for role in ['explorer', 'synthesis', 'repair']}
        repo.save_team_entity = original
        runtime.scan_once()
        assert repo.get_job(job.research_id).status == 'completed'
        for role in ['explorer', 'synthesis', 'repair']:
            if before[role]:
                assert len([r for r, _ in model.calls if r == role]) == before[role]
        if phase == 'branch':
            assert any(c.task_id.startswith('branch-') for c in repo.list_team_entities('chapter_package', job.research_id))
    finally:
        runtime.close()


def test_long_review_batches_claims_and_still_reviews_the_entire_final_text(tmp_path):
    class BatchPlanner(DiscoveryPlanner):
        def create_plan(self, *args, **kwargs):
            plan = super().create_plan(*args, **kwargs)
            plan.budget.max_review_batch_claims = 1
            return plan
    class BatchModel(DiscoveryModel):
        def json(self, role, instructions, data):
            if role == 'reviewer' and data.get('phase') == 'atomic_batch':
                data = {**data, 'report_markdown': '\n\n'.join(b['text'] for b in data['report_blocks'])}
            return super().json(role, instructions, data)
    model = BatchModel(follow=False)
    runtime, job = service(tmp_path, model, BatchPlanner())
    try:
        approve(runtime, job)
        runtime.scan_once()
        assert runtime.control_plane.repository.get_job(job.research_id).status == 'completed'
        batches = [d for r, d in model.calls if r == 'reviewer' and d.get('phase') == 'atomic_batch']
        full = [d for r, d in model.calls if r == 'reviewer' and d.get('phase') == 'whole_report_review']
        assert len(batches) == 3 and len(full) == 1
        assert all(len(d['atomic_claims']) == 1 for d in batches)
        assert '## Summary' in full[0]['report_markdown']
        assert len(full[0]['atomic_claims']) == 3
        assert all(c['text'] and c['end'] > c['start'] for c in full[0]['atomic_claims'])
    finally:
        runtime.close()


def test_stagnation_stops_new_methods_after_no_original_evidence_gain(tmp_path):
    class StagnantPlanner(DiscoveryPlanner):
        def create_plan(self, *args, **kwargs):
            plan = super().create_plan(*args, **kwargs)
            plan.budget.max_coordination_rounds = 5
            plan.budget.max_stagnant_rounds = 1
            return plan
    class StagnantModel(DiscoveryModel):
        def json(self, role, instructions, data):
            result = super().json(role, instructions, data)
            if role == 'coordinator' and data.get('phase') == 'exploration_decision':
                return {'action': 'dispatch', 'reason': 'Compare a second method.', 'tasks': [{
                    'question': 'Revisit the same access source.', 'purpose': 'Check another method.', 'source_ids': ['alpha'],
                    'method': 'Different exploratory approach', 'continuation_reason': 'Check interpretation.', 'expected_gain': 'Potential qualifier.'}]}
            return result
    runtime, job = service(tmp_path, StagnantModel(), StagnantPlanner())
    try:
        approve(runtime, job)
        runtime.scan_once()
        report = runtime.control_plane.repository.get_report(job.research_id)
        assert report.exploration_stop_reason == 'no_new_evidence'
    finally:
        runtime.close()


def test_tool_failures_and_duration_are_runtime_attributed(tmp_path):
    class LocatorModel(DiscoveryModel):
        bad = False
        def json(self, role, instructions, data):
            if role == 'explorer' and not data['evidence'] and any('tool_error' in o for o in data['observations']):
                self.calls.append((role, data))
                candidate = next(o['candidates_not_evidence'][0] for o in data['observations'] if 'candidates_not_evidence' in o)
                return {'action': 'read', 'doc_id': candidate['doc_id'], 'locator': candidate['locator']}
            result = super().json(role, instructions, data)
            if role == 'explorer' and result.get('action') == 'read' and not self.bad:
                result['locator'] = 'line:9999-10000'
                self.bad = True
            return result
    runtime, job = service(tmp_path, LocatorModel(follow=False))
    try:
        approve(runtime, job)
        runtime.scan_once()
        assert runtime.control_plane.repository.get_job(job.research_id).status == 'completed'
        meter = next(m for m in runtime.control_plane.repository.agent_meter_summary(job.research_id) if m['role'] == 'explorer')
        assert meter['tool_calls'] == 3 and meter['tool_failures'] == 1
        assert meter['tool_duration_ms'] >= 0 and meter['charged_tool_cost'] is None
    finally:
        runtime.close()


def test_independent_researchers_really_overlap_and_keep_context_and_meter_identity(tmp_path, monkeypatch):
    from threading import Barrier, get_ident
    from contextvars import ContextVar
    from types import SimpleNamespace
    import requests
    from deep_research.model_budget import post_completion
    marker = ContextVar('discovery-test-actor', default=None)
    barrier = Barrier(2)
    threads = set()
    class ParallelPlanner(DiscoveryPlanner):
        def create_plan(self, *args, **kwargs):
            plan = super().create_plan(*args, **kwargs)
            plan.tasks.append(plan.tasks[0].model_copy(update={'task_id': 'direction-2', 'source_ids': ['beta']}))
            return plan
    class ParallelModel(DiscoveryModel):
        def json(self, role, instructions, data):
            assert marker.get() == 'alice'
            if role == 'explorer' and not data['observations'] and not data['evidence']:
                threads.add(get_ident())
                barrier.wait(timeout=5)
            post_completion('https://model.test', 'test', {'max_tokens': 128, 'messages': []}, 1)
            return super().json(role, instructions, data)
    monkeypatch.setattr(requests.Session, 'post', lambda *args, **kwargs: SimpleNamespace(status_code=200,
        raise_for_status=lambda: None, json=lambda: {'choices': [], 'usage': {'completion_tokens': 2, 'prompt_tokens': 3,
            'completion_tokens_details': {'reasoning_tokens': 1}}}))
    model = ParallelModel(follow=False)
    runtime, job = service(tmp_path, model, ParallelPlanner())
    token = marker.set('alice')
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_job(job.research_id).status == 'completed' and len(threads) == 2
        assert repo.model_tokens_used(job.research_id) == 2 * len(model.calls)
        meters = repo.agent_meter_summary(job.research_id)
        assert sum(m['reported_completion_tokens'] for m in meters) == 2 * len(model.calls)
        assert len([m for m in meters if m['role'] == 'explorer' and m['model_calls']]) == 2
    finally:
        marker.reset(token)
        runtime.close()


def test_current_source_drift_before_review_stops_publication(tmp_path):
    model = DiscoveryModel(follow=False)
    runtime, job = service(tmp_path, model)
    def drift(rid, stage):
        if stage == 'checkpoint:review_report':
            source = tmp_path / 'documents/alpha.json'
            value = json.loads(source.read_text(encoding='utf-8'))
            value['content'] = 'A changed source body.'
            source.write_text(json.dumps(value), encoding='utf-8')
    runtime.team_runtime.stage_hook = drift
    try:
        approve(runtime, job)
        runtime.scan_once()
        assert runtime.control_plane.repository.get_job(job.research_id).status == 'failed'
        with pytest.raises(ResearchNotFoundError):
            runtime.control_plane.repository.get_report(job.research_id)
    finally:
        runtime.close()


def test_model_planning_uses_catalogue_directions_without_mandatory_answers(tmp_path, monkeypatch):
    from deep_research.planner import ModelResearchPlanner
    model = ModelResearchPlanner(api_base='https://model.test', api_key='test', model='test')
    inputs = []
    def completion(payload):
        inputs.append(payload)
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'tasks': [
            {'task_id': f'direction-{i}', 'question': ('Investigate how source access permissions constrain evidence.' if i == 1 else 'Trace retrieval ranking tradeoffs and uncertainty.'), 'purpose': 'Discover conditions and uncertainty.',
             'source_numbers': [i], 'dependencies': [], 'hypotheses': ['A relationship may exist.']} for i in [1, 2]]})}}]}
    monkeypatch.setattr(model, '_chat', completion)
    runtime, job = service(tmp_path)
    try:
        request = job.request
        manifest = runtime.control_plane.get_manifest(job.research_id)
        plan = model.create_plan(request, manifest)
        assert plan.execution_mode == 'discovery' and all(not t.acceptance_criteria for t in plan.tasks)
        assert all(t.hypotheses for t in plan.tasks)
        assert len(json.loads(inputs[0]['messages'][1]['content'])['files']) == 2
    finally:
        runtime.close()


def test_failed_branch_is_distinct_from_scope_unknown_and_marks_partial_delivery_degraded(tmp_path):
    class PartialPlanner(DiscoveryPlanner):
        def create_plan(self, *args, **kwargs):
            plan = super().create_plan(*args, **kwargs)
            plan.tasks.append(plan.tasks[0].model_copy(update={'task_id': 'direction-2', 'source_ids': ['beta']}))
            return plan
    class PartialModel(DiscoveryModel):
        def json(self, role, instructions, data):
            if role == 'explorer' and data['task']['task_id'] == 'direction-2':
                raise RuntimeError('Injected transport failure')
            return super().json(role, instructions, data)
    runtime, job = service(tmp_path, PartialModel(follow=False), PartialPlanner())
    try:
        approve(runtime, job)
        runtime.scan_once()
        report = runtime.control_plane.repository.get_report(job.research_id)
        assert report.result_status == 'degraded' and report.limitations
        results = runtime.control_plane.repository.list_team_entities('agent_result', job.research_id)
        failed = next(r for r in results if r.task_id == 'direction-2')
        assert failed.stop_reason == 'execution_failure'
        assert any(e.event_type == 'task_failed' for e in runtime.control_plane.repository.list_events(job.research_id))
    finally:
        runtime.close()
