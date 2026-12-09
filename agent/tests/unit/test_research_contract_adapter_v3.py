import json
from types import SimpleNamespace
import pytest
from deep_research.contract_adapter_v3 import ContractModelAdapter, ModelFailure, prompt_contract
from deep_research.contract_journal_v3 import DeliveryJournal
from deep_research.contracts_v3 import WritingDelivery, ResearchAction, validate_delivery, DeliveryError


@pytest.mark.parametrize("reason,content,code", [
    ("length", "{}", "truncated"), ("stop", "bad", "json_invalid"),
    ("content_filter", "{}", "refused"),
])
def test_adapter_classifies_provider_outcomes(reason, content, code):
    client = SimpleNamespace(model="fixture", _chat=lambda payload: {
        "choices": [{"finish_reason": reason, "message": {"content": content}}]})
    with pytest.raises(ModelFailure, match=code):
        ContractModelAdapter(client)({"target_id": "summary", "completion_cap": 100,
                                      "schema": prompt_contract(WritingDelivery)["schema"], "inputs": {}})


@pytest.mark.parametrize("raw", [
    [{"section": "summary"}, {"section": "limitations"}],
    {"chapters": [{"section": "analysis"}]},
    {"blocks": [{"text": "a", "kind": "facts", "assertions": [
        {"statement": "", "finding_ids": ["f"], "kind": "direct"},
        {"statement": "", "finding_ids": ["f"], "kind": "direct"}]}]},
    [{"status": "passed"}, {"issues": []}, {"checked_block_ids": []},
     {"checked_citation_numbers": []}, {"full_text_review": {}}],
])
def test_historical_role_outputs_cannot_complete_writing(raw):
    with pytest.raises(DeliveryError):
        validate_delivery(WritingDelivery, raw, target_id="summary")


def test_wrong_action():
    with pytest.raises(DeliveryError):
        validate_delivery(ResearchAction, {"action": "dispatch", "tasks": []}, target_id="research")


def test_unknown_call_requires_explicit_recovery(tmp_path):
    import requests
    journal = DeliveryJournal(tmp_path / "journal.db")
    args = dict(inputs={}, reserve_tokens=100, token_limit=300)
    client = SimpleNamespace(model="fixture")
    def disconnect(payload):
        raise requests.Timeout()
    client._chat = disconnect
    with pytest.raises(ModelFailure):
        journal.execute("summary", WritingDelivery, ContractModelAdapter(client), **args)
    with pytest.raises(ValueError, match="explicit_recovery"):
        journal.execute("summary", WritingDelivery, lambda request: {}, **args)
    identity = journal.db.execute("SELECT input_digest FROM targets").fetchone()[0]
    with pytest.raises(ValueError, match="unauthorized"):
        journal.recover_unknown("summary", authorized=False, input_identity=identity)
    journal.recover_unknown("summary", authorized=True, input_identity=identity)
    good = {"blocks": [{"text": "Scope.", "kind": "scope_note", "assertions": []}]}
    journal.execute("summary", WritingDelivery, lambda request: good, **args)
    assert journal.db.execute("SELECT tokens FROM targets").fetchone()[0] == 200
    journal.close()


def test_budget_failure_is_terminal_and_prompt_matches_type():
    from deep_research.model_budget import ResearchTokenBudgetExceeded
    def exhausted(payload):
        raise ResearchTokenBudgetExceeded("research_completion_budget_exceeded")
    adapter = ContractModelAdapter(SimpleNamespace(model="fixture", _chat=exhausted))
    with pytest.raises(ModelFailure) as error:
        adapter({"target_id": "a", "completion_cap": 100, "schema": {}, "inputs": {}})
    assert error.value.retryable is False
    contract = prompt_contract(WritingDelivery)
    assert json.dumps(contract["schema"], ensure_ascii=False) in contract["instruction"]


def test_late_worker_cannot_overwrite_running_target(tmp_path):
    journal = DeliveryJournal(tmp_path / "late.db")
    args = dict(inputs={}, reserve_tokens=100, token_limit=300)
    def interrupted(request):
        raise KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        journal.execute("summary", WritingDelivery, interrupted, **args)
    with pytest.raises(ValueError, match="call_in_flight"):
        journal.execute("summary", WritingDelivery, lambda request: {}, **args)
    assert journal.db.execute("SELECT calls,tokens,status FROM targets").fetchone() == (1, 100, "running")
    journal.close()
