"""Thinking release checks without importing or running a semantic classifier."""
from dataclasses import dataclass

from agent.service.access_guard import check_model_access


class VerificationUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class SupportCheck:
    accepted: bool
    claims: list[dict]
    method: str = 'minicheck'

    def feedback(self, binding):
        originals = {item['claim_id']: item for item in binding['claims']}
        return {'kind': 'claim_support_not_confirmed', 'claims': [
            {**row, 'supports': originals[row['claim_id']]['supports']}
            for row in self.claims if row['verdict'] != 'supported'],
            'instruction': 'Reconsider against current sources. This verdict is not proof of falsity. '
                           'Acquire evidence, correct or remove unsupported assertions, or abstain.'}


class SourceBindingGate:
    """The runner validates exact quotes first; the guard rechecks current sources."""

    def evaluate(self, binding, evidence, *, budget):
        if not binding.get('valid'):
            raise ValueError('valid_binding_required')
        if budget is not None:
            budget.remaining_seconds()
        check_model_access()
        claims = [{'claim_id': claim['claim_id'], 'verdict': 'not_evaluated'}
                  for claim in binding['claims']]
        check_model_access()
        if budget is not None:
            budget.remaining_seconds()
        return SupportCheck(bool(claims), claims, 'source_binding_only')
