from deep_research.contract_artifacts_v3 import (
    ApprovedPlan, Direction, Evidence, AcceptedFinding, WritingTarget,
    FrozenDraft, ReviewReceipt, issue_release, validate_evidence, validate_finding, validate_writing_target,
)
from deep_research.contracts_v3 import (
    Envelope, Finding, Finish, WritingDelivery, ReviewResult, WholeReview,
    ReleaseReceipt, validate_delivery, digest,
)
from deep_research.contract_journal_v3 import DeliveryJournal
import pytest


def envelope(key):
    return Envelope(research_id="example", plan_version=1, artifact_id=key, revision=1,
                    producer_step_id=key, input_digest="fixture")


@pytest.mark.parametrize("storage", [":memory:", "sqlite"])
def test_two_document_dependency_replay(tmp_path, storage):
    plan = ApprovedPlan(envelope=envelope("plan"), requirements={"compare": "Compare and preserve limits."},
                        source_versions={"aurora": "1", "birch": "1"},
                        directions=[Direction(task_id=key, question="Investigate.", requirement_ids=["compare"],
                                              source_ids=[key], dependencies=[]) for key in ("aurora", "birch")],
                        approval_id="approval", max_calls=20, max_tokens=2000)
    evidence, findings = {}, {}
    for key, text in (("aurora", "No multilingual expansion."), ("birch", "Only one retry.")):
        item = Evidence(envelope=envelope("e-" + key), task_id=key, doc_id=key, source_version="1",
                        content_hash=digest(text), locator="line:1", excerpt=text)
        validate_evidence(item, plan)
        evidence[item.envelope.artifact_id] = item
        proposal = Finding(local_key=key, fact=text, conditions=[], kind="direct",
                           supports=[{"evidence_id": item.envelope.artifact_id, "start": 0, "end": len(text)}])
        finding = AcceptedFinding(envelope=envelope("f-" + key), task_id=key, proposal=proposal,
                                  evidence_revisions={item.envelope.artifact_id: "1"})
        validate_finding(finding, plan, evidence)
        findings[finding.envelope.artifact_id] = finding
    journal = DeliveryJournal(":memory:" if storage == ":memory:" else tmp_path / "replay.db")
    blocks = {}
    for section in ("summary", "analysis", "limitations"):
        target = WritingTarget(envelope=envelope(section), section=section, max_words=60,
                               finding_revisions={key: "1" for key in findings})
        validate_writing_target(target, plan, findings)
        raw = {"blocks": [{"text": "Aurora lacks multilingual expansion; Birch permits one retry.",
                           "kind": "facts", "assertions": [
                               {"statement": item.proposal.fact, "finding_ids": [key], "kind": "direct"}
                               for key, item in findings.items()]}]}
        blocks[section] = journal.execute(section, WritingDelivery, lambda request: raw,
            inputs=target.model_dump(mode="json"), reserve_tokens=100, token_limit=200,
            finding_ids=list(findings))
    draft = FrozenDraft(envelope=envelope("draft"), targets=blocks,
                        finding_revisions={key: "1" for key in findings},
                        report_digest=digest({key: value.model_dump(mode="json") for key, value in blocks.items()}))
    for key in findings:
        assert validate_delivery(ReviewResult, {"verdict": "supported", "reason": "Original checked.",
            "support_quote_ids": ["q1"], "issues": []}, target_id=key, quote_ids=["q1"])
    whole = validate_delivery(WholeReview, {"checks": [
        {"check_id": key, "verdict": "pass", "reason": "Covered.", "issue_keys": []}
        for key in ("compare", "conditions")], "issues": []},
        target_id="whole", check_ids=["compare", "conditions"])
    receipts = [ReviewReceipt(review_id=key, draft_digest=draft.report_digest,
                              dependency_digest=digest(draft.finding_revisions),
                              protocol_version="research.discovery.v3", target_ids=[key], passed=True)
                for key in (*findings, "whole")]
    gate = dict(receipts=receipts, required_targets=[*findings, "whole"], authorization_digest="fixture-auth",
                expected_source_digest=digest(plan.source_versions),
                current_source_digest=digest(plan.source_versions), cancelled=False)
    receipt = issue_release(draft, **gate)
    with pytest.raises(ValueError, match="release_source_invalid"):
        issue_release(draft, **{**gate, "cancelled": True})
    with pytest.raises(ValueError, match="release_source_invalid"):
        issue_release(draft, **{**gate, "current_source_digest": "changed"})
    with pytest.raises(ValueError, match="release_review_invalid"):
        issue_release(draft, **{**gate, "receipts": [
            receipts[0].model_copy(update={"draft_digest": "old"}), *receipts[1:]]})
    assert receipt.draft_digest == draft.report_digest and whole.checks
    stale = evidence["e-aurora"].model_copy(update={"source_version": "2"})
    with pytest.raises(ValueError, match="source_scope_invalid"):
        validate_evidence(stale, plan)
    with pytest.raises(ValueError, match="finding_revision_invalid"):
        validate_writing_target(target.model_copy(update={"finding_revisions": {"missing": "1"}}), plan, findings)
    journal.close()
