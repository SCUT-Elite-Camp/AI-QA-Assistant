from agent.evidence.citation import CitationChecker, CitationCheckResult
from agent.evidence.binding_gate import SourceBindingGate
from agent.evidence.locator import canonical_chunk_id

__all__ = [
    "CitationChecker",
    "CitationCheckResult",
    "EvidenceGate",
    "SourceBindingGate",
    "canonical_chunk_id",
]


def __getattr__(name):
    # Legacy/offline semantic verification remains opt-in, outside Thinking imports.
    if name == 'EvidenceGate':
        from agent.evidence.gate import EvidenceGate
        return EvidenceGate
    raise AttributeError(name)
