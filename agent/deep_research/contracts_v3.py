"""Versioned payload contracts for the next Discovery workflow.

These contracts are opt-in. Existing workflow entities retain their original schema.
"""
from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
PROTOCOL_VERSION = "research.discovery.v3"


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Envelope(Contract):
    protocol_version: Literal["research.discovery.v3"] = PROTOCOL_VERSION
    research_id: Text
    plan_version: int = Field(ge=1)
    artifact_id: Text
    revision: int = Field(ge=1)
    producer_step_id: Text
    input_digest: Text


class Support(Contract):
    evidence_id: Text
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, gt=0)
    quote: Text | None = None


class Finding(Contract):
    local_key: Text
    fact: Text
    conditions: list[Text]
    kind: Literal["direct", "inference"]
    supports: list[Support] = Field(min_length=1)
    reasoning_basis: str = ""


class Gap(Contract):
    description: Text
    examined_evidence_ids: list[Text]
    reason: Text


class Search(Contract):
    action: Literal["search"]
    query: Text


class Read(Contract):
    action: Literal["read"]
    doc_id: Text
    locator: Text


class Finish(Contract):
    action: Literal["finish"]
    findings: list[Finding]
    gaps: list[Gap]


ResearchAction = Annotated[Search | Read | Finish, Field(discriminator="action")]


class Assertion(Contract):
    statement: Text
    finding_ids: list[Text] = Field(min_length=1)
    kind: Literal["direct", "inference"]
    reasoning_basis: str = ""


class Block(Contract):
    text: Text
    kind: Literal["facts", "scope_note"]
    assertions: list[Assertion]


class WritingDelivery(Contract):
    blocks: list[Block] = Field(min_length=1)


class Issue(Contract):
    remedy: Literal["rewrite", "rebind"] = "rewrite"
    local_key: Text
    target_id: Text
    block_ids: list[Text]
    assertion_ids: list[Text]
    evidence_ids: list[Text]
    description: Text
    suggested_action: Text


class ReviewResult(Contract):
    verdict: Literal["supported", "unsupported", "contradicted", "uncertain"]
    reason: Text
    support_quote_ids: list[Text]
    issues: list[Issue]


class BatchReviewItem(ReviewResult):
    assertion_id: Text


class BatchReview(Contract):
    results: list[BatchReviewItem] = Field(min_length=1, max_length=4)


class WholeCheck(Contract):
    check_id: Text
    verdict: Literal["pass", "issue"]
    reason: Text
    issue_keys: list[Text]


class WholeReview(Contract):
    checks: list[WholeCheck] = Field(min_length=1)
    issues: list[Issue]


class Patch(Contract):
    block_id: Text
    replacement: Block


class RevisionDelivery(Contract):
    replacements: list[Patch] = Field(min_length=1)


class EvidenceRebind(Contract):
    finding_ids: list[Text] = Field(min_length=1)


class ReleaseReceipt(Contract):
    draft_digest: Text
    review_ids: list[Text] = Field(min_length=1)
    authorization_digest: Text
    source_digest: Text


class DeliveryError(ValueError):
    def __init__(self, code, path, target_id):
        super().__init__(code)
        self.code, self.path, self.target_id = code, path, target_id


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                      separators=(",", ":")).encode()).hexdigest()


def payload_schema(kind):
    """Generate the provider schema and prompt schema from one executable type."""
    return TypeAdapter(kind).json_schema()


def validate_delivery(kind, raw, *, target_id, evidence=None, finding_ids=(),
                      quote_ids=(), check_ids=(), allowed_blocks=(), forbidden_texts=(),
                      claim_blocks=None, issue_evidence_ids=None, preserve_assertions=None,
                      batch_targets=None):
    """Validate shape and target-local references before persisting a payload."""
    from pydantic import ValidationError
    try:
        value = TypeAdapter(kind).validate_python(raw, strict=True)
    except ValidationError as exc:
        first = exc.errors(include_input=False, include_context=False)[0]
        raise DeliveryError("research_contract_shape_invalid", list(first["loc"]), target_id) from exc

    def require(condition, code, path):
        if not condition:
            raise DeliveryError(code, path, target_id)

    def unique(items, path):
        require(len(items) == len(set(items)), "research_contract_duplicate", path)

    if isinstance(value, Finish):
        unique([f.local_key for f in value.findings], ["findings"])
        for i, finding in enumerate(value.findings):
            require(finding.kind != "inference" or finding.reasoning_basis.strip(),
                    "research_contract_basis_required", ["findings", i])
            for j, support in enumerate(finding.supports):
                text = (evidence or {}).get(support.evidence_id)
                path = ["findings", i, "supports", j]
                require(isinstance(text, str), "research_contract_evidence_invalid", path)
                if support.quote is not None:
                    require(support.start is None and support.end is None,
                            "research_contract_evidence_invalid", path)
                    start = text.find(support.quote)
                    require(start >= 0 and text.find(support.quote, start + 1) < 0,
                            "research_contract_evidence_invalid", path)
                    support.start = start
                    support.end = start + len(support.quote)
                    support.quote = None
                else:
                    require(support.start is not None and support.end is not None
                            and 0 <= support.start < support.end <= len(text)
                            and text[support.start:support.end].strip(),
                            "research_contract_evidence_invalid", path)
        for i, gap in enumerate(value.gaps):
            require(set(gap.examined_evidence_ids) <= set(evidence or {}),
                    "research_contract_evidence_invalid", ["gaps", i])
    if isinstance(value, (WritingDelivery, RevisionDelivery)):
        blocks = value.blocks if isinstance(value, WritingDelivery) else [p.replacement for p in value.replacements]
        if isinstance(value, RevisionDelivery):
            ids = [p.block_id for p in value.replacements]
            unique(ids, ["replacements"])
            require(set(ids) <= set(allowed_blocks), "research_contract_patch_scope", ["replacements"])
            for index, patch in enumerate(value.replacements):
                expected = set((preserve_assertions or {}).get(patch.block_id, ()))
                observed = {assertion.statement for assertion in patch.replacement.assertions}
                require(expected <= observed, "research_contract_patch_drops_unaffected_claim",
                        ["replacements", index, "replacement", "assertions"])
        for i, block in enumerate(blocks):
            require(" ".join(block.text.split()) not in {" ".join(t.split()) for t in forbidden_texts},
                    "research_contract_echo", ["blocks", i, "text"])
            require(bool(block.assertions) == (block.kind == "facts"),
                    "research_contract_assertions_required", ["blocks", i])
            for j, assertion in enumerate(block.assertions):
                unique(assertion.finding_ids, ["blocks", i, "assertions", j])
                require(set(assertion.finding_ids) <= set(finding_ids),
                        "research_contract_finding_invalid", ["blocks", i, "assertions", j])
                require(assertion.kind != "inference" or assertion.reasoning_basis.strip(),
                        "research_contract_basis_required", ["blocks", i, "assertions", j])
    if isinstance(value, EvidenceRebind):
        unique(value.finding_ids, ["finding_ids"])
        require(set(value.finding_ids) <= set(finding_ids),
                "research_contract_finding_invalid", ["finding_ids"])
    if isinstance(value, BatchReview):
        ids = [row.assertion_id for row in value.results]
        require(len(ids) == len(set(ids)) and set(ids) == set(batch_targets or {}),
                "research_contract_checks_incomplete", ["results"])
        for index, row in enumerate(value.results):
            try:
                validate_delivery(ReviewResult, row.model_dump(exclude={"assertion_id"}),
                                  target_id=row.assertion_id, **batch_targets[row.assertion_id])
            except DeliveryError as exc:
                raise DeliveryError(exc.code, ["results", index, *exc.path], target_id) from exc
    if isinstance(value, ReviewResult):
        unique(value.support_quote_ids, ["support_quote_ids"])
        require(set(value.support_quote_ids) <= set(quote_ids),
                "research_contract_quote_invalid", ["support_quote_ids"])
        if value.verdict == "supported":
            require(set(value.support_quote_ids) == set(quote_ids) and not value.issues,
                    "research_contract_audit_incomplete", ["support_quote_ids"])
        else:
            require(bool(value.issues), "research_contract_issue_required", ["issues"])
    if isinstance(value, WholeReview):
        unique([c.check_id for c in value.checks], ["checks"])
        require({c.check_id for c in value.checks} == set(check_ids),
                "research_contract_checks_incomplete", ["checks"])
        unique([issue.local_key for issue in value.issues], ["issues"])
        keys = {issue.local_key for issue in value.issues}
        for i, check in enumerate(value.checks):
            require((bool(check.issue_keys) == (check.verdict == "issue"))
                    and set(check.issue_keys) <= keys,
                    "research_contract_issue_invalid", ["checks", i])
    if isinstance(value, (ReviewResult, WholeReview)):
        for i, issue in enumerate(value.issues):
            require(issue.target_id == target_id and set(issue.block_ids) <= set(allowed_blocks),
                    "research_contract_issue_scope", ["issues", i])
            if claim_blocks is not None:
                require(bool(issue.block_ids) and all(claim_blocks.get(key) in issue.block_ids
                        for key in issue.assertion_ids), "research_contract_issue_scope", ["issues", i, "assertion_ids"])
            if issue_evidence_ids is not None:
                require(set(issue.evidence_ids) <= set(issue_evidence_ids),
                        "research_contract_issue_scope", ["issues", i, "evidence_ids"])
    return value
