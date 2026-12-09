"""Frozen, local-only NanoBEIR comparison; labels are loaded after predictions."""
import argparse
from collections import defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time


ROOT = Path(__file__).resolve().parents[2]


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def metrics(predicted, relevant):
    if len(predicted) != len(set(predicted)):
        raise ValueError('duplicate_document_in_ranking')
    found = [1 if doc_id in relevant else 0 for doc_id in predicted[:10]]
    ideal = sum(1 / math.log2(i + 2) for i in range(min(10, len(relevant))))
    return {
        'ndcg@10': sum(hit / math.log2(i + 2) for i, hit in enumerate(found)) / ideal if ideal else 0,
        'recall@5': sum(doc_id in relevant for doc_id in predicted[:5]) / len(relevant) if relevant else 0,
        'mrr@10': next((1 / (i + 1) for i, hit in enumerate(found) if hit), 0),
        'hit@5': float(any(found[:5])),
    }


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--assets', type=Path, default=ROOT / 'data-persistence/data/benchmarks/external-nanobeir')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    plan = json.loads(args.plan.read_text(encoding='utf-8'))
    save(args.output / 'frozen-plan.json', plan)
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env', override=True)
    os.environ.update(HF_HUB_OFFLINE='1', TOKENIZERS_PARALLELISM='false', RERANK_ENABLED='true')
    for name in ('data-pipeline', 'data-persistence', 'toolset', '.'):
        sys.path.insert(0, str(ROOT / name))
    import logging
    import numpy as np
    import pyarrow.parquet as pq
    import torch
    from rank_bm25 import BM25Okapi
    from pipeline.indexing.embedder import _get_local_model, embed_texts
    from retrieval.bm25_index import BM25Index
    from retrieval.reranker import rerank
    from retrieval.rank_fusion import select_ranked
    from tool_layer.search_tool import _hybrid_search
    torch.set_num_threads(4)
    logging.getLogger('retrieval.reranker').setLevel(logging.ERROR)
    model = _get_local_model()
    model_identity = hashlib.sha256(json.dumps({
        'model_path': os.getenv('LOCAL_EMBEDDING_MODEL_PATH'),
        'max_seq_length': model.max_seq_length,
        'dimension': model.get_embedding_dimension(), 'normalize': True,
        'prompt': None,
    }, sort_keys=True).encode()).hexdigest()
    predictions = {}
    manifests = {}
    datasets = {}
    for repo in plan['datasets']:
        name = repo.split('/')[-1]
        source = args.assets / name
        manifest = json.loads((source / 'download-manifest.json').read_text(encoding='utf-8'))
        manifests[name] = manifest
        # Verify pinned source bytes before inference. This does not inspect labels.
        for file, record in manifest['files'].items():
            if hashlib.sha256((source / file).read_bytes()).hexdigest() != record['sha256']:
                raise RuntimeError('source_hash_mismatch: ' + file)
        corpus = pq.read_table(source / 'corpus/train-00000-of-00001.parquet').to_pylist()
        queries = pq.read_table(source / 'queries/train-00000-of-00001.parquet').to_pylist()
        if len({str(row['_id']) for row in corpus}) != len(corpus):
            raise RuntimeError('duplicate_corpus_id')
        if len({str(row['_id']) for row in queries}) != len(queries):
            raise RuntimeError('duplicate_query_id')
        datasets[name] = {'documents': len(corpus), 'queries': len(queries)}
        print(name, 'documents', len(corpus), 'queries', len(queries), flush=True)
        index = BM25Index()
        index._chunk_meta = [dict(doc_id=str(row['_id']), chunk_id=str(row['_id']) + '_0',
            chunk_index=0, text=row['text'], title='') for row in corpus]
        index._tokenized_corpus = [index._analyzer.analyze(row['text']) for row in corpus]
        index._bm25 = BM25Okapi(index._tokenized_corpus)
        cache = source / ('vectors-' + model_identity[:12] + '-' + manifest['revision'][:12] + '.npz')
        if cache.exists():
            arrays = np.load(cache)
            vectors, query_vectors = arrays['corpus'], arrays['queries']
        else:
            batches = []
            for offset in range(0, len(corpus), 128):
                batches.extend(embed_texts([row['text'] for row in corpus[offset:offset + 128]]))
                print(name, 'embedded', min(offset + 128, len(corpus)), '/', len(corpus), flush=True)
            vectors = np.asarray(batches, dtype=np.float32)
            query_vectors = np.asarray(embed_texts([row['text'] for row in queries]), dtype=np.float32)
            np.savez_compressed(cache, corpus=vectors, queries=query_vectors)
        if vectors.shape != (len(corpus), model.get_embedding_dimension()) or query_vectors.shape[0] != len(queries):
            raise RuntimeError('embedding_cache_shape_mismatch')
        results = []
        for position, query in enumerate(queries):
            started = time.perf_counter()
            lexical = index.search_matched(query['text'], top_k=plan['per_channel_candidates'])
            bm25 = [{**row, 'chunk_text': row['text'], 'bm25_score': row['score'], 'vector_score': 0}
                    for row in lexical]
            scores = vectors @ query_vectors[position]
            selected = np.argsort(-scores, kind='stable')[:plan['per_channel_candidates']]
            dense = [{**index._chunk_meta[int(i)], 'chunk_text': corpus[int(i)]['text'],
                      'score': float(scores[i]), 'vector_score': float(scores[i]), 'bm25_score': 0} for i in selected]
            pool = _hybrid_search(dense, bm25, len(dense) + len(bm25), rrf_k=plan['hybrid_rrf_k'])
            ranked = rerank(query['text'], pool, len(pool), pool_limit=len(pool))
            if any(row.get('rerank_status') != 'completed' for row in ranked):
                raise RuntimeError('neural_ranking_failed; never score fallback as a model result')
            neural = select_ranked(ranked, 10, policy='neural')
            ensemble = select_ranked(ranked, 10, policy='ensemble')
            variants = {'bm25': bm25, 'dense': dense, 'hybrid_rrf': pool,
                        'neural_only': neural, 'ensemble_rrf': ensemble}
            results.append({'query_id': str(query['_id']), 'query': query['text'],
                'predictions': {key: [row['doc_id'] for row in rows[:10]] for key, rows in variants.items()},
                'candidate_ids': [row['doc_id'] for row in pool],
                'ranking_diagnostics': [{key: row.get(key) for key in (
                    'doc_id', 'retrieval_rank', 'rerank_rank', 'rerank_score', 'rerank_truncated')} for row in ranked],
                'elapsed_seconds': round(time.perf_counter() - started, 4)})
            if (position + 1) % 5 == 0:
                save(args.output / (name + '.predictions.json'), results)
                print(name, 'ranked', position + 1, '/', len(queries), flush=True)
        save(args.output / (name + '.predictions.json'), results)
        predictions[name] = results

    # No metric is computed, nor qrels content parsed, until every prediction is saved.
    aggregate = {}
    for repo in plan['datasets']:
        name = repo.split('/')[-1]
        qrels = defaultdict(set)
        for row in pq.read_table(args.assets / name / 'qrels/train-00000-of-00001.parquet').to_pylist():
            qrels[str(row['query-id'])].add(str(row['corpus-id']))
        graded = []
        by_variant = defaultdict(list)
        for record in predictions[name]:
            relevant = qrels[record['query_id']]
            if not relevant:
                raise RuntimeError('query_without_labels: ' + record['query_id'])
            scores = {key: metrics(ids, relevant) for key, ids in record['predictions'].items()}
            for key, value in scores.items():
                by_variant[key].append(value)
            graded.append({'query_id': record['query_id'], 'metrics': scores,
                'candidate_recall': len(set(record['candidate_ids']) & relevant) / len(relevant)})
        average = lambda values: {key: sum(row[key] for row in values) / len(values) for key in values[0]}
        aggregate[name] = {'size': datasets[name], 'variants': {key: average(value) for key, value in by_variant.items()},
                           'candidate_recall': sum(row['candidate_recall'] for row in graded) / len(graded)}
        save(args.output / (name + '.grades.json'), graded)
    keys = next(iter(aggregate.values()))['variants'].keys()
    macro = {key: {metric: sum(row['variants'][key][metric] for row in aggregate.values()) / len(aggregate)
                   for metric in ('ndcg@10', 'recall@5', 'mrr@10', 'hit@5')} for key in keys}
    promote = (macro['ensemble_rrf']['ndcg@10'] >= macro['neural_only']['ndcg@10']
        and macro['ensemble_rrf']['recall@5'] >= macro['neural_only']['recall@5']
        and all(row['variants']['ensemble_rrf']['ndcg@10'] >= row['variants']['neural_only']['ndcg@10'] - .02
                for row in aggregate.values()))
    summary = {'datasets': aggregate, 'macro': macro, 'promote_ensemble': promote,
               'qrels': 'supplied Nano binary annotations; not full graded BEIR qrels',
               'model_identity': model_identity, 'sources': manifests, 'llm_calls': 0,
               'scope': 'isolated exact-cosine algorithm benchmark; not Milvus/ACL/BFF or answer acceptance'}
    save(args.output / 'summary.json', summary)
    print(json.dumps({'macro': macro, 'promote_ensemble': promote}), flush=True)


if __name__ == '__main__':
    main()
