"""Discovery-driven research: staged exploration, chapter authorship and atomic review."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
import hashlib
import json
import re

from agent.schemas.research import ResearchTask, ResearchJobStatus, ResearchReport, ResearchLimitation, VerifiedEvidence, ResearchEventType, ResearchResultStatus
from .team import ResearchTeamCoordinator as Core, ResearchTeamProtocolError, ResearchReviewRejected, stable_id, JSON_PROTOCOL_ERRORS
from .team_contracts import AgentStep, AgentResult, ExplorationDecision, ReportReview, ReviewIssue, report_digest
from .chapters import CHAPTER_INSTRUCTIONS, bind_chapter, bind_claims, assemble, validate_positions
from .quality import validate_audit
from .model_budget import completion_budget_status


class DiscoveryCoordinator(Core):
    def _json(self, context, role, instructions, data):
        limit = context.plan.budget.max_review_batch_claims
        targets = data.get('assertion_targets', [])
        if role != 'reviewer' or len(targets) <= limit:
            return super()._json(context, role, instructions, data)
        combined_checks, combined_issues = [], []
        for index in range(0, len(targets), limit):
            part = targets[index:index + limit]
            ids = {t['assertion_id'] for t in part}
            claims = [c for c in data['atomic_claims'] if c['claim_id'] in ids]
            refs = {s['evidence_id'] for c in claims for s in c['supports']}
            block_ids = {t['block_id'] for t in part}
            inputs = {'agent_id': data['agent_id'], 'phase': 'atomic_batch', 'draft_hash': data['draft_hash'],
                'objective': data['objective'], 'atomic_claims': claims, 'assertion_targets': part,
                'report_blocks': [b for b in data['report_blocks'] if b['block_id'] in block_ids],
                'fresh_originals': [s for s in data['fresh_originals'] if refs.intersection(
                    [s['original']['evidence_id'], *s.get('evidence_aliases', [])])]}
            inputs.update({k: data[k] for k in ('json_protocol_recovery', 'protocol_error', 'protocol_attempt') if k in data})
            key = stable_id('review-batch', data['draft_hash'], index, data.get('protocol_attempt', 0))
            cached = next((s for s in self._items('agent_step', context.job.research_id) if s.step_id == key), None)
            self.guard(context)
            result = cached.detail if cached else super()._json(context, role, instructions +
                ' THIS CALL IS AN ATOMIC-ONLY BATCH. Return assertion_checks for ONLY these targets plus any located issues. '
                'Do not perform or repeat the full-text assessment; a separate whole-report pass follows.', inputs)
            if not cached:
                self._save('agent_step', key, AgentStep(step_id=key, research_id=context.job.research_id,
                    agent_id=data['agent_id'], role='reviewer', action='review_batch', detail=result))
            combined_checks.extend(result.get('assertion_checks', []))
            combined_issues.extend(result.get('issues', []))
        final_inputs = {**data, 'phase': 'whole_report_review', 'assertion_targets': [],
                        'atomic_claims': [{k: v for k, v in c.items() if k != 'supports'} for c in data['atomic_claims']],
                        'atomic_audit_summaries': [{'assertion_id': a.get('assertion_id'), 'verdict': a.get('verdict'),
                                                  'rationale': a.get('rationale')} for a in combined_checks]}
        final = super()._json(context, role, instructions +
            ' THIS CALL IS THE WHOLE-REPORT PASS. Individual claim audits are supplied as untrusted summaries. '
            'Return full_text_review and located issues, checked block/citation IDs, with empty assertion_checks. '
            'Use the supplied exact atomic text/positions to detect unmarked facts or compound propositions. '
            'Inspect all originals for counterevidence and the entire final report for contradictions and omissions; '
            'do not repeat each atomic audit.', final_inputs)
        return {**final, 'assertion_checks': combined_checks, 'issues': [*combined_issues, *final.get('issues', [])]}

    def _research_turn(self, context, agent_id, task, iteration, instructions, data):
        try:
            return self._json(context, 'explorer', instructions, data)
        except ResearchTeamProtocolError as exc:
            if str(exc) not in {'research_role_output_truncated', 'research_role_json_invalid', 'research_role_json_required'}:
                raise
            # The failed paid output still consumes an approved stage decision.
            return {'action': 'protocol_error', 'code': str(exc),
                    'hint': 'Submit a complete chapter package with exact anchors; shorten redundant wording, not necessary reasoning or conditions.'}

    def _record(self, context, agent_id, role, action, detail, key):
        step = AgentStep(step_id=stable_id(action, agent_id, key), research_id=context.job.research_id,
                         agent_id=agent_id, role=role, action=action, detail=detail)
        if action == 'started':
            previous = next((s for s in self._items('agent_step', context.job.research_id) if s.step_id == step.step_id), None)
            if previous:
                return previous  # Recovery preserves the original input signature and startup record.
        return self._save('agent_step', step.step_id, step)

    def journal(self, rid):
        return {'attempts': [{'agent_id': s.agent_id, 'task_id': s.task_id, 'action': s.action,
                             'detail': s.detail, 'evidence_ids': s.evidence_ids}
                            for s in self._items('agent_step', rid) if s.action in {'search', 'read', 'tool_error'}],
                'sources': [{'doc_id': e.doc_id, 'version': e.document_version, 'hash': e.content_hash,
                             'locator': e.locator, 'evidence_id': e.evidence_id} for e in self.repository.list_evidence(rid)],
                'results': [r.model_dump(mode='json') for r in self._items('agent_result', rid)],
                'chapters': [c.model_dump(mode='json') for c in self._items('chapter_package', rid)]}

    def _signature(self, rid):
        return hashlib.sha256(json.dumps(sorted({(e.doc_id, e.locator, e.content_hash)
            for e in self.repository.list_evidence(rid)})).encode()).hexdigest()

    def explore(self, rid):
        context = self.context(rid)
        tasks = list(context.tasks)
        completed = {r.task_id for r in self._items('agent_result', rid)}
        dispatched = {t.task_id: t for t in tasks}
        stagnant = 0
        previous_signature = None
        for round_index in range(context.plan.budget.max_coordination_rounds):
            if tasks:
                pending = [t for t in tasks if t.task_id not in completed]
                # Every stage shares earlier discoveries; source reads remain
                # restricted to the branch's current server-approved assignment.
                with ThreadPoolExecutor(max_workers=context.plan.budget.max_parallel_agents) as pool:
                    while pending:
                        results = {r.task_id: r for r in self._items('agent_result', rid)}
                        blocked = [t for t in pending if any(d in results and results[d].status != 'succeeded' for d in t.dependencies)]
                        for task in blocked:
                            result = AgentResult(agent_id=stable_id('researcher', rid, task.task_id), research_id=rid,
                                role='explorer', task_id=task.task_id, status='blocked', error_code='dependency_failed', stop_reason='execution_failure')
                            self._save('agent_result', result.agent_id, result)
                            completed.add(task.task_id)
                            pending.remove(task)
                        ready = [t for t in pending if all(d in results and results[d].status == 'succeeded' for d in t.dependencies)]
                        if pending and not ready:
                            if blocked:
                                continue
                            raise ResearchTeamProtocolError('research_task_dependencies_unreachable')
                        futures = [(t, pool.submit(copy_context().run, self._researcher, context, t, self.journal(rid))) for t in ready]
                        for task, future in futures:
                            result = future.result()
                            completed.add(result.task_id)
                            pending.remove(task)
            signature = self._signature(rid)
            stagnant = stagnant + 1 if signature == previous_signature else 0
            previous_signature = signature
            decision_id = stable_id('exploration', rid, round_index)
            saved = next((d for d in self._items('exploration_decision', rid) if d.decision_id == decision_id), None)
            balance = completion_budget_status()
            reason = ('coordination_round_limit' if round_index + 1 >= context.plan.budget.max_coordination_rounds else
                      'no_new_evidence' if stagnant >= context.plan.budget.max_stagnant_rounds else
                      'exploration_budget_reserved_for_delivery' if balance and balance['remaining'] <= self._model_headroom('explorer') + 2048 else None)
            if saved:
                decision = saved
                signature = decision.evidence_signature
                previous_signature = signature
            else:
                raw = ({'action': 'stop', 'reason': reason, 'tasks': []} if reason else self._json(context, 'coordinator',
                    'Coordinate open-ended research, not a mandatory-answer checklist. You cannot use exploration tools or write factual chapters. '
                    'The approved objective is the user goal; initial hypotheses can change. Use discovered leads, shared attempts and runtime metering. '
                    'Return {action:"dispatch|stop",reason:string,tasks:[{task_id,question,purpose,source_ids,method,continuation_reason,expected_gain,token_allowance:optional_int}]}. '
                    'Continue, delegate, merge or terminate branches only inside global_files. Follow useful links into other authorized files; '
                    'do not confuse initial assignment with global authorization. Each new branch needs relevance and expected research gain. '
                    'Do not repeat the same question/files/method without new evidence. Stop for sufficient findings/low gain, scope uncertainty, '
                    'stagnation or resource limits, without claiming every question solved or evidence nonexistent.',
                    {'phase': 'exploration_decision', 'agent_id': stable_id('coordination', rid), 'objective': context.plan.objective,
                     'initial_directions': [t.model_dump(mode='json') for t in context.tasks],
                     'global_files': [f.model_dump(mode='json') for f in context.plan.source_files],
                     'source_context': self._source_context(context, {d.doc_id for d in context.manifest.documents}),
                     'journal': self.journal(rid), 'runtime_accounts': self.repository.agent_meter_summary(rid),
                     'budget': balance, 'stage_token_ceiling': context.plan.budget.max_stage_tokens,
                     'rounds_remaining': context.plan.budget.max_coordination_rounds - round_index - 1}))
                decision = ExplorationDecision(decision_id=decision_id, research_id=rid, round_index=round_index,
                    action=raw.get('action'), reason=raw.get('reason', ''), tasks=raw.get('tasks', []), evidence_signature=signature)
                self._save('exploration_decision', decision_id, decision)
            if decision.action == 'stop':
                break
            if not decision.tasks or len(dispatched) + len(decision.tasks) > context.plan.budget.max_tasks:
                self._record(context, stable_id('coordination', rid), 'coordinator', 'exploration_stop',
                             {'reason': 'branch_limit'}, round_index)
                break
            allowed = {d.doc_id for d in context.manifest.documents}
            tasks = []
            for index, raw_task in enumerate(decision.tasks):
                spec = dict(raw_task)
                spec['task_id'] = f'branch-{round_index + 1}-{index + 1}'
                dispatch_id = stable_id('branch_dispatch', stable_id('coordination', rid), spec['task_id'])
                dispatch = next((s for s in self._items('agent_step', rid) if s.step_id == dispatch_id), None)
                if dispatch:
                    task = ResearchTask.model_validate(dispatch.detail['task'])
                    dispatched[task.task_id] = task
                    tasks.append(task)
                    continue  # Resume an admitted stage; duplicate filtering only applies to NEW dispatches.
                if (not spec.get('source_ids') or not set(spec['source_ids']).issubset(allowed)
                        or not spec.get('continuation_reason', '').strip() or not spec.get('expected_gain', '').strip()
                        or spec.get('dependencies') or spec.get('acceptance_criteria')):
                    raise ResearchTeamProtocolError('research_branch_scope_or_reason_invalid')
                task = ResearchTask.model_validate({**spec, 'max_actions': min(6, context.plan.budget.max_tool_calls),
                    'allowed_tools': ['keyword_search', 'read_document_range']})
                if task.token_allowance and task.token_allowance > context.plan.budget.max_stage_tokens:
                    raise ResearchTeamProtocolError('research_branch_stage_budget_exceeded')
                fingerprint = (task.question.casefold().strip(), tuple(sorted(task.source_ids)), task.method.casefold().strip())
                prior = [(t.question.casefold().strip(), tuple(sorted(t.source_ids)), t.method.casefold().strip()) for t in dispatched.values()]
                # An identical branch needs new original evidence since the last
                # decision. Different methods remain explicit in the journal.
                starts = [s for s in self._items('agent_step', rid) if s.role == 'explorer' and s.action == 'started'
                          and s.detail.get('task') and (
                              s.detail['task']['question'].casefold().strip(),
                              tuple(sorted(s.detail['task']['source_ids'])),
                              s.detail['task']['method'].casefold().strip()) == fingerprint]
                repeated = fingerprint in prior and bool(starts) and starts[-1].detail.get('input_evidence_signature') == signature
                if repeated:
                    self._record(context, stable_id('coordination', rid), 'coordinator', 'branch_skipped',
                                 {'reason': 'duplicate_without_new_evidence', 'question': task.question}, task.task_id)
                    continue
                dispatched[task.task_id] = task
                tasks.append(task)
                self._record(context, stable_id('coordination', rid), 'coordinator', 'branch_dispatch',
                    {'decision_id': decision.decision_id, 'round_index': round_index + 1,
                     'task': task.model_dump(mode='json')}, task.task_id)
            if not tasks:
                self._record(context, stable_id('coordination', rid), 'coordinator', 'exploration_stop',
                             {'reason': 'duplicate_without_new_evidence_or_method'}, round_index)
                break
        self.repository.transition_job(rid, expected_statuses=[ResearchJobStatus.RESEARCHING, ResearchJobStatus.SYNTHESIZING],
            status=self.repository.get_job(rid).status, current_stage='parallel_exploration',
            task_completed=sum(r.status == 'succeeded' and r.task_id in {t.task_id for t in context.tasks} for r in self._items('agent_result', rid)))
        return [r.agent_id for r in self._items('agent_result', rid)]

    def _researcher(self, context, task, shared):
        rid = context.job.research_id
        agent_id = stable_id('researcher', rid, task.task_id)
        existing = next((r for r in self._items('agent_result', rid) if r.agent_id == agent_id), None)
        if existing:
            return existing
        self.repository.start_agent_meter(rid, agent_id, 'explorer', task.task_id, task.token_allowance or context.plan.budget.max_stage_tokens)
        self.control_plane.events.task_started(rid, task.task_id)
        shared_signature = hashlib.sha256(json.dumps(sorted({(s['doc_id'], s['locator'], s['hash'])
            for s in shared['sources']})).encode()).hexdigest()
        self._record(context, agent_id, 'explorer', 'started', {'task_id': task.task_id,
            'task': task.model_dump(mode='json'), 'input_evidence_signature': shared_signature}, 0)
        evidence = {e.evidence_id: e for e in self.repository.list_evidence(rid, task.task_id)}
        decisions = [s for s in self._items('agent_step', rid) if s.agent_id == agent_id and s.action == 'decision']
        observations = [s.detail for s in self._items('agent_step', rid)
                        if s.agent_id == agent_id and s.action == 'tool_result']
        try:
            replay = decisions[-1] if decisions and decisions[-1].detail.get('action') == 'finish' else None
            for iteration in range(len(decisions) - bool(replay), context.plan.budget.max_agent_iterations):
                budget = self._agent_budget(context, 'explorer', iteration, agent_id, task.max_actions)
                remaining = self.repository.agent_stage_remaining(rid, agent_id)
                budget['stage_completion_tokens_remaining'] = remaining
                if remaining is not None and remaining < self._model_call_cap('explorer') + 1024:
                    budget.update(must_finish=True, allowed_actions=['finish'])
                decision = replay.detail if replay else self._research_turn(context, agent_id, task, iteration,
                    'Research and WRITE your thematic direction. Choose one action: {action:"search",query}, '
                    '{action:"read",doc_id,locator}, or {action:"finish",chapter:{...}}. '
                    'Read originals before asserting facts. Search results/titles are not evidence. '
                    'Read only task.source_ids; propose leads into other global_files for coordinator assignment. '
                    'Use exact returned chunk locators or line:start-end. When budget.must_finish, submit a stage result '
                    'and remaining leads; it is not a claim the entire topic is solved. New discoveries may revise initial hypotheses. '
                    + CHAPTER_INSTRUCTIONS,
                    {'agent_id': agent_id, 'task': task.model_dump(mode='json'), 'user_objective': context.plan.objective,
                     'report_spec': context.plan.report_spec.model_dump(mode='json'),
                     'global_files': [f.model_dump(mode='json') for f in context.plan.source_files],
                     'source_context': self._source_context(context, set(task.source_ids)),
                     'shared_journal': shared, 'observations': observations[-4:],
                     'evidence': [e.model_dump(mode='json') for e in evidence.values()], 'budget': budget})
                if not replay:
                    self._record(context, agent_id, 'explorer', 'decision', decision, iteration)
                replay = None
                action = decision.get('action')
                if budget['must_finish'] and action != 'finish':
                    observations.append({'error': 'Stage allowance reached: return chapter and leads now.'})
                    continue
                if action in {'search', 'read'}:
                    if action == 'search' and 'keyword_search' not in task.allowed_tools:
                        raise ResearchTeamProtocolError('task_search_not_approved')
                    if action == 'read' and 'read_document_range' not in task.allowed_tools:
                        raise ResearchTeamProtocolError('task_read_not_approved')
                    result = self._tool(context, agent_id, 'explorer', task.task_id, action, decision, task.source_ids, task.max_actions)
                    if 'evidence' in result:
                        item = VerifiedEvidence.model_validate(result['evidence'])
                        evidence[item.evidence_id] = item
                        observations.append({'read_completed': item.evidence_id})
                    else:
                        observations.append(result)
                    continue
                if action != 'finish':
                    observations.append({'error': 'Expected search, read or finish.'})
                    continue
                try:
                    chapter = bind_chapter(decision.get('chapter'), research_id=rid, agent_id=agent_id,
                                           task_id=task.task_id, evidence=evidence)
                    self._validate_leads(context, chapter.leads)
                except ValueError as exc:
                    observations.append({'delivery_error': str(exc), 'hint': 'Correct the chapter/anchor/original bindings, not the evidence.'})
                    continue
                self._save('chapter_package', chapter.chapter_id, chapter)
                result = AgentResult(agent_id=agent_id, research_id=rid, role='explorer', task_id=task.task_id,
                    status='succeeded', chapter_ids=[chapter.chapter_id], evidence_ids=list(evidence),
                    leads=chapter.leads, missing=chapter.uncertainties, stop_reason='stage_complete',
                    actions_used=sum(s.agent_id == agent_id and s.action in {'search', 'read'} for s in self._items('agent_step', rid)))
                from agent.schemas.research import ResearchTaskStatus
                self.control_plane.events.task_finished(rid, task.task_id, status=ResearchTaskStatus.SUCCEEDED,
                    evidence_count=len(evidence), actions_used=result.actions_used)
                return self._save('agent_result', agent_id, result)
            error = 'research_stage_delivery_incomplete'
        except Exception as exc:
            from .team_contracts import research_error_code
            error = research_error_code(exc)
        result = AgentResult(agent_id=agent_id, research_id=rid, role='explorer', task_id=task.task_id,
                             status='failed', evidence_ids=list(evidence), error_code=error, stop_reason='execution_failure',
                             actions_used=sum(s.agent_id == agent_id and s.action in {'search', 'read'} for s in self._items('agent_step', rid)))
        from agent.schemas.research import ResearchTaskStatus
        self.control_plane.events.task_finished(rid, task.task_id, status=ResearchTaskStatus.FAILED,
                                               evidence_count=len(evidence), actions_used=result.actions_used)
        return self._save('agent_result', agent_id, result)

    @staticmethod
    def _validate_leads(context, leads):
        for lead in leads:
            if (not isinstance(lead, dict) or set(lead) - {'question', 'source_ids', 'reason', 'expected_gain', 'method'}
                    or not all(str(lead.get(k, '')).strip() for k in ['question', 'reason', 'expected_gain', 'method'])
                    or not set(lead.get('source_ids', [])).issubset({d.doc_id for d in context.manifest.documents})):
                raise ValueError('research_lead_invalid')

    def compose(self, rid):
        drafts = self._items('report_draft', rid)
        if drafts:
            return drafts[-1]
        context = self.context(rid)
        synthesis_id = stable_id('synthesis', rid)
        chapters = [c for c in self._items('chapter_package', rid) if c.section == 'analysis' and c.agent_id != synthesis_id]
        if not chapters or not any(c.claims for c in chapters):
            raise ResearchReviewRejected('research_no_supported_chapters')
        self._record(context, synthesis_id, 'synthesis', 'started', {'task_id': 'synthesis'}, 0)
        existing = [c for c in self._items('chapter_package', rid) if c.agent_id == synthesis_id]
        if not {'summary', 'limitations'}.issubset({c.section for c in existing}):
            evidence = {e.evidence_id: e for e in self.repository.list_evidence(rid)}
            cached = next((s for s in self._items('agent_step', rid) if s.agent_id == synthesis_id and s.action == 'synthesis_output'), None)
            raw = cached.detail if cached else self._json(context, 'synthesis',
                'You are a synthesis SUBAGENT, not the main coordinator. Read the supplied research chapters and original evidence. '
                'Write summary and limitations packages and, only if useful, a cross-direction analysis package. '
                'Resolve relationships and contradictions using evidence; if additional research is needed, state scoped uncertainty. '
                'Do not rewrite other authors\' chapters. Respect the approved entire report length across ALL chapters. '
                'Return {chapters:[chapter,...]}; sections must include summary and limitations. ' + CHAPTER_INSTRUCTIONS,
                {'agent_id': synthesis_id, 'task_id': 'synthesis', 'objective': context.plan.objective,
                 'report_spec': context.plan.report_spec.model_dump(mode='json'),
                 'chapters': [c.model_dump(mode='json') for c in chapters],
                 'journal': {k: v for k, v in self.journal(rid).items() if k != 'chapters'},
                 'source_context': self._source_context(context, {e.doc_id for e in evidence.values()}),
                 'evidence': [e.model_dump(mode='json') for e in evidence.values()]})
            if not cached:
                self._record(context, synthesis_id, 'synthesis', 'synthesis_output', raw, 0)
            existing = []
            for index, chapter in enumerate(raw.get('chapters', [])):
                bound = bind_chapter(chapter, research_id=rid, agent_id=synthesis_id, task_id='synthesis', evidence=evidence, index=index)
                existing.append(self._save('chapter_package', bound.chapter_id, bound))
        if not {'summary', 'limitations'}.issubset({c.section for c in existing}):
            raise ResearchTeamProtocolError('research_synthesis_sections_missing')
        self._save('agent_result', synthesis_id, AgentResult(agent_id=synthesis_id, research_id=rid, role='synthesis',
            task_id='synthesis', status='succeeded', chapter_ids=[c.chapter_id for c in existing]))
        citations = self._citations(context)
        body, claims = assemble([*chapters, *existing], citations, language=context.plan.report_spec.language)
        stop = self._items('exploration_decision', rid)
        stops = [s for s in self._items('agent_step', rid) if s.action == 'exploration_stop']
        reason = stops[-1].detail['reason'] if stops else stop[-1].reason if stop else 'stage_limit'
        gaps = [u for c in [*chapters, *existing] for u in c.uncertainties]
        gaps.extend('A research direction could not complete; findings rely on the completed branches.'
                    for r in self._items('agent_result', rid) if r.status in {'failed', 'blocked'})
        report = ResearchReport(report_id='report-' + rid, research_id=rid, markdown=body,
            result_status='degraded' if gaps or any(c.kind == 'unconfirmed' for c in claims) else 'complete', generation_method='model',
            citations=citations, atomic_claims=claims, evidence_ids=[e.evidence_id for e in self.repository.list_evidence(rid)],
            limitations=[ResearchLimitation(code='scope_uncertainty', message=u) for u in gaps], exploration_stop_reason=reason)
        return self._draft(context, report, 'assembly-' + rid)

    def _structure(self, draft, language):
        from .report_content import ReportContent
        issues = []
        if ReportContent._uncited_table_rows(draft.report.markdown):
            issues.append('Every table data row requires its own citation.')
        try:
            validate_positions(draft.report.markdown, draft.report.atomic_claims)
        except ValueError as exc:
            issues.append(str(exc))
        if not draft.report.atomic_claims:
            issues.append('Report has no bound atomic claims.')
        if len(re.findall(r'(?m)^##\s+', draft.report.markdown)) < 3:
            issues.append('Report requires summary, analysis and limitations sections.')
        used = set(map(int, re.findall(r'\[(\d+)\]', draft.report.markdown)))
        if not used.issubset({c.number for c in draft.report.citations}):
            issues.append('Report contains an unknown citation number.')
        for claim in draft.report.atomic_claims:
            for support in claim.supports:
                if not any(support.evidence_id in c.evidence_ids and support.doc_id == c.doc_id
                    and support.document_version == c.document_version and support.content_hash == c.content_hash
                    and support.locator == c.locator and support.quote in c.excerpt for c in draft.report.citations):
                    issues.append('Atomic claim source identity does not match the report citation.')
        return issues

    def review(self, rid):
        draft = self.latest_draft(rid)
        previous = next((r for r in self._items('report_review', rid) if r.draft_id == draft.draft_id), None)
        if previous:
            self.context(rid)
            return previous
        invalid = [s for s in self._items('agent_step', rid)
                   if s.action == 'invalid_verdict' and s.detail.get('draft_id') == draft.draft_id]
        for attempt in range(len(invalid), 2):
            try:
                return self._review_once(rid, attempt, invalid[-1].detail['error_code'] if invalid else None)
            except (ValueError, TypeError, AttributeError, ResearchTeamProtocolError) as exc:
                code = str(exc)
                if isinstance(exc, ResearchTeamProtocolError) and code not in JSON_PROTOCOL_ERRORS and not code.startswith(('research_review_', 'research_full_text_', 'invalid_review_')):
                    raise
                key = stable_id('audit-invalid', draft.draft_id, attempt)
                step = AgentStep(step_id=key, research_id=rid,
                    agent_id=stable_id('reviewer', rid, draft.revision), role='reviewer', action='invalid_verdict',
                    detail={'draft_id': draft.draft_id, 'report_hash': draft.report_hash,
                            'attempt': attempt + 1, 'error_code': code,
                            'verdict': next((s.detail['verdict'] for s in self._items('agent_step', rid)
                                if s.step_id == stable_id('audit-output', draft.draft_id, attempt)), None)})
                invalid.append(self._save('agent_step', key, step))
        raise ResearchTeamProtocolError('research_review_protocol_invalid')

    def _review_once(self, rid, attempt, error_code):
        context = self.context(rid)
        draft = self.latest_draft(rid)
        previous = next((r for r in self._items('report_review', rid) if r.draft_id == draft.draft_id), None)
        if previous:
            return previous
        agent_id = stable_id('reviewer', rid, draft.revision)
        self.repository.start_agent_meter(rid, agent_id, 'reviewer', 'reviewer', context.plan.budget.max_tokens)
        sources = []
        for citation in draft.report.citations:
            result = self._tool(context, agent_id, 'reviewer', 'reviewer', 'read',
                {'doc_id': citation.doc_id, 'locator': citation.locator}, [citation.doc_id], context.plan.budget.max_tool_calls)
            original = result['evidence']
            if (original['content_hash'] != citation.content_hash or original['document_version'] != citation.document_version):
                raise ResearchReviewRejected('review_source_version_changed')
            sources.append({'citation_number': citation.number,
                            'original': {**original, 'evidence_id': citation.evidence_id},
                            'evidence_aliases': citation.evidence_ids})
        blocks = self._blocks(draft.report.markdown)
        targets = []
        for claim in draft.report.atomic_claims:
            block = next((b for b in blocks if b['start'] <= claim.start and claim.end <= b['end']), None)
            if block is None:
                raise ResearchTeamProtocolError('research_claim_outside_block')
            targets.append({'assertion_id': claim.claim_id, 'block_id': block['block_id'], 'text': claim.statement,
                'unconfirmed': claim.kind == 'unconfirmed',
                'negative_or_exclusive': bool(re.search(r'\b(no|only|never|undefined)\b', claim.statement, re.I))})
        key = stable_id('atomic-verdict', draft.draft_id)
        cached = next((s for s in self._items('agent_step', rid) if s.step_id == key), None)
        output_key = stable_id('audit-output', draft.draft_id, attempt)
        raw_output = cached or next((s for s in self._items('agent_step', rid) if s.step_id == output_key), None)
        verdict = raw_output.detail['verdict'] if raw_output else self._json(context, 'reviewer',
            'Independently review every ATOMIC proposition and all supplied original supports. One sentence can contain multiple claims. '
            'Check actor, time, conditions, quantities, comparisons, inference basis, counterevidence and overgeneralization. '
            'Exact quotes/locators are identity checks, not semantic proof. Missing parameters or formal definitions do not mean no mechanism. '
            'Server-provided evidence_aliases identify the same re-read version/hash/excerpt; audit the evidence IDs bound to each claim. '
            'Unconfirmed findings must be framed as scoped uncertainty, never absence. Initial directions/hypotheses are NOT mandatory answers. '
            'Also inspect the ENTIRE report for unmarked factual content, compound propositions, inconsistencies, repetition and lost conditions, '
            'including headings, introduction/transitions, tables and conclusions. Assess only the approved USER objective and actual research scope. '
            'Return {status:"passed|not_passed",checked_citation_numbers:[n],checked_block_ids:[n],issues:[{issue_id,kind,description,suggestion,block_ids,claim_ids,evidence_ids}],'
            'assertion_checks:[{assertion_id,verdict:"supported|unsupported|contradicted|uncertain",claim_type:"direct|inference|absence",'
            'evidence_ids:[id],supporting_quotes:{evidence_id:"exact original quote"},rationale,scope_note,counterevidence_checked}], '
            'full_text_review:{checked_block_ids:[n],unmarked_claims:[{block_id,description,suggestion}],compound_claims:[claim_id],'
            'consistency_issues:[{block_id,description,suggestion}],user_goal_assessment:string,scope_assessment:string}}. '
            'Every assertion target needs one check; negative/exclusive claims need counterevidence_checked. '
            'If a fact was omitted, give a specific actionable issue; do not manufacture missing answers to speculative hypotheses.',
            {'agent_id': agent_id, 'draft_hash': draft.report_hash, 'objective': context.plan.objective,
             'json_protocol_recovery': attempt > 0, 'protocol_attempt': attempt,
             'protocol_error': {'code': error_code, 'hint': 'Return complete valid JSON with strict integer block IDs and only supplied original Evidence IDs.'} if error_code else None,
             'report_spec': context.plan.report_spec.model_dump(mode='json'),
             'initial_hypotheses_not_requirements': [t.hypotheses for t in context.tasks],
             'atomic_claims': [c.model_dump(mode='json') for c in draft.report.atomic_claims],
             'assertion_targets': targets, 'report_markdown': draft.report.markdown, 'report_blocks': blocks,
             'fresh_originals': sources, 'journal': {k: v for k, v in self.journal(rid).items() if k != 'chapters'},
             'source_context': self._source_context(context, {c.doc_id for c in draft.report.citations})})
        if not raw_output:
            self._save('agent_step', output_key, AgentStep(step_id=output_key, research_id=rid, agent_id=agent_id,
                role='reviewer', action='audit_output', detail={'draft_id': draft.draft_id,
                    'report_hash': draft.report_hash, 'attempt': attempt + 1, 'verdict': verdict}))
        read_ids = {eid for s in sources for eid in [s['original']['evidence_id'], *s.get('evidence_aliases', [])]}
        if not isinstance(verdict.get('issues'), list):
            raise ResearchTeamProtocolError('research_review_issues_required')
        for issue in verdict['issues']:
            if (not isinstance(issue, dict) or not isinstance(issue.get('block_ids'), list)
                    or not issue['block_ids'] or any(type(i) is not int or not 0 <= i < len(blocks) for i in issue['block_ids'])
                    or not isinstance(issue.get('evidence_ids', []), list)
                    or any(not isinstance(e, str) or e not in read_ids for e in issue.get('evidence_ids', []))):
                raise ResearchTeamProtocolError('research_review_invalid_bindings')
        if verdict.get('status') == 'passed' and verdict['issues']:
            raise ResearchTeamProtocolError('invalid_review_verdict')
        assertions, issues = validate_audit(verdict, targets=targets, originals=sources, blocks=blocks)
        bound_claims = {c.claim_id: c for c in draft.report.atomic_claims}
        for audit in assertions:
            claim = bound_claims[audit.assertion_id]
            refs = {s.evidence_id for s in claim.supports}
            if audit.verdict == 'supported' and (set(audit.evidence_ids) != refs or any(
                    not any(s.evidence_id == eid and s.quote == quote for s in claim.supports)
                    for eid, quote in audit.supporting_quotes.items())):
                target = next(t for t in targets if t['assertion_id'] == audit.assertion_id)
                issues.append(ReviewIssue(issue_id=stable_id('rebind', claim.claim_id), kind='citation',
                    description='The audit relied on different supports from those bound to the displayed claim.',
                    suggestion='Rebind the claim to the actual supporting passages and review the new revision.',
                    block_ids=[target['block_id']], claim_ids=[claim.claim_id]))
        issues.extend(ReviewIssue.model_validate(i) for i in verdict.get('issues', []))
        whole = verdict.get('full_text_review', {})
        all_blocks = {b['block_id'] for b in blocks}
        used = set(map(int, re.findall(r'\[(\d+)\]', draft.report.markdown)))
        def checked(value, expected):
            return (isinstance(value, list) and all(type(i) is int for i in value)
                    and len(value) == len(set(value)) and set(value) == expected)
        if (not checked(whole.get('checked_block_ids'), all_blocks)
                or not checked(verdict.get('checked_block_ids'), all_blocks)
                or not checked(verdict.get('checked_citation_numbers'), used)
                or not whole.get('user_goal_assessment', '').strip() or not whole.get('scope_assessment', '').strip()):
            raise ResearchTeamProtocolError('research_full_text_audit_incomplete')
        for raw in [*whole.get('unmarked_claims', []), *whole.get('consistency_issues', [])]:
            if type(raw.get('block_id')) is not int or raw['block_id'] not in all_blocks:
                raise ResearchTeamProtocolError('research_full_text_issue_invalid')
            issues.append(ReviewIssue(issue_id=stable_id('whole', draft.draft_id, len(issues)), kind='coverage',
                description=raw['description'], suggestion=raw['suggestion'], block_ids=[raw['block_id']]))
        ids = {c.claim_id: c for c in draft.report.atomic_claims}
        if any(any(type(b) is not int or b not in all_blocks for b in issue.block_ids)
               or not set(issue.claim_ids).issubset(ids) for issue in issues):
            raise ResearchTeamProtocolError('research_review_issue_target_invalid')
        for cid in whole.get('compound_claims', []):
            if cid not in ids:
                raise ResearchTeamProtocolError('research_review_claim_invalid')
            target = next(t for t in targets if t['assertion_id'] == cid)
            issues.append(ReviewIssue(issue_id=stable_id('compound', cid), kind='structure', claim_ids=[cid],
                description='Split this compound proposition into independently supported atomic claims.',
                suggestion='Return multiple claims and their exact shared or separate text spans.', block_ids=[target['block_id']]))
        problems = self._structure(draft, context.plan.report_spec.language)
        max_words = context.plan.report_spec.max_words
        if max_words and len(re.sub(r'(?m)^#{1,6}\s+[^\n]*', '', draft.report.markdown).split()) > max_words:
            problems.append(f'Body exceeds the explicit {max_words}-word limit.')
        for problem in problems:
            issues.append(ReviewIssue(issue_id=stable_id('structure', draft.draft_id, problem), kind='structure',
                description=problem, suggestion='Correct the indicated format/binding constraint and return new atomic claim bindings.',
                block_ids=list(all_blocks)))
        if verdict.get('status') not in {'passed', 'not_passed'} or (verdict['status'] == 'not_passed' and not issues):
            raise ResearchTeamProtocolError('invalid_review_verdict')
        review = ReportReview(review_id=stable_id('review', draft.draft_id), research_id=rid, draft_id=draft.draft_id,
            revision=draft.revision, report_hash=draft.report_hash, reviewer_agent_id=agent_id,
            status='not_passed' if issues else 'passed', issues=issues, audit_version=3,
            checked_block_ids=list(all_blocks), checked_citation_numbers=sorted(used),
            assertion_checks=[a.model_dump() for a in assertions], coverage_checks=[], full_text_review=whole)
        if not cached:
            self._save('agent_step', key, AgentStep(step_id=key, research_id=rid, agent_id=agent_id,
                role='reviewer', action='audit_verdict', detail={'report_hash': draft.report_hash, 'verdict': verdict}))
        saved = self._save('report_review', review.review_id, review)
        self.repository.append_event(research_id=rid, event_key='review:' + review.review_id,
            event_type=ResearchEventType.REPORT_REVIEWED, stage='review_report',
            message=f'Atomic report review {review.revision}: {review.status}.',
            payload={'revision': review.revision, 'status': review.status})
        return saved

    @staticmethod
    def _blocks(markdown):
        from .model_client import ResearchModelClient
        cursor = 0
        result = []
        for item in ResearchModelClient._editable_blocks(markdown):
            start = markdown.index(item['text'], cursor)
            cursor = start + len(item['text'])
            result.append({**item, 'start': start, 'end': cursor})
        return result

    def repair(self, rid):
        context = self.context(rid)
        draft, review = self.latest_draft(rid), self.review(rid)
        if review.status != 'not_passed' or draft.revision > context.plan.budget.max_review_rounds:
            raise ResearchReviewRejected('research_review_not_passed')
        agent_id = stable_id('repair', rid, draft.revision + 1)
        self._record(context, agent_id, 'repair', 'started', {'task_id': 'repair'}, 0)
        scope = [d.doc_id for d in context.manifest.documents]
        observations = [s.detail for s in self._items('agent_step', rid)
                        if s.agent_id == agent_id and s.action == 'tool_result']
        decisions = [s for s in self._items('agent_step', rid) if s.agent_id == agent_id and s.action == 'decision']
        replay = decisions[-1] if decisions and decisions[-1].detail.get('action') == 'finish' else None
        json_recovery = any(s.detail.get('protocol_error', {}).get('code') in JSON_PROTOCOL_ERRORS for s in decisions)
        for iteration in range(len(decisions) - bool(replay), context.plan.budget.max_agent_iterations):
            budget = self._agent_budget(context, 'repair', iteration, agent_id, 8)
            try:
                decision = replay.detail if replay else self._repair_decision(context, agent_id, draft, review, observations, budget, json_recovery)
            except ResearchTeamProtocolError as exc:
                if str(exc) not in JSON_PROTOCOL_ERRORS:
                    raise
                json_recovery = True
                feedback = {'code': str(exc), 'hint': 'Return one complete root JSON action with the same review-targeted block IDs and atomic claims.'}
                self._record(context, agent_id, 'repair', 'decision', {'protocol_error': feedback}, iteration)
                observations.append({'protocol_error': feedback})
                if iteration + 1 >= context.plan.budget.max_agent_iterations:
                    raise ResearchTeamProtocolError('research_repair_protocol_invalid') from exc
                continue
            if not replay:
                self._record(context, agent_id, 'repair', 'decision', decision, iteration)
            replay = None
            if budget['must_finish'] and decision.get('action') != 'finish':
                continue
            if decision.get('action') in {'search', 'read'}:
                observations.append(self._tool(context, agent_id, 'repair', agent_id, decision['action'], decision, scope, 8))
                continue
            if decision.get('action') != 'finish':
                continue
            return self._apply_repair(context, agent_id, draft, review, decision)
        raise ResearchReviewRejected('research_repair_iteration_budget_exceeded')

    def _repair_decision(self, context, agent_id, draft, review, observations, budget, json_recovery):
        return self._json(context, 'repair',
                'You are a NEW repair subagent. Fix only the located review defects, not speculative new requirements. '
                'You may search/read inside global_files. Return {action:"search",query}, {action:"read",doc_id,locator}, '
                'or {action:"finish",edits:[{block_id,replacement,claims:[...]}]}. Every changed block needs a fresh complete atomic claim package. '
                'Claim offsets/text refer to replacement, not the old full report. Keep headings and unaffected supported text. '
                'Preserve or insert actual outer numeric citations in replacement using citation_map; the chapter-only no-marker rule below '
                'does not apply to replacement. Several replacement paragraphs are allowed if every factual span is bound. '
                'A factual edit invalidates old review. Preserve the ENTIRE explicit word limit. When must_finish, submit supported edits. '
                + CHAPTER_INSTRUCTIONS,
                {'agent_id': agent_id, 'task_id': 'repair', 'objective': context.plan.objective,
                 'report_spec': context.plan.report_spec.model_dump(mode='json'), 'issues': [i.model_dump() for i in review.issues],
                 'report_blocks': self._blocks(draft.report.markdown), 'atomic_claims': [c.model_dump() for c in draft.report.atomic_claims],
                 'citation_map': [{'number': c.number, 'doc_id': c.doc_id, 'locator': c.locator,
                                   'evidence_ids': c.evidence_ids} for c in self._repair_citations(context, draft)],
                 'global_files': [f.model_dump() for f in context.plan.source_files], 'observations': observations, 'budget': budget,
                 'json_protocol_recovery': json_recovery,
                 'evidence': [e.model_dump(mode='json') for e in self.repository.list_evidence(context.job.research_id)]})

    def _apply_repair(self, context, agent_id, draft, review, decision):
        rid = context.job.research_id
        edits = decision.get('edits', [])
        allowed = {b for i in review.issues for b in i.block_ids}
        if not edits or len({e.get('block_id') for e in edits}) != len(edits) or any(e.get('block_id') not in allowed for e in edits):
            raise ResearchTeamProtocolError('repair_changed_unreviewed_blocks')
        body = draft.report.markdown
        source_blocks = self._blocks(body)
        for edit in sorted(edits, key=lambda e: e['block_id'], reverse=True):
            replacement = edit.get('replacement')
            if (not isinstance(replacement, str) or not replacement.strip()
                    or re.search(r'(?m)^#', replacement)):
                raise ResearchTeamProtocolError('research_repair_replacement_invalid')
            target = source_blocks[edit['block_id']]
            body = body[:target['start']] + replacement + body[target['end']:]
        originals = {e.evidence_id: e for e in self.repository.list_evidence(rid)}
        changed = {e['block_id']: e for e in edits}
        claims = []
        delta = 0
        for old in source_blocks:
            new_start = old['start'] + delta
            edit = changed.get(old['block_id'])
            if edit:
                bound = bind_claims(edit.get('claims', []), edit['replacement'], originals,
                                    namespace=stable_id('repair-claims', agent_id, old['block_id']))
                claims.extend(c.model_copy(update={'start': new_start + c.start, 'end': new_start + c.end}) for c in bound)
                delta += len(edit['replacement']) - (old['end'] - old['start'])
            else:
                claims.extend(c.model_copy(update={'start': c.start + delta,
                                                   'end': c.end + delta}) for c in draft.report.atomic_claims
                              if old['start'] <= c.start and c.end <= old['end'])
        validate_positions(body, claims)
        report = draft.report.model_copy(update={'markdown': body, 'atomic_claims': claims,
            'citations': self._repair_citations(context, draft), 'revision': draft.revision + 1,
            'result_status': ResearchResultStatus.DEGRADED if any(c.kind == 'unconfirmed' for c in claims) else draft.report.result_status,
            'review_status': 'not_reviewed', 'review_id': None, 'coordinator_approved': False})
        saved = self._draft(context, report, agent_id, draft.draft_id)
        self._save('agent_result', agent_id, AgentResult(agent_id=agent_id, research_id=rid, role='repair',
            task_id='repair', status='succeeded', evidence_ids=list(originals)))
        self.repository.append_event(research_id=rid, event_key='revision:' + saved.draft_id,
            event_type=ResearchEventType.REPORT_REVISED, stage='repair_report',
            message=f'Independent repair submitted revision {report.revision}; every changed claim requires fresh review.',
            payload={'revision': report.revision})
        return saved
