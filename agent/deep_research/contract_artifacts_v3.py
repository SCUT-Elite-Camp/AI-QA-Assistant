"""Program-owned relationships for the v3 protocol."""
from __future__ import annotations

from pydantic import Field, model_validator
from .contracts_v3 import Contract, Text, Envelope, Finding, WritingDelivery, digest


class Direction(Contract):
    task_id: Text
    question: Text
    requirement_ids: list[Text] = Field(min_length=1)
    source_ids: list[Text] = Field(min_length=1)
    dependencies: list[Text]


class ApprovedPlan(Contract):
    envelope: Envelope
    requirements: dict[Text, Text]
    source_versions: dict[Text, Text]
    directions: list[Direction] = Field(min_length=1)
    approval_id: Text
    max_calls: int = Field(gt=0)
    max_tokens: int = Field(gt=0)

    @model_validator(mode="after")
    def relationships(self):
        tasks = {task.task_id: task for task in self.directions}
        if len(tasks) != len(self.directions):
            raise ValueError("research_contract_duplicate_task")
        covered = set()
        pending = set(tasks)
        done = set()
        for task in self.directions:
            if (not set(task.requirement_ids) <= self.requirements.keys()
                    or not set(task.source_ids) <= self.source_versions.keys()
                    or not set(task.dependencies) <= tasks.keys()
                    or len(task.dependencies) != len(set(task.dependencies))):
                raise ValueError("research_contract_plan_reference_invalid")
            covered.update(task.requirement_ids)
        if covered != self.requirements.keys():
            raise ValueError("research_contract_requirement_unassigned")
        while pending:
            ready = {key for key in pending if set(tasks[key].dependencies) <= done}
            if not ready:
                raise ValueError("research_contract_dependency_cycle")
            done.update(ready)
            pending.difference_update(ready)
        return self


class Evidence(Contract):
    envelope: Envelope
    task_id: Text
    doc_id: Text
    source_version: Text
    content_hash: Text
    locator: Text
    excerpt: Text


class AcceptedFinding(Contract):
    envelope: Envelope
    task_id: Text
    proposal: Finding
    evidence_revisions: dict[Text, Text]


class WritingTarget(Contract):
    envelope: Envelope
    section: Text
    finding_revisions: dict[Text, Text] = Field(min_length=1)
    max_words: int = Field(gt=0)


class FrozenDraft(Contract):
    envelope: Envelope
    targets: dict[Text, WritingDelivery] = Field(min_length=1)
    finding_revisions: dict[Text, Text]
    report_digest: Text

    @model_validator(mode="after")
    def content_identity(self):
        content = {key: value.model_dump(mode="json") for key, value in self.targets.items()}
        if digest(content) != self.report_digest:
            raise ValueError("research_contract_draft_digest_invalid")
        for target in self.targets.values():
            for block in target.blocks:
                for claim in block.assertions:
                    if not set(claim.finding_ids) <= self.finding_revisions.keys():
                        raise ValueError("research_contract_draft_reference_invalid")
        return self


def require_parent(child, parent):
    """Reject cross-job, cross-plan, stale and unsupported protocol references."""
    fields = ("protocol_version", "research_id", "plan_version")
    if any(getattr(child, key) != getattr(parent, key) for key in fields):
        raise ValueError("research_contract_parent_version_mismatch")


def validate_evidence(evidence, plan):
    require_parent(evidence.envelope, plan.envelope)
    task = next((item for item in plan.directions if item.task_id == evidence.task_id), None)
    if (task is None or evidence.doc_id not in task.source_ids
            or plan.source_versions.get(evidence.doc_id) != evidence.source_version):
        raise ValueError("research_contract_source_scope_invalid")


def validate_finding(finding, plan, evidence):
    from .contracts_v3 import Finish, validate_delivery
    require_parent(finding.envelope, plan.envelope)
    selected = {}
    for ref, revision in finding.evidence_revisions.items():
        item = evidence.get(ref)
        if item is None:
            raise ValueError("research_contract_evidence_missing")
        validate_evidence(item, plan)
        if item.task_id != finding.task_id or str(item.envelope.revision) != revision:
            raise ValueError("research_contract_evidence_revision_invalid")
        selected[ref] = item.excerpt
    if set(finding.evidence_revisions) != {item.evidence_id for item in finding.proposal.supports}:
        raise ValueError("research_contract_evidence_set_invalid")
    validate_delivery(Finish, {"action": "finish", "findings": [finding.proposal.model_dump()], "gaps": []},
                      target_id=finding.task_id, evidence=selected)


def validate_writing_target(target, plan, findings):
    require_parent(target.envelope, plan.envelope)
    for ref, revision in target.finding_revisions.items():
        finding = findings.get(ref)
        if finding is None or str(finding.envelope.revision) != revision:
            raise ValueError("research_contract_finding_revision_invalid")
        require_parent(finding.envelope, target.envelope)

class ReviewReceipt(Contract):
    review_id: Text
    draft_digest: Text
    dependency_digest: Text
    protocol_version: Text
    target_ids: list[Text] = Field(min_length=1)
    passed: bool


def issue_release(draft, *, receipts, required_targets, authorization_digest,
                  expected_source_digest, current_source_digest, cancelled):
    """Program gate; caller supplies freshly checked source and identity context."""
    from .contracts_v3 import ReleaseReceipt, PROTOCOL_VERSION
    if cancelled or expected_source_digest != current_source_digest or not authorization_digest:
        raise ValueError("research_contract_release_source_invalid")
    covered = []
    for receipt in receipts:
        if (not receipt.passed or receipt.draft_digest != draft.report_digest
                or receipt.protocol_version != PROTOCOL_VERSION
                or receipt.dependency_digest != digest(draft.finding_revisions)):
            raise ValueError("research_contract_release_review_invalid")
        covered.extend(receipt.target_ids)
    if (len(covered) != len(set(covered)) or set(covered) != set(required_targets)
            or not covered or len({receipt.review_id for receipt in receipts}) != len(receipts)):
        raise ValueError("research_contract_release_incomplete")
    return ReleaseReceipt(draft_digest=draft.report_digest, review_ids=[r.review_id for r in receipts],
                          authorization_digest=authorization_digest, source_digest=current_source_digest)
