"""Query-independent rank aggregation; source text and relevance labels are unused."""
import os


POLICIES = frozenset({'neural', 'ensemble'})
RRF_K = 60


def ranking_policy() -> str:
    value = os.getenv('RETRIEVAL_RANKING_POLICY', 'ensemble').strip().lower()
    if value not in POLICIES:
        raise ValueError('RETRIEVAL_RANKING_POLICY must be neural or ensemble')
    return value


def select_ranked(rows: list[dict], top_k: int, *, policy: str) -> list[dict]:
    """Combine the hybrid input order and neural order with equal-weight RRF.

    Rank aggregation avoids comparing uncalibrated similarity scores/logits.
    It is not a confidence measure and cannot create missing evidence.
    Disabled/degraded neural ranking keeps the existing retrieval fallback.
    """
    if policy not in POLICIES:
        raise ValueError('unknown_ranking_policy')
    result = [dict(row) for row in rows]
    complete = bool(result) and all(
        row.get('rerank_status') == 'completed'
        and isinstance(row.get('retrieval_rank'), int) and row['retrieval_rank'] > 0
        and isinstance(row.get('rerank_rank'), int) and row['rerank_rank'] > 0
        for row in result
    )
    if policy == 'ensemble' and complete:
        for row in result:
            row['ranking_score'] = 1 / (RRF_K + row['retrieval_rank']) + 1 / (RRF_K + row['rerank_rank'])
        result.sort(key=lambda row: (-row['ranking_score'], row['retrieval_rank'], row['rerank_rank']))
    for index, row in enumerate(result, 1):
        row['ranking_policy'] = policy if complete or policy == 'neural' else 'retrieval_fallback'
        row['final_rank'] = index
    return result[:top_k]
