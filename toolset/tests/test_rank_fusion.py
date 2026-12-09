import pytest

from retrieval.rank_fusion import ranking_policy, select_ranked


def row(doc_id, retrieval, semantic, **extra):
    return dict(doc_id=doc_id, retrieval_rank=retrieval, rerank_rank=semantic,
                rerank_status='completed', score=.03, content_hash='source-hash', **extra)


def test_balanced_rank_agreement_can_outweigh_one_outlier_rank_without_reading_names():
    rows = [row('semantic-head', 5, 1), row('balanced', 2, 2), row('retrieval-head', 1, 5)]
    assert select_ranked(rows, 1, policy='neural')[0]['doc_id'] == 'semantic-head'
    result = select_ranked(rows, 1, policy='ensemble')
    assert result[0]['doc_id'] == 'balanced'
    assert result[0]['content_hash'] == 'source-hash' and result[0]['score'] == .03
    assert 'ranking_score' not in rows[0]


def test_score_scale_and_unicode_source_naming_do_not_change_fused_order():
    rows = [row('a', 7, 1, rerank_score=100), row('b', 1, 3, rerank_score=-100)]
    first = select_ranked(rows, 2, policy='ensemble')
    changed = [{**item, 'title': 'Any PRODUCT or 普通知识', 'rerank_score': item['rerank_score'] * 900 + 1000}
               for item in rows]
    second = select_ranked(changed, 2, policy='ensemble')
    assert [item['doc_id'] for item in first] == [item['doc_id'] for item in second]
    assert [item['ranking_score'] for item in first] == [item['ranking_score'] for item in second]


def test_degraded_model_keeps_retrieval_order_without_fabricating_neural_votes():
    rows = [dict(doc_id='a', rerank_status='degraded'), dict(doc_id='b', rerank_status='degraded')]
    result = select_ranked(rows, 1, policy='ensemble')
    assert result[0]['doc_id'] == 'a'
    assert result[0]['ranking_policy'] == 'retrieval_fallback'
    assert 'ranking_score' not in result[0]


def test_invalid_configuration_does_not_silently_fall_back(monkeypatch):
    monkeypatch.setenv('RETRIEVAL_RANKING_POLICY', 'unknown')
    with pytest.raises(ValueError, match='RETRIEVAL_RANKING_POLICY'):
        ranking_policy()


def test_default_uses_the_validated_ensemble_and_allows_explicit_neural_baseline(monkeypatch):
    monkeypatch.delenv('RETRIEVAL_RANKING_POLICY', raising=False)
    assert ranking_policy() == 'ensemble'
    monkeypatch.setenv('RETRIEVAL_RANKING_POLICY', 'neural')
    assert ranking_policy() == 'neural'
