import pytest
from deep_research.contract_journal_v3 import DeliveryJournal
from deep_research.contracts_v3 import WritingDelivery


def test_recovery_preserves_accepted_delivery_and_budget(tmp_path):
    path = tmp_path / "contracts.db"
    journal = DeliveryJournal(path)
    args = dict(inputs={"version": 1}, reserve_tokens=100, token_limit=200)
    with pytest.raises(ValueError):
        journal.execute("summary", WritingDelivery, lambda request: [], **args)
    journal.close()
    journal = DeliveryJournal(path)
    raw = {"blocks": [{"text": "Scope note.", "kind": "scope_note", "assertions": []}]}
    result = journal.execute("summary", WritingDelivery, lambda request: raw, **args)
    assert journal.execute("summary", WritingDelivery, lambda request: pytest.fail("Repeated call"), **args) == result
    assert journal.db.execute("SELECT calls,tokens FROM targets").fetchone() == (2, 200)
    with pytest.raises(ValueError, match="target_conflict"):
        journal.execute("summary", WritingDelivery, lambda request: raw,
                        **{**args, "inputs": {"version": 2}})
    journal.close()
