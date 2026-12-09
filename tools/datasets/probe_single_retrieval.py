"""Record one real, guarded retrieval per question; never load reference answers."""
import argparse
import hashlib
import json
import logging
import os
from pathlib import Path
import sys
import time


ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument('--questions', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--user-id', default='dev-user')
    parser.add_argument('--top-k', type=int, default=5)
    parser.add_argument('--ranking-policy', choices=['neural', 'ensemble'], default='ensemble')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env', override=True)
    os.environ.update(HF_HUB_OFFLINE='1', TOKENIZERS_PARALLELISM='false')
    os.environ['RETRIEVAL_RANKING_POLICY'] = args.ranking_policy
    for folder in ('agent', 'data-pipeline', 'data-persistence', 'toolset', '.'):
        sys.path.insert(0, str(ROOT / folder))
    from agent.schemas.chat import ChatRequest
    from agent.service.permission_service import PermissionService
    from agent.service.access_guard import AccessGuard, CURRENT_ACCESS_GUARD
    from agent.tools.executor import ToolExecutor
    from agent.tools.registry import ToolRegistryAdapter
    from tool_layer.search_tool import SearchTool
    from tool_layer.registry import ToolRegistry

    logger = logging.getLogger('retrieval.audit')
    logger.setLevel(logging.INFO)
    handler = logging.FileHandler(args.output / 'stages.jsonl', encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(message)s'))
    logger.addHandler(handler)
    logger.propagate = False
    tool = SearchTool()
    executor = ToolExecutor(ToolRegistryAdapter(ToolRegistry(tools=[tool])))
    permissions = PermissionService()
    permissions.require_active_actor(args.user_id)
    questions = json.loads(args.questions.read_text(encoding='utf-8'))
    # Intentionally retain only query fields, even if the supplied file has more.
    questions = [{'case_id': q['case_id'], 'question': q['question']} for q in questions]
    save = lambda path, value: path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    save(args.output / 'questions.json', questions)
    save(args.output / 'config.json', {
        'llm_calls': 0, 'scope': 'whole current group corpus; no document filters',
        'entry': 'ToolExecutor with AccessGuard; direct_retrieval=True',
        'documents': str(tool.documents_dir), 'bm25': str(tool.bm25_path),
        'top_k': args.top_k, 'rerank': os.getenv('RERANK_ENABLED', 'true'),
        'candidate_k': os.getenv('RERANK_CANDIDATE_K', '20'),
        'ranking_policy': args.ranking_policy,
        'effective_per_channel_candidates': tool._candidate_count(args.top_k),
        'code_sha256': {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in (
            'toolset/tool_layer/search_tool.py', 'toolset/retrieval/reranker.py',
            'toolset/retrieval/bm25_index.py', 'toolset/retrieval/context.py',
            'toolset/retrieval/rank_fusion.py')},
        'limitations': 'Known diagnostic cases, not unseen holdouts or answer-model acceptance.',
    })
    for question in questions:
        case_id = question['case_id']
        guard = AccessGuard(permissions, ChatRequest(query=question['question'],
            user_id=args.user_id, session_id='single-' + case_id,
            weight_mode='fast', retrieval_mode='hybrid'), case_id)
        token = CURRENT_ACCESS_GUARD.set(guard)
        ranked = []
        original = tool._rank_results
        def capture(query, rows, top_k):
            result = original(query, rows, top_k)
            ranked.extend(result)
            return result
        tool._rank_results = capture
        started = time.perf_counter()
        try:
            guard.sanitize_request()
            result = executor.execute(tool_call_id=case_id, tool_name='search_documents',
                arguments={'query': question['question'], 'top_k': args.top_k, 'mode': 'hybrid'},
                trace_id=case_id, retrieval_attempt=1, direct_retrieval=True)
            guard.check_dependencies()
            record = {**question, 'elapsed_seconds': round(time.perf_counter() - started, 3),
                      'result': result.model_dump(mode='json'), 'ranked_rows': ranked}
            save(args.output / (case_id + '.json'), record)
            print(case_id, result.success, len(result.evidence), record['elapsed_seconds'], flush=True)
        finally:
            tool._rank_results = original
            CURRENT_ACCESS_GUARD.reset(token)


if __name__ == '__main__':
    main()
