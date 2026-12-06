"""Auditable semantic/coverage checks; quote identity is not entailment."""
from __future__ import annotations

import re
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

from agent.schemas.research import AtomicSupport

from .team_contracts import ReviewIssue


class AuditedPassage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_id: str
    quote: str


class AssertionCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assertion_id: str
    verdict: Literal["supported", "unsupported", "contradicted", "uncertain"]
    claim_type: Literal["direct", "inference", "absence"]
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)
    supporting_quotes: dict[str, str] = Field(default_factory=dict, max_length=20)
    supporting_passages: list[AuditedPassage] = Field(default_factory=list, max_length=100)
    rationale: str = Field(min_length=1, max_length=1500)
    scope_note: str = Field(default="", max_length=1000)
    counterevidence_checked: str = Field(default="", max_length=1500)


def validate_audit(verdict: dict, *, targets: list[dict], originals: list[dict],
                   blocks: list[dict]) -> tuple[list[AssertionCheck], list[ReviewIssue]]:
    def normalize(value):
        # Observed compatible-provider decoration. Accept this exact null note,
        # not arbitrary fields, alternate verdicts or missing audit records.
        if isinstance(value, dict) and value.get("supporting_quotes_note", False) is None:
            return {k: v for k, v in value.items() if k != "supporting_quotes_note"}
        return value
    assertions = [AssertionCheck.model_validate(normalize(v)) for v in verdict.get("assertion_checks", [])]
    for index, audit in enumerate(assertions):
        if audit.supporting_passages and audit.supporting_quotes:
            passages = {(p.evidence_id, p.quote) for p in audit.supporting_passages}
            if not set(audit.supporting_quotes.items()) <= passages:
                raise ValueError(f"research_review_conflicting_quotes:assertion_checks.{index}")
    expected = {t["assertion_id"]: t for t in targets}
    if len(assertions) != len(expected) or {a.assertion_id for a in assertions} != set(expected):
        raise ValueError("research_review_audit_incomplete")
    evidence = {eid: s['original']['excerpt'] for s in originals
                for eid in [s['original']['evidence_id'], *s.get('evidence_aliases', [])]}
    issues = []
    for audit in assertions:
        target = expected[audit.assertion_id]
        cited = set(map(int, re.findall(r"\[(\d+)\]", blocks[target["block_id"]]["text"])))
        cited_evidence = {eid for s in originals if s['citation_number'] in cited
                          for eid in [s['original']['evidence_id'], *s.get('evidence_aliases', [])]}
        quotes = [(p.evidence_id, p.quote) for p in audit.supporting_passages] or list(audit.supporting_quotes.items())
        if (not set(audit.evidence_ids).issubset(evidence)
                or not {eid for eid, _ in quotes}.issubset(audit.evidence_ids)
                or any(not q.strip() or q not in evidence[e] for e, q in quotes)):
            raise ValueError("research_review_quote_binding_invalid")
        if audit.verdict == "supported":
            if target.get('unconfirmed') and not audit.evidence_ids and audit.scope_note.strip():
                continue  # Supported uncertainty framing, never a verified fact.
            if (not audit.evidence_ids or {eid for eid, _ in quotes} != set(audit.evidence_ids)
                    or not set(audit.evidence_ids).issubset(cited_evidence)):
                raise ValueError("research_review_support_missing")
            if ((target["negative_or_exclusive"] or audit.claim_type == "absence")
                    and not audit.counterevidence_checked.strip()):
                raise ValueError("research_review_countercheck_missing")
            if audit.claim_type == "absence" and not audit.scope_note.strip():
                raise ValueError("research_review_absence_scope_missing")
        else:
            issues.append(ReviewIssue(issue_id="audit-" + audit.assertion_id,
                kind="contradiction" if audit.verdict == "contradicted" else "unsupported",
                description=audit.rationale, suggestion="Remove or narrow this assertion using the original evidence and stated scope.",
                block_ids=[target["block_id"]], evidence_ids=audit.evidence_ids))
    return assertions, issues


def matches_bound_support(audit: AssertionCheck, supports: list[AtomicSupport]) -> bool:
    """A verbatim subquote still refers to the same bound passage."""
    selected = ([(p.evidence_id, p.quote) for p in audit.supporting_passages]
                or list(audit.supporting_quotes.items()))
    return (set(audit.evidence_ids) == {s.evidence_id for s in supports}
            and all(any(s.evidence_id == eid and quote in s.quote for s in supports) for eid, quote in selected)
            and all(any(s.evidence_id == eid and quote in s.quote for eid, quote in selected) for s in supports))
