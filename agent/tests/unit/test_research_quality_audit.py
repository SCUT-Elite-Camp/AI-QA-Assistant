"""Regression contracts for semantic audit omissions and exaggerated absence."""
import copy

import pytest

from deep_research.quality import validate_audit


def case(text="The policy selects Top-K. [1]"):
    blocks = [{"block_id": 0, "text": text}]
    targets = [{'assertion_id': 'claim-1', 'block_id': 0, 'text': text,
                'negative_or_exclusive': 'No ' in text or 'not specified' in text}]
    originals = [{"citation_number": 1, "original": {"evidence_id": "e1",
        "excerpt": "IntentPolicy selects Top-K. EvidenceGate tests eligible excerpts and target coverage."}}]
    verdict = {"assertion_checks": [{"assertion_id": t["assertion_id"], "verdict": "supported",
        "claim_type": "direct", "evidence_ids": ["e1"], "supporting_quotes": {"e1": "IntentPolicy selects Top-K."},
        "rationale": "The mechanism is explicitly described.", "counterevidence_checked": ""} for t in targets]}
    return verdict, {"targets": targets, "originals": originals, "blocks": blocks}


def test_counts_only_review_is_no_longer_an_audit():
    _, inputs = case()
    with pytest.raises(ValueError, match="research_review_audit_incomplete"):
        validate_audit({"status": "passed", "checked_block_ids": [0], "checked_citation_numbers": [1]}, **inputs)


def test_conflicting_quote_representations_are_rejected():
    verdict, inputs = case()
    verdict["assertion_checks"][0]["supporting_passages"] = [
        {"evidence_id": "e1", "quote": "EvidenceGate tests eligible excerpts"}
    ]
    with pytest.raises(ValueError, match="research_review_conflicting_quotes"):
        validate_audit(verdict, **inputs)


def test_whole_review_array_requires_unique_complete_fields(monkeypatch):
    import json
    from deep_research.team import ResearchRoleModel, ResearchResponseShapeError

    model = ResearchRoleModel(api_base="https://model.test", api_key="test", model="example-model")
    parts = [{"status": "passed"}, {"issues": []}, {"checked_block_ids": [0]},
             {"checked_citation_numbers": [1]}, {"full_text_review": {}}]
    monkeypatch.setattr(model.client, "_chat", lambda payload: {
        "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(parts)}}]
    })
    data = {"phase": "whole_report_review"}
    assert model.json("reviewer", "Review the whole report.", data)["status"] == "passed"
    parts[-1] = {"status": "passed"}
    with pytest.raises(ResearchResponseShapeError) as error:
        model.json("reviewer", "Review the whole report.", data)
    assert error.value.feedback["items"][0]["fields"] == ["status"]


@pytest.mark.parametrize("mutation,code", [
    (lambda v: v["assertion_checks"].clear(), "audit_incomplete"),
    (lambda v: v["assertion_checks"].append(copy.deepcopy(v["assertion_checks"][0])), "audit_incomplete"),
    (lambda v: v["assertion_checks"][0].update(supporting_quotes={"e1": "Not in the original"}), "quote_binding_invalid"),
])
def test_incomplete_or_fabricated_audit_fails(mutation, code):
    verdict, inputs = case()
    mutation(verdict)
    with pytest.raises(ValueError, match=code):
        validate_audit(verdict, **inputs)


def test_negative_claim_requires_counterevidence_check_even_with_a_real_quote():
    verdict, inputs = case("No selection policy exists beyond fusion. [1]")
    with pytest.raises(ValueError, match="countercheck_missing"):
        validate_audit(verdict, **inputs)


def test_absence_claim_requires_examined_scope():
    verdict, inputs = case("Exact numeric weights are not specified. [1]")
    verdict["assertion_checks"][0].update(claim_type="absence", counterevidence_checked="Checked described policy and gates.")
    with pytest.raises(ValueError, match="absence_scope_missing"):
        validate_audit(verdict, **inputs)


def test_real_quote_from_wrong_citation_is_rejected():
    verdict, inputs = case()
    inputs["originals"][0]["citation_number"] = 2
    with pytest.raises(ValueError, match="support_missing"):
        validate_audit(verdict, **inputs)


def test_conflicting_detail_forces_issue_despite_top_level_pass():
    verdict, inputs = case("No selection rule exists. [1]")
    verdict.update(status="passed", issues=[])
    verdict["assertion_checks"][0].update(verdict="contradicted", rationale="The original explicitly describes Top-K selection.")
    _, issues = validate_audit(verdict, **inputs)
    assert issues[0].kind == "contradiction" and issues[0].block_ids == [0]








def test_observed_null_quote_note_normalizes_without_weakening_support_checks():
    verdict, inputs = case()
    verdict['assertion_checks'][0]['supporting_quotes_note'] = None
    assertions, issues = validate_audit(verdict, **inputs)
    assert assertions and not issues
    verdict['assertion_checks'][0]['supporting_quotes'] = {'e1': 'Not in the source'}
    with pytest.raises(ValueError, match='quote_binding_invalid'):
        validate_audit(verdict, **inputs)


def test_non_null_or_arbitrary_quote_decoration_remains_invalid():
    verdict, inputs = case()
    verdict['assertion_checks'][0]['supporting_quotes_note'] = 'Trust the model instead of the original.'
    with pytest.raises(ValueError):
        validate_audit(verdict, **inputs)

def test_verbatim_excerpt_elsewhere_in_same_source_requires_rebinding():
    from agent.schemas.research import AtomicSupport
    from deep_research.quality import AssertionCheck, matches_bound_support

    verdict, inputs = case()
    verdict['assertion_checks'][0]['supporting_quotes']['e1'] = 'EvidenceGate tests eligible excerpts'
    checks, issues = validate_audit(verdict, **inputs)
    assert not issues
    support = AtomicSupport(evidence_id='e1', doc_id='doc-a', content_hash='frozen-hash',
                            locator='line:1-2', quote='IntentPolicy selects Top-K.')
    assert isinstance(checks[0], AssertionCheck)
    assert not matches_bound_support(checks[0], [support])
