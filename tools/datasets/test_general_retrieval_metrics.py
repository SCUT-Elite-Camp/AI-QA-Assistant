import math

import pytest

from tools.datasets.evaluate_general_retrieval import metrics


def test_single_relevant_document_at_second_rank():
    result = metrics(['other', 'relevant'], {'relevant'})
    assert result['ndcg@10'] == pytest.approx(1 / math.log2(3))
    assert result['mrr@10'] == .5
    assert result['recall@5'] == 1


def test_recall_counts_all_labels_not_only_top_k_capacity():
    result = metrics([str(i) for i in range(10)], {str(i) for i in range(10)})
    assert result['ndcg@10'] == 1
    assert result['recall@5'] == .5


def test_missing_relevant_documents_are_not_scored_as_success():
    assert all(value == 0 for value in metrics(['noise'], {'relevant'}).values())


def test_duplicate_predictions_cannot_inflate_a_retrieval_score():
    with pytest.raises(ValueError, match='duplicate_document'):
        metrics(['relevant', 'relevant'], {'relevant'})
