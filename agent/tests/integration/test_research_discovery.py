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
    if section != 'analysis' and text == 'Current permission is required.':
        text = {'summary': 'The procedure requires current permission.',
                'limitations': 'The available text establishes a current permission requirement.'}[section]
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
            return {'chapters': [chapter(data['evidence'][0], 'The procedure requires current permission.', section='summary'),
                                 chapter(data['evidence'][0], 'The available text establishes a current permission requirement.', section='limitations')]}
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
                'full_text_review': {'checklist': {'objective': 'pass', 'scope': 'pass', 'material_conditions': 'pass'},
                    'checked_block_ids': [b['block_id'] for b in data['report_blocks']],
                    'unmarked_claims': [], 'compound_claims': [], 'consistency_issues': [],
                    'user_goal_assessment': 'The direction is addressed without treating hypotheses as required answers.',
                    'scope_assessment': 'Conclusions stay inside the examined source scope.'}}
        if role == 'repair':
            source = data['evidence'][0]
            text = 'Current permission is required. [1]'
            claim = chapter(source)['claims'][0]
            return {'action': 'finish', 'edits': [{'block_id': 0, 'replacement': text, 'claims': [claim]}]}
        raise AssertionError(role)


def service(tmp_path, model=None, planner=None, *, source_content=None):
    docs = tmp_path / 'documents'
    docs.mkdir()
    for name in ['alpha', 'beta']:
        (docs / (name + '.json')).write_text(json.dumps({'doc_id': name, 'title': name,
            'content': source_content or 'Current permission is required. This source describes a scoped access procedure.'}), encoding='utf-8')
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


@pytest.mark.parametrize("use_blocks", [False, True])
def test_repair_can_expand_paragraphs_and_rebase_untouched_claims(tmp_path, use_blocks):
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
                if use_blocks:
                    edit = result['edits'][0]
                    claims = edit.pop('claims')
                    edit.pop('replacement')
                    for claim in claims:
                        claim.pop('text')
                    edit['blocks'] = [{'text': text + ' [1]', 'claims': [claim]}
                                      for text, claim in zip((first, second), claims)]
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
        assert len([r for r, _ in model.calls if r == 'explorer']) == 3  # The verified range already covers the full document.
        assert any(s.action == 'branch_skipped' for s in runtime.control_plane.repository.list_team_entities('agent_step', job.research_id))
    finally:
        runtime.close()


def test_runtime_word_counter_overrides_a_false_model_pass(tmp_path):
    class Model(DiscoveryModel):
        def json(self, role, instructions, data):
            if data.get('phase') == 'short_report':
                self.calls.append((role, data))
                return {'chapters': [chapter(data['evidence'][0], section=section)
                                     for section in data['required_sections']]}
            return super().json(role, instructions, data)

    model = Model(follow=False)
    runtime, job = service(tmp_path, model)
    try:
        plan = runtime.control_plane.get_plan(job.research_id)
        from agent.schemas.research import ResearchPlanRevisionRequest
        revision = runtime.control_plane.revise_plan(job.research_id, ResearchPlanRevisionRequest(base_version=plan.version,
            objective=plan.objective, tasks=plan.tasks, report_spec=plan.report_spec.model_copy(update={'max_words': 1})), revised_by='alice')
        approve(runtime, job)
        runtime.scan_once()
        assert runtime.control_plane.get_job(job.research_id).error_code == 'research_report_word_limit_exceeded'
        assert not any(role == 'reviewer' for role, _ in model.calls)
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
        assert len([r for r, _ in model.calls if r == 'reviewer']) == 2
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


@pytest.mark.parametrize('batch_finds_issue', [False, True])
def test_long_review_batches_claims_and_still_reviews_the_entire_final_text(tmp_path, batch_finds_issue):
    class BatchPlanner(DiscoveryPlanner):
        def create_plan(self, *args, **kwargs):
            plan = super().create_plan(*args, **kwargs)
            plan.budget.max_review_batch_claims = 1
            return plan
    class BatchModel(DiscoveryModel):
        found_issue = False

        def json(self, role, instructions, data):
            if role == 'reviewer' and data.get('phase') == 'atomic_batch':
                data = {**data, 'report_markdown': '\n\n'.join(b['text'] for b in data['report_blocks'])}
            verdict = super().json(role, instructions, data)
            if (batch_finds_issue and role == 'reviewer' and data.get('phase') == 'atomic_batch'
                    and data['assertion_targets'][0]['block_id'] == 0 and not self.found_issue):
                self.found_issue = True
                verdict.update(status='not_passed', issues=[{'issue_id': 'batch-issue', 'kind': 'unsupported',
                    'description': 'Clarify the condition.', 'suggestion': 'Use the exact condition.', 'block_ids': [0]}])
            return verdict
    model = BatchModel(follow=False)
    runtime, job = service(tmp_path, model, BatchPlanner())
    try:
        approve(runtime, job)
        runtime.scan_once()
        assert runtime.control_plane.repository.get_job(job.research_id).status == 'completed'
        batches = [d for r, d in model.calls if r == 'reviewer' and d.get('phase') == 'atomic_batch']
        full = [d for r, d in model.calls if r == 'reviewer' and d.get('phase') == 'whole_report_review']
        assert len(batches) == (6 if batch_finds_issue else 3)
        assert len(full) == (2 if batch_finds_issue else 1)
        if batch_finds_issue:
            reviews = runtime.control_plane.repository.list_team_entities('report_review', job.research_id)
            assert [r.status for r in reviews] == ['not_passed', 'passed']
            assert any(i.issue_id == 'batch-issue' for i in reviews[0].issues)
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
                    'method': 'Different exploratory approach', 'continuation_reason': 'Check interpretation.', 'expected_gain': 'Potential qualifier.',
                    'reuse_evidence_ids': [data['journal']['sources'][0]['evidence_id']]}]}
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


def test_exploration_and_synthesis_recover_with_specific_feedback(tmp_path):
    class ContractModel(DiscoveryModel):
        def json(self, role, instructions, data):
            if role == 'explorer':
                if not data['observations'] and not data['evidence']:
                    return {'action': 'read', 'doc_id': 'alpha', 'locator': {'start': 1, 'end': 10}}
                if not data['evidence']:
                    assert data['observations'][-1]['tool_error']['code'] == 'research_read_locator_invalid'
                    return {'action': 'read', 'doc_id': 'alpha', 'locator': {'line': {'start': 1, 'end': 10}}}
                result = chapter(data['evidence'][0])
                if data['previous_rejected_chapter'] is None:
                    result['claims'][0]['text'] = 'Not present in the Markdown.'
                else:
                    feedback = data['observations'][-1]
                    assert feedback['claim_index'] == 1
                    assert feedback['field'] == 'text' and '0 exact matches' in feedback['hint']
                    assert data['budget']['allowed_actions'] == ['finish']
                    result['claims'][0].pop('text')
                    result['claims'][0]['paragraph_index'] = 1
                return {'action': 'finish', 'chapter': result}
            if role == 'synthesis' and data['previous_delivery_error'] is None:
                assert 'section:"analysis"' not in instructions
                return {'chapters': [chapter(data['evidence'][0])]}
            if role == 'synthesis':
                assert data['previous_delivery_error']['code'] == 'research_synthesis_section_unexpected'
            return super().json(role, instructions, data)

    runtime, job = service(tmp_path, ContractModel(follow=False))
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_job(job.research_id).status == 'completed'
        assert repo.get_report(job.research_id).review_status == 'passed'
        feedback = [s.detail['code'] for s in repo.list_team_entities('agent_step', job.research_id)
                    if s.action == 'delivery_feedback']
        assert set(feedback) == {'research_claim_anchor_ambiguous', 'research_synthesis_section_unexpected'}
    finally:
        runtime.close()


def test_review_retries_boolean_counterevidence_with_typed_example(tmp_path):
    class AuditModel(DiscoveryModel):
        def json(self, role, instructions, data):
            result = super().json(role, instructions, data)
            if role == 'reviewer' and data.get('phase') == 'atomic_batch':
                assert 'counterevidence_checked must be a JSON string' in instructions
                if not data['protocol_attempt']:
                    result['assertion_checks'][0]['counterevidence_checked'] = False
                else:
                    feedback = data['protocol_error']
                    assert feedback['code'] == 'research_review_counterevidence_type'
                    assert feedback['field'] == 'assertion_checks[].counterevidence_checked'
                    assert 'JSON string' in feedback['hint']
            return result

    runtime, job = service(tmp_path, AuditModel(follow=False))
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_job(job.research_id).status == 'completed'
        assert repo.get_report(job.research_id).review_status == 'passed'
    finally:
        runtime.close()


def test_one_source_over_split_is_consolidated_without_losing_objective(tmp_path, monkeypatch):
    from deep_research.planner import ModelResearchPlanner

    runtime, job = service(tmp_path)
    model = ModelResearchPlanner(api_base='https://model.test', api_key='test', model='test')
    try:
        manifest = runtime.control_plane.get_manifest(job.research_id)
        manifest = manifest.model_copy(update={'documents': manifest.documents[:1]})

        def completion(payload):
            assert 'same passage' in payload['messages'][0]['content']
            tasks = [{'question': question, 'purpose': 'Check original evidence.', 'source_numbers': [1]}
                     for question in ('What is its purpose?', 'What is the maximum?')]
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'tasks': tasks})}}]}

        monkeypatch.setattr(model, '_chat', completion)
        tasks = model._team_tasks(job.request, manifest)
        assert len(tasks) == 1
        assert tasks[0].question == job.request.query
        assert tasks[0].source_ids == [manifest.documents[0].doc_id]
    finally:
        runtime.close()

@pytest.mark.parametrize('reuse', [False, True])
def test_fully_read_document_branch_requires_explicit_evidence_reuse(tmp_path, reuse):
    class Model(DiscoveryModel):
        def json(self, role, instructions, data):
            if role == 'explorer' and not data['evidence']:
                return {'action': 'read', 'doc_id': 'alpha', 'locator': 'line:1-10'}
            if role == 'coordinator' and data.get('phase') == 'exploration_decision':
                evidence = data['journal']['sources'][0]
                assert data['journal']['line_coverage'][0]['unread_ranges'] == []
                if not any(r == role and d.get('phase') == 'exploration_decision' for r, d in self.calls):
                    self.calls.append((role, data))
                    return {'action': 'dispatch', 'reason': 'Consider distinct analysis.', 'tasks': [{
                        'question': 'Explain the permission condition in context.', 'purpose': 'Analyse scope.',
                        'source_ids': ['alpha'], 'continuation_reason': 'Interpret the condition.',
                        'expected_gain': 'Clarify scope.', 'method': 'Scope analysis',
                        'reuse_evidence_ids': [evidence['evidence_id']] if reuse else []}]}
            return super().json(role, instructions, data)

    model = Model(follow=False)
    runtime, job = service(tmp_path, model)
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_job(job.research_id).status == 'completed'
        steps = repo.list_team_entities('agent_step', job.research_id)
        assert sum(s.action == 'read' and s.role == 'explorer' for s in steps) == 1
        assert any(s.action == 'branch_dispatch' for s in steps) == reuse
        assert any(s.detail.get('reason') == 'sources_already_read' for s in steps) == (not reuse)
    finally:
        runtime.close()


@pytest.mark.parametrize(('failed_role', 'stage'), [('reviewer', 'review_report'), ('synthesis', 'coordinator_synthesis')])
def test_transport_recovery_preserves_stage_and_execution_budget(tmp_path, failed_role, stage):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from requests.exceptions import ProxyError
    from agent.api.research_routes import (router, get_research_actor, get_research_access_policy,
                                          get_research_control_plane)

    class Model(DiscoveryModel):
        failed = False

        def json(self, role, instructions, data):
            if role == failed_role and not self.failed:
                self.failed = True
                raise ProxyError('Injected review transport disconnect')
            return super().json(role, instructions, data)

    model = Model(follow=False)
    runtime, job = service(tmp_path, model)
    try:
        approve(runtime, job)
        runtime.scan_once()
        plane = runtime.control_plane
        failed = plane.get_job(job.research_id)
        assert (failed.status, failed.failure_stage, failed.error_code) == ('failed', stage, 'ProxyError')
        initial = plane.repository.get_checkpoint(job.research_id)
        calls = len(model.calls)
        app = FastAPI()
        app.include_router(router)
        actor = 'other-user'
        app.dependency_overrides.update({get_research_control_plane: lambda: plane,
                                         get_research_actor: lambda: actor,
                                         get_research_access_policy: lambda: plane})
        path = f'/research/jobs/{job.research_id}/resume-review'
        with TestClient(app) as client:
            assert client.post(path).status_code == 404
            actor = 'alice'
            assert client.post(path).status_code == 200
            assert plane.get_job(job.research_id).execution_started_at == failed.execution_started_at
            assert client.post(path).status_code == 409
        runtime.scan_once()
        assert plane.get_job(job.research_id).status == 'completed'
        remaining_roles = ['reviewer', 'reviewer', 'coordinator']
        if failed_role == 'synthesis':
            remaining_roles.insert(0, 'synthesis')
        assert [role for role, _ in model.calls[calls:]] == remaining_roles
        if failed_role == 'reviewer':
            reviews = plane.repository.list_team_entities('report_review', job.research_id)
            assert [review.draft_id for review in reviews] == initial.entity_ids
    finally:
        runtime.close()


@pytest.mark.parametrize('mode', ['word_limit', 'duplicate_passage', 'lost_condition'])
def test_composition_uses_bound_short_report_before_review(tmp_path, mode):
    from agent.schemas.research import ResearchPlanRevisionRequest

    class Model(DiscoveryModel):
        def json(self, role, instructions, data):
            if role == 'synthesis' and data.get('phase') == 'short_report':
                self.calls.append((role, data))
                evidence = data['evidence'][0]
                analysis = chapter(evidence)
                atomic = analysis['claims'][0]
                if mode != 'lost_condition' or data['previous_delivery_error']:
                    if mode == 'lost_condition':
                        assert data['previous_delivery_error']['code'] == 'research_short_material_conditions_missing'
                    atomic.pop('supports')
                    finding = next(f for f in data['findings'] if mode != 'lost_condition' or f['conditions'])
                    atomic['reuse_claim_ids'] = [finding['finding_id']]
                return {'chapters': [
                    {'section': 'summary', 'title': 'Summary', 'markdown': 'Access conditions'},
                    analysis,
                    {'section': 'limitations', 'title': 'Scope', 'markdown': 'Scope limited.'}]}
            if role == 'synthesis' and mode == 'duplicate_passage':
                self.calls.append((role, data))
                text = 'The current permission requirement applies to the scoped access procedure.'
                return {'chapters': [chapter(data['evidence'][0], text, section=section)
                                     for section in ('summary', 'limitations')]}
            result = super().json(role, instructions, data)
            if mode == 'lost_condition' and role == 'explorer' and result.get('action') == 'finish':
                result['chapter']['claims'][0]['conditions'] = 'Use the current permission requirement.'
            return result

    model = Model(follow=False)
    runtime, job = service(tmp_path, model)
    try:
        plane = runtime.control_plane
        plan = plane.get_plan(job.research_id)
        if mode in {'word_limit', 'lost_condition'}:
            plane.revise_plan(job.research_id, ResearchPlanRevisionRequest(base_version=plan.version,
                objective=plan.objective, tasks=plan.tasks,
                report_spec=plan.report_spec.model_copy(update={'max_words': 10})), revised_by='alice')
        approve(runtime, job)
        runtime.scan_once()
        assert plane.get_job(job.research_id).status == 'completed'
        assert len([d for _, d in model.calls if d.get('phase') == 'short_report']) == (2 if mode == 'lost_condition' else 1)
        assert len([d for r, d in model.calls if r == 'reviewer']) == 2
    finally:
        runtime.close()


def test_append_branch_must_read_inside_verified_unread_range(tmp_path):
    class Model(DiscoveryModel):
        def json(self, role, instructions, data):
            if role == 'explorer' and not data['evidence']:
                if data['task']['task_id'] == 'direction-1':
                    return {'action': 'read', 'doc_id': 'alpha', 'locator': 'line:1-1'}
                assert data['unread_ranges'] == {'alpha': [[2, 2]]}
                locator = 'line:1-2' if not data['observations'] else 'line:2-2'
                return {'action': 'read', 'doc_id': 'alpha', 'locator': locator}
            if role == 'coordinator' and data.get('phase') == 'exploration_decision':
                if not any(r == role and d.get('phase') == 'exploration_decision' for r, d in self.calls):
                    self.calls.append((role, data))
                    return {'action': 'dispatch', 'reason': 'Read the remaining line.', 'tasks': [{
                        'question': 'What does the other passage require?', 'purpose': 'Check scope.',
                        'source_ids': ['alpha'], 'continuation_reason': 'Read the remaining range.',
                        'expected_gain': 'Check the other passage.', 'method': 'Original line read'}]}
            return super().json(role, instructions, data)

    runtime, job = service(tmp_path, Model(follow=False),
                           source_content='Current permission is required.\nCurrent permission is required.')
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_job(job.research_id).status == 'completed'
        steps = repo.list_team_entities('agent_step', job.research_id)
        assert any(s.detail.get('code') == 'research_branch_read_outside_unread_ranges' for s in steps)
        assert {s.detail['locator'] for s in steps if s.action == 'read' and s.role == 'explorer'} == {
            'line:1-1', 'line:2-2'}
    finally:
        runtime.close()

def test_synthesis_retries_only_invalid_section_and_keeps_valid_sibling(tmp_path):
    class Model(DiscoveryModel):
        def json(self, role, instructions, data):
            if role != 'synthesis':
                return super().json(role, instructions, data)
            self.calls.append((role, data))
            evidence = data['evidence'][0]
            if data['required_sections'] == ['summary', 'limitations']:
                bad = chapter(evidence, section='summary')
                bad['claims'][0].pop('text')
                bad['claims'][0]['paragraph_index'] = 2
                return {'chapters': [bad, chapter(evidence, section='limitations')]}
            assert data['required_sections'] == ['summary']
            assert set(data['previous_delivery_error']['sections']) == {'summary'}
            result = chapter(evidence, section='summary')
            claim = result.pop('claims')[0]
            claim.pop('text')
            claim.pop('supports')
            claim['reuse_claim_ids'] = [data['verified_findings'][0]['finding_id']]
            result['blocks'] = [{'text': result.pop('markdown'), 'claims': [claim]}]
            return {'chapters': [result]}

    model = Model(follow=False)
    runtime, job = service(tmp_path, model)
    try:
        approve(runtime, job)
        runtime.scan_once()
        assert runtime.control_plane.get_job(job.research_id).status == 'completed'
        packages = runtime.control_plane.repository.list_team_entities('chapter_package', job.research_id)
        assert sorted(c.section for c in packages) == ['analysis', 'limitations', 'summary']
    finally:
        runtime.close()


@pytest.mark.parametrize('first_reply', ['both_sections', 'one_section', 'mixed', 'renamed_echo'])
def test_normal_synthesis_accepts_requested_chapter_arrays(tmp_path, monkeypatch, first_reply):
    from deep_research.team import ResearchRoleModel

    simulated = DiscoveryModel(follow=False)
    model = ResearchRoleModel(api_base='https://model.test/v1', api_key='test', model='example-model')
    requested = []

    def chat(payload):
        role = payload['messages'][0]['content'].split()[4].rstrip('.')
        data = json.loads(payload['messages'][1]['content'])
        if role == 'synthesis':
            sections = data['required_sections']
            requested.append(sections)
            assert 'chapters' not in data and data['verified_findings']
            assert '"section": "analysis"' not in payload['messages'][0]['content']
            if len(requested) == 1 and first_reply in {'one_section', 'mixed'}:
                sections = sections[:1] + (['analysis'] if first_reply == 'mixed' else [])
            if len(requested) == 2:
                assert all('excerpt' not in source for source in data['evidence'])
            reply = [chapter(data['evidence'][0], section=section) for section in sections]
            if first_reply == 'renamed_echo' and len(requested) == 1:
                reply[0] = {**chapter(data['evidence'][0]), 'section': 'summary'}
            if first_reply == 'renamed_echo' and len(requested) == 2:
                assert data['previous_delivery_error']['code'] == 'research_synthesis_analysis_echo'
        else:
            reply = simulated.json(role, '', data)
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(reply)}}]}

    monkeypatch.setattr(model.client, '_chat', chat)
    runtime, job = service(tmp_path, model)
    try:
        approve(runtime, job)
        runtime.scan_once()
        assert runtime.control_plane.repository.get_report(job.research_id).review_status == 'passed'
        expected = [['summary', 'limitations']]
        if first_reply in {'one_section', 'mixed'}:
            expected.append(['limitations'])
        if first_reply == 'renamed_echo':
            expected.append(['summary'])
        assert requested == expected
    finally:
        runtime.close()


def test_synthesis_repairs_only_missing_statement_and_publishes(tmp_path):
    class Model(DiscoveryModel):
        def json(self, role, instructions, data):
            if role != 'synthesis':
                return super().json(role, instructions, data)
            self.calls.append((role, data))
            if data.get('phase') == 'synthesis_statement_repair':
                assert set(data) == {'phase', 'agent_id', 'task_id', 'targets', 'user_notes'}
                assert set(data['targets']) == {'summary:1.1', 'summary:1.2'}
                target = data['targets']['summary:1.1']
                assert (target['block_index'], target['claim_index']) == (0, 0)
                return {'statements': {key: item['findings'][0] for key, item in data['targets'].items()}}
            evidence = data['evidence'][0]
            if data['required_sections'] == ['limitations']:
                return {'chapters': [chapter(evidence, section='limitations')]}
            summary = chapter(evidence, section='summary')
            self.summary_text = summary.pop('markdown')
            summary['blocks'] = [{'text': self.summary_text, 'claims': [{
                'statement': ' ', 'reuse_claim_ids': [data['verified_findings'][0]['finding_id']],
            } for _ in range(2)]}]
            del summary['claims']
            return {'chapters': [summary]}

    model = Model(follow=False)
    runtime, job = service(tmp_path, model)
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_job(job.research_id).status == 'completed'
        packages = repo.list_team_entities('chapter_package', job.research_id)
        summary = next(package for package in packages if package.section == 'summary')
        assert summary.markdown == model.summary_text
        assert len(summary.claims) == 2 and all(claim.statement.strip() for claim in summary.claims)
        assert len([role for role, _ in model.calls if role == 'synthesis']) == 3
    finally:
        runtime.close()


@pytest.mark.parametrize('review_shape', ['shorter_quote', 'bound_id'])
def test_reviewer_can_reuse_bound_original_without_rebinding(tmp_path, review_shape):
    class Model(DiscoveryModel):
        def json(self, role, instructions, data):
            result = super().json(role, instructions, data)
            if role == 'reviewer':
                for check in result['assertion_checks']:
                    if review_shape == 'bound_id':
                        check['bound_evidence_ids'] = check.pop('evidence_ids')
                        check.pop('supporting_quotes')
                    else:
                        check['supporting_quotes'] = {eid: 'permission is required.'
                                                      for eid in check['supporting_quotes']}
            return result

    runtime, job = service(tmp_path, Model(follow=False))
    try:
        approve(runtime, job)
        runtime.scan_once()
        assert runtime.control_plane.get_job(job.research_id).status == 'completed'
        reviews = runtime.control_plane.repository.list_team_entities('report_review', job.research_id)
        assert len(reviews) == 1 and not reviews[0].issues
    finally:
        runtime.close()


@pytest.mark.parametrize('repair_shape', ['echoed_metadata', 'bound_claim'])
def test_repair_reuses_verified_supports_and_requires_a_fresh_review(tmp_path, repair_shape):
    class Model(DiscoveryModel):
        def json(self, role, instructions, data):
            result = super().json(role, instructions, data)
            if role == 'repair':
                edit = result['edits'][0]
                claim = edit['claims'][0]
                if repair_shape == 'bound_claim':
                    claim.pop('supports')
                    claim['reuse_claim_ids'] = [data['atomic_claims'][0]['claim_id']]
                else:
                    evidence = data['evidence'][0]
                    claim['supports'][0].update(doc_id=evidence['doc_id'], locator=evidence['locator'])
            return result

    runtime, job = service(tmp_path, Model(follow=False, reject=True))
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_job(job.research_id).status == 'completed'
        reviews = repo.list_team_entities('report_review', job.research_id)
        assert [review.status for review in reviews] == ['not_passed', 'passed']
    finally:
        runtime.close()

def test_truncated_synthesis_uses_bounded_retry_without_model_claim_ids(tmp_path):
    from deep_research.team import ResearchTeamProtocolError

    class Model(DiscoveryModel):
        def json(self, role, instructions, data):
            if role == 'synthesis':
                self.calls.append((role, data))
                if not data['json_protocol_recovery']:
                    raise ResearchTeamProtocolError('research_role_output_truncated')
                claim = data['verified_findings'][0]
                return {'chapters': [
                    {'section': 'summary', 'title': 'Summary', 'blocks': [
                        {'text': 'The procedure requires current permission.', 'claims': [
                            {'statement': 'Current permission is required.', 'reuse_claim_ids': [claim['finding_id']]}]}]},
                    {'section': 'limitations', 'title': 'Limitations', 'blocks': [
                        {'text': 'Scope is limited to the examined documents.', 'claims': []}]}]}
            return super().json(role, instructions, data)

    model = Model(follow=False)
    runtime, job = service(tmp_path, model)
    try:
        approve(runtime, job)
        runtime.scan_once()
        assert runtime.control_plane.get_job(job.research_id).status == 'completed'
        assert [d['json_protocol_recovery'] for role, d in model.calls if role == 'synthesis'] == [False, True]
    finally:
        runtime.close()

@pytest.mark.parametrize('malformed', [False, True])
def test_optional_branch_validation_keeps_completed_chapters(tmp_path, malformed):
    class DraftingModel(DiscoveryModel):
        def json(self, role, instructions, data):
            result = super().json(role, instructions, data)
            if role == 'coordinator' and result.get('action') == 'dispatch':
                result['tasks'][0]['purpose'] = [] if malformed else 'Compare documented conditions. ' * 25
            return result

    runtime, job = service(tmp_path, DraftingModel())
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_job(job.research_id).status == 'completed'
        assert repo.get_report(job.research_id).review_status == 'passed'
        steps = repo.list_team_entities('agent_step', job.research_id)
        if malformed:
            skip = next(step for step in steps if step.action == 'branch_skipped')
            assert skip.detail['fields'][0]['path'] == ['purpose']
            assert not any(step.action == 'branch_dispatch' for step in steps)
        else:
            dispatch = next(step for step in steps if step.action == 'branch_dispatch')
            assert dispatch.detail['shortened_fields'] == ['purpose']
            assert len(dispatch.detail['task']['purpose']) <= 500
    finally:
        runtime.close()

def test_repair_retries_invalid_edit_and_reaudits_same_job(tmp_path):
    class Model(DiscoveryModel):
        def json(self, role, instructions, data):
            result = super().json(role, instructions, data)
            if role == 'repair':
                if not data['json_protocol_recovery']:
                    return {'action': 'finish', 'edits': [{'block_id': False, 'replacement': 'Invalid.'}]}
                assert data['observations'][-1]['protocol_error']['code'] == 'research_repair_replacement_invalid'
            return result

    runtime, job = service(tmp_path, Model(follow=False, reject=True))
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_job(job.research_id).status == 'completed'
        assert [x.status for x in repo.list_team_entities('report_review', job.research_id)] == ['not_passed', 'passed']
    finally:
        runtime.close()


def test_whole_report_protocol_retry_reuses_only_validated_batches(tmp_path):
    class Planner(DiscoveryPlanner):
        def create_plan(self, *args, **kwargs):
            plan = super().create_plan(*args, **kwargs)
            plan.budget.max_review_batch_claims = 1
            return plan

    class Model(DiscoveryModel):
        def json(self, role, instructions, data):
            phase = data.get('phase')
            if phase == 'atomic_batch':
                data = {**data, 'report_markdown': '\n\n'.join(b['text'] for b in data['report_blocks'])}
            result = super().json(role, instructions, data)
            if phase == 'whole_report_review' and not data['protocol_attempt']:
                result['full_text_review']['user_goal_assessment'] = ''
            return result

    model = Model(follow=False)
    runtime, job = service(tmp_path, model, Planner())
    try:
        approve(runtime, job)
        runtime.scan_once()
        assert runtime.control_plane.get_job(job.research_id).status == 'completed'
        assert sum(d.get('phase') == 'atomic_batch' for _, d in model.calls) == 3
        assert sum(d.get('phase') == 'whole_report_review' for _, d in model.calls) == 2
    finally:
        runtime.close()

def test_citation_only_repair_rebinds_audited_source_without_rewriting_report(tmp_path):
    class Model(DiscoveryModel):
        def json(self, role, instructions, data):
            assert role != 'repair'
            result = super().json(role, instructions, data)
            if role == 'reviewer':
                for check in result['assertion_checks']:
                    check['supporting_quotes'] = {eid: 'This source describes a scoped access procedure.'
                                                  for eid in check['supporting_quotes']}
            return result

    runtime, job = service(tmp_path, Model(follow=False))
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert repo.get_job(job.research_id).status == 'completed'
        drafts = repo.list_team_entities('report_draft', job.research_id)
        reviews = repo.list_team_entities('report_review', job.research_id)
        assert len(drafts) == 2 and drafts[0].report.markdown == drafts[1].report.markdown
        assert drafts[0].report_hash != drafts[1].report_hash
        assert [review.status for review in reviews] == ['not_passed', 'passed']
        assert all(c.supports[0].quote == 'This source describes a scoped access procedure.'
                   for c in drafts[1].report.atomic_claims)
    finally:
        runtime.close()

@pytest.mark.parametrize('wrapped, outside_scope', [(False, False), (True, False), (True, True)])
def test_explorer_response_adaptation_preserves_tool_scope_and_release(tmp_path, monkeypatch, wrapped, outside_scope):
    from deep_research.team import ResearchRoleModel

    simulated = DiscoveryModel(follow=False)
    model = ResearchRoleModel(api_base='https://model.test/v1', api_key='test', model='qwen4-max')
    sent_invalid_shape = False
    sent_invalid_release = False

    def chat(payload):
        nonlocal sent_invalid_shape, sent_invalid_release
        role = payload['messages'][0]['content'].split()[4].rstrip('.')
        data = json.loads(payload['messages'][1]['content'])
        if role == 'explorer' and not data['evidence']:
            if wrapped and not sent_invalid_shape:
                sent_invalid_shape = True
                raw = [{'action': 'read'}, {'action': 'search'}]
            else:
                if wrapped:
                    feedback = data['observations'][-1]
                    assert feedback['root_type'] == 'array' and feedback['array_length'] == 2
                    assert data['json_protocol_recovery'] is True
                value = {'action': 'read', 'doc_id': 'beta' if outside_scope else 'alpha', 'locator': 'line:1-1'}
                raw = [value] if wrapped else value
        elif role == 'coordinator' and 'draft_hash' in data and wrapped and not sent_invalid_release:
            sent_invalid_release = True
            raw = []
        else:
            if role == 'coordinator' and 'draft_hash' in data and wrapped:
                assert data['protocol_error']['array_length'] == 0
            value = simulated.json(role, '', data)
            raw = [value] if wrapped else value
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(raw)}}]}

    monkeypatch.setattr(model.client, '_chat', chat)
    runtime, job = service(tmp_path, model)
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        if outside_scope:
            assert not repo.list_evidence(job.research_id)
            assert repo.get_job(job.research_id).status == 'failed'
            with pytest.raises(ResearchNotFoundError):
                repo.get_report(job.research_id)
        else:
            report = repo.get_report(job.research_id)
            assert report.review_status == 'passed' and report.coordinator_approved
            assert {item.doc_id for item in report.citations} == {'alpha'}
    finally:
        runtime.close()

@pytest.mark.parametrize('corrected', [False, True])
def test_optional_coordinator_shape_then_schema_failure_preserves_completed_chapter(tmp_path, corrected):
    from deep_research.team import ResearchResponseShapeError

    class Model(DiscoveryModel):
        attempts = 0

        def json(self, role, instructions, data):
            if role == 'coordinator' and data.get('phase') == 'exploration_decision':
                self.attempts += 1
                if self.attempts == 1:
                    raise ResearchResponseShapeError([{}, {}, {}])
                assert data['protocol_error']['array_length'] == 3
                assert data['json_protocol_recovery'] is True
                if not corrected:
                    return {'tasks': []}
            return super().json(role, instructions, data)

    model = Model(follow=False)
    runtime, job = service(tmp_path, model)
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        assert model.attempts == 2
        assert repo.get_job(job.research_id).status == 'completed'
        report = repo.get_report(job.research_id)
        assert report.review_status == 'passed' and report.coordinator_approved
        feedback = [s.detail for s in repo.list_team_entities('agent_step', job.research_id)
                    if s.action == 'exploration_decision_rejected']
        by_code = {item['code']: item for item in feedback}
        assert by_code['research_role_json_required']['array_length'] == 3
        if corrected:
            assert len(feedback) == 1
        else:
            assert {tuple(field['path']) for field in by_code['research_exploration_decision_invalid']['fields']} == {
                ('action',), ('reason',)}
            assert report.exploration_stop_reason == 'invalid_optional_exploration_decision'
            assert report.result_status == 'degraded'
    finally:
        runtime.close()

@pytest.mark.parametrize('scenario, feedback_code', [
    ('valid', None), ('missing_section', 'research_synthesis_sections_missing'),
    ('duplicate_section', 'research_synthesis_section_duplicate'),
    ('wrong_section', 'research_synthesis_section_unexpected'),
    ('invalid_evidence', 'research_claim_quote_invalid'),
    ('over_limit', 'research_short_word_limit_exceeded'),
])
def test_short_report_array_still_requires_sections_evidence_and_word_limit(tmp_path, monkeypatch, scenario, feedback_code):
    from agent.schemas.research import ResearchPlanRevisionRequest
    from deep_research.team import ResearchRoleModel

    simulated = DiscoveryModel(follow=False)
    model = ResearchRoleModel(api_base='https://model.test/v1', api_key='test', model='example-model')
    calls = []

    def chat(payload):
        role = payload['messages'][0]['content'].split()[4].rstrip('.')
        data = json.loads(payload['messages'][1]['content'])
        calls.append((role, data))
        if data.get('phase') == 'short_report':
            evidence = data['evidence'][0]
            analysis = chapter(evidence)
            result = [{'section': 'summary', 'title': 'Summary', 'markdown': 'Access conditions'},
                      analysis, {'section': 'limitations', 'title': 'Scope', 'markdown': 'Scope limited.'}]
            if scenario == 'missing_section':
                result.pop()
            elif scenario == 'duplicate_section':
                result[-1]['section'] = 'summary'
            elif scenario == 'wrong_section':
                result[-1]['section'] = 'unknown'
            elif scenario == 'invalid_evidence':
                analysis['claims'][0]['supports'][0]['evidence_id'] = 'unknown-evidence'
            elif scenario == 'over_limit':
                result[-1]['markdown'] = 'Scope limited to the evidence available for this specific evaluation.'
        else:
            result = simulated.json(role, '', data)
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(result)}}]}

    monkeypatch.setattr(model.client, '_chat', chat)
    runtime, job = service(tmp_path, model)
    try:
        plane = runtime.control_plane
        plan = plane.get_plan(job.research_id)
        plane.revise_plan(job.research_id, ResearchPlanRevisionRequest(base_version=plan.version,
            objective=plan.objective, tasks=plan.tasks,
            report_spec=plan.report_spec.model_copy(update={'max_words': 10})), revised_by='alice')
        approve(runtime, job)
        runtime.scan_once()
        if not feedback_code:
            assert plane.repository.get_report(job.research_id).review_status == 'passed'
            assert sum(role == 'reviewer' for role, _ in calls) == 2
        else:
            expected_error = 'research_report_word_limit_exceeded' if scenario == 'over_limit' else feedback_code
            assert plane.get_job(job.research_id).error_code == expected_error
            assert not any(role == 'reviewer' for role, _ in calls)
            attempts = [d for _, d in calls if d.get('phase') == 'short_report']
            assert attempts[1]['previous_delivery_error']['code'] == feedback_code
    finally:
        runtime.close()

@pytest.mark.parametrize('scenario', ['valid', 'duplicate', 'missing_whole', 'missing_condition'])
def test_assertion_array_still_requires_independent_whole_report_audit(tmp_path, monkeypatch, scenario):
    from deep_research.team import ResearchRoleModel

    class Planner(DiscoveryPlanner):
        def create_plan(self, *args, **kwargs):
            plan = super().create_plan(*args, **kwargs)
            plan.budget.max_review_rounds = 0
            return plan

    simulated = DiscoveryModel(follow=False)
    model = ResearchRoleModel(api_base='https://model.test/v1', api_key='test', model='example-model')
    whole_calls = []

    def chat(payload):
        role = payload['messages'][0]['content'].split()[4].rstrip('.')
        data = json.loads(payload['messages'][1]['content'])
        verdict = simulated.json(role, '', data)
        if role == 'reviewer' and data.get('phase') == 'whole_report_review':
            whole_calls.append(data)
            if scenario == 'missing_whole':
                verdict = []
            elif scenario == 'missing_condition':
                verdict['full_text_review']['consistency_issues'] = [{
                    'block_id': 0, 'description': 'The report omits the explicit prerequisite for acting.',
                    'suggestion': 'Preserve the source condition.'}]
        elif role == 'reviewer':
            verdict = verdict['assertion_checks']
            if scenario == 'duplicate':
                verdict[-1] = verdict[0]
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(verdict)}}]}

    monkeypatch.setattr(model.client, '_chat', chat)
    runtime, job = service(tmp_path, model, Planner())
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        if scenario == 'valid':
            assert repo.get_report(job.research_id).review_status == 'passed'
            assert len(whole_calls) == 1
        else:
            with pytest.raises(ResearchNotFoundError):
                repo.get_report(job.research_id)
            if scenario == 'duplicate':
                assert not whole_calls
            elif scenario == 'missing_condition':
                review, = repo.list_team_entities('report_review', job.research_id)
                assert review.status == 'not_passed' and review.issues[0].kind == 'coverage'
            else:
                assert len(whole_calls) == 2
    finally:
        runtime.close()

@pytest.mark.parametrize('selection', ['valid', 'unknown_quote', 'duplicate_quote'])
def test_audit_selects_exact_quote_when_evidence_id_is_ambiguous(tmp_path, selection):
    class Model(DiscoveryModel):
        def json(self, role, instructions, data):
            result = super().json(role, instructions, data)
            if role == 'explorer' and result.get('action') == 'finish':
                supports = result['chapter']['claims'][0]['supports']
                supports.append({**supports[0], 'quote': 'This source describes a scoped access procedure.'})
            if role == 'reviewer':
                if data['protocol_attempt']:
                    assert data['protocol_error']['code'] == 'research_review_evidence_ambiguous'
                for check in result['assertion_checks']:
                    options = data['bound_support_options'][check['assertion_id']]
                    evidence_ids = check.pop('evidence_ids')
                    check.pop('supporting_quotes')
                    if not data['protocol_attempt']:
                        check['bound_evidence_ids'] = evidence_ids
                    else:
                        ids = [option['quote_id'] for option in options]
                        if len(options) > 1 and selection == 'unknown_quote':
                            ids = ['q999']
                        elif len(options) > 1 and selection == 'duplicate_quote':
                            ids *= 2
                        check['bound_quote_ids'] = ids
            return result

    runtime, job = service(tmp_path, Model(follow=False))
    try:
        approve(runtime, job)
        runtime.scan_once()
        repo = runtime.control_plane.repository
        if selection == 'valid':
            report = repo.get_report(job.research_id)
            assert report.review_status == 'passed'
            review, = repo.list_team_entities('report_review', job.research_id)
            assert any('This source describes a scoped access procedure.' in c['supporting_quotes'].values()
                       for c in review.assertion_checks)
        else:
            with pytest.raises(ResearchNotFoundError):
                repo.get_report(job.research_id)
    finally:
        runtime.close()

def test_report_block_offsets_do_not_match_heading_text():
    from deep_research.discovery import DiscoveryCoordinator

    body = '## Summary\n\nSummary\n\n## Limitations\n\nOther text.'
    first, second = DiscoveryCoordinator._blocks(body)
    assert first['start'] == len('## Summary\n\n')
    assert body[second['start']:second['end']] == 'Other text.'


@pytest.mark.parametrize('cancel_first', [True, False])
def test_publication_commits_report_events_and_status_atomically(tmp_path, monkeypatch, cancel_first):
    runtime, job = service(tmp_path, DiscoveryModel(follow=False))
    repo = runtime.control_plane.repository
    publish = repo.publish_completed_report

    def intercept(report):
        if cancel_first:
            runtime.control_plane.cancel_job(job.research_id)
        result = publish(report)
        if not cancel_first:
            assert repo.get_job(job.research_id).status == 'completed'
            assert repo.get_report(job.research_id).report_id == report.report_id
            event_types = {event.event_type.value for event in repo.list_events(job.research_id, limit=100)}
            assert {'report_ready', 'job_completed'} <= event_types
        return result

    monkeypatch.setattr(repo, 'publish_completed_report', intercept)
    try:
        approve(runtime, job)
        runtime.scan_once()
        if cancel_first:
            assert repo.get_job(job.research_id).status == 'cancelled'
            with pytest.raises(ResearchNotFoundError):
                repo.get_report(job.research_id)
        else:
            assert repo.get_job(job.research_id).status == 'completed'
    finally:
        runtime.close()
