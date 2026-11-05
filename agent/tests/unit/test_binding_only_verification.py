import pytest

from agent.config.settings import settings
from agent.evidence.gate import EvidenceGate


def test_explicit_binding_only_policy_keeps_access_checks_without_model_calls(monkeypatch):
    import agent.evidence.gate as module
    checks = []
    monkeypatch.setattr(settings, 'CLAIM_SEMANTIC_VERIFICATION_ENABLED', False)
    monkeypatch.setattr(module, 'check_model_access', lambda: checks.append('checked'))
    monkeypatch.setattr(module, 'local_minicheck', lambda _: pytest.fail('MiniCheck must not load'))
    verdict = EvidenceGate().evaluate({'valid': True, 'claims': [{'claim_id': 'claim-1'}]}, [], budget=None)
    assert verdict.accepted and verdict.method == 'source_binding_only'
    assert verdict.claims == [{'claim_id': 'claim-1', 'verdict': 'not_evaluated'}]
    assert checks == ['checked', 'checked']


def test_binding_only_policy_never_accepts_invalid_source_bindings(monkeypatch):
    monkeypatch.setattr(settings, 'CLAIM_SEMANTIC_VERIFICATION_ENABLED', False)
    with pytest.raises(ValueError, match='valid_binding_required'):
        EvidenceGate().evaluate({'valid': False, 'claims': []}, [], budget=None)


def test_malformed_policy_does_not_silently_disable_verification(monkeypatch):
    from pydantic import ValidationError
    from agent.config.settings import Settings
    monkeypatch.setenv('CLAIM_SEMANTIC_VERIFICATION_ENABLED', 'misspelled')
    with pytest.raises(ValidationError, match='CLAIM_SEMANTIC_VERIFICATION_ENABLED'):
        Settings()
