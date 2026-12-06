"""Stage-one contract acceptance with deterministic public fixtures."""
import pytest
from deep_research.contracts_v3 import (
    BatchReview, DeliveryError, Finish, WritingDelivery, ReviewResult, WholeReview,
    validate_delivery, payload_schema,
)


def test_batch_review_requires_every_assertion_and_its_own_quotes():
    targets = {"a": {"quote_ids": ["q1"]}, "b": {"quote_ids": ["q2"]}}
    first = {"assertion_id": "a", "verdict": "supported", "reason": "Matches.",
             "support_quote_ids": ["q1"], "issues": []}
    second = {**first, "assertion_id": "b", "support_quote_ids": ["q2"]}
    assert validate_delivery(BatchReview, {"results": [second, first]},
                             target_id="batch", batch_targets=targets)
    for rows in ([first], [first, first]):
        with pytest.raises(DeliveryError, match="checks_incomplete"):
            validate_delivery(BatchReview, {"results": rows}, target_id="batch", batch_targets=targets)
    with pytest.raises(DeliveryError, match="quote_invalid") as error:
        validate_delivery(BatchReview, {"results": [first, {**second, "support_quote_ids": ["q1"]}]},
                          target_id="batch", batch_targets=targets)
    assert error.value.path[:2] == ["results", 1]


def test_findings_then_writing_and_joint_review():
    finding = {"local_key": "f1", "fact": "One retry.", "conditions": ["No results."],
               "kind": "direct", "supports": [{"evidence_id": "e1", "start": 0, "end": 10}]}
    result = validate_delivery(Finish, {"action": "finish", "findings": [finding], "gaps": []},
                               target_id="task1", evidence={"e1": "One retry."})
    assert result.findings[0].fact == "One retry."
    raw = {"blocks": [{"text": "One retry.", "kind": "facts", "assertions": [
        {"statement": "One retry.", "finding_ids": ["f1"], "kind": "direct"}]}]}
    assert validate_delivery(WritingDelivery, raw, target_id="summary", finding_ids=["f1"])
    with pytest.raises(DeliveryError, match="finding_invalid"):
        validate_delivery(WritingDelivery, raw, target_id="summary")
    with pytest.raises(DeliveryError, match="echo"):
        validate_delivery(WritingDelivery, raw, target_id="summary", finding_ids=["f1"],
                          forbidden_texts=["One retry."])
    audit = {"verdict": "supported", "reason": "Both passages checked.",
             "support_quote_ids": ["q1"], "issues": []}
    with pytest.raises(DeliveryError, match="audit_incomplete"):
        validate_delivery(ReviewResult, audit, target_id="a1", quote_ids=["q1", "q2"])
    audit["support_quote_ids"].append("q2")
    assert validate_delivery(ReviewResult, audit, target_id="a1", quote_ids=["q1", "q2"])


@pytest.mark.parametrize("raw", [[], {"chapters": []}, {"blocks": []},
                                {"blocks": [{"text": "a", "kind": "facts", "assertions": []}]}])
def test_invalid_delivery_is_located(raw):
    with pytest.raises(DeliveryError) as error:
        validate_delivery(WritingDelivery, raw, target_id="summary")
    assert error.value.target_id == "summary"


def test_whole_review_requires_exact_checks():
    raw = {"checks": [{"check_id": "goal", "verdict": "pass", "reason": "Covered.", "issue_keys": []}],
           "issues": []}
    with pytest.raises(DeliveryError, match="checks_incomplete"):
        validate_delivery(WholeReview, raw, target_id="whole", check_ids=["goal", "conditions"])
    assert payload_schema(WritingDelivery)["additionalProperties"] is False

@pytest.mark.parametrize("excerpt, valid", [("Start. Exact quote. End.", True), ("Exact quote. Exact quote.", False)])
def test_v3_maps_only_a_unique_verbatim_quote_to_offsets(excerpt, valid):
    raw = {"action": "finish", "gaps": [], "findings": [{
        "local_key": "f", "fact": "Exact quote.", "conditions": [], "kind": "direct",
        "supports": [{"evidence_id": "e", "quote": "Exact quote."}]
    }]}
    if not valid:
        with pytest.raises(DeliveryError, match="evidence_invalid"):
            validate_delivery(Finish, raw, target_id="direction", evidence={"e": excerpt})
        return
    support = validate_delivery(Finish, raw, target_id="direction", evidence={"e": excerpt}).findings[0].supports[0]
    assert excerpt[support.start:support.end] == "Exact quote."

def test_finish_only_normalizes_explicit_finding_rows_but_rejects_action_batches(monkeypatch):
    import json
    from deep_research.team import ResearchRoleModel, ResearchResponseShapeError

    model = ResearchRoleModel(api_base="https://model.test", api_key="fixture", model="fixture")
    rows = [{"local_key": key, "fact": "A documented fact.", "conditions": [], "kind": "direct",
             "supports": [{"evidence_id": key, "quote": "A documented fact."}]} for key in ("e1", "e2")]
    monkeypatch.setattr(model.client, "_chat", lambda payload: {"choices": [
        {"finish_reason": "stop", "message": {"content": json.dumps(rows)}}]})
    target = {"protocol_version": "research.discovery.v3", "finish_only": True}
    raw = model.json("explorer", "Return the findings.", target)
    assert len(validate_delivery(Finish, raw, target_id="direction",
        evidence={key: "A documented fact." for key in ("e1", "e2")}).findings) == 2
    rows[:] = [{"action": "read", "doc_id": key, "locator": "line:1-1"} for key in ("a", "b")]
    with pytest.raises(ResearchResponseShapeError):
        model.json("explorer", "Return the findings.", target)

def test_adjacent_generated_citations_do_not_consume_report_word_allowance():
    from deep_research.discovery import DiscoveryCoordinator
    assert DiscoveryCoordinator._word_count("## Summary\n\n" + "word " * 180 + "[1][2]") == 180

def test_revision_preserves_unaffected_assertions_in_the_same_block():
    from deep_research.contracts_v3 import RevisionDelivery

    raw = {"replacements": [{"block_id": "2", "replacement": {
        "text": "The selected sources describe different mechanisms.",
        "kind": "scope_note", "assertions": []}}]}
    with pytest.raises(DeliveryError, match="drops_unaffected_claim"):
        validate_delivery(RevisionDelivery, raw, target_id="repair", allowed_blocks=["2"],
                          preserve_assertions={"2": ["Birch allows at most one retry."]})
