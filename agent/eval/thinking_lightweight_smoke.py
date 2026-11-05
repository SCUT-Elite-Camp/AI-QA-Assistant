"""Controlled tool-loop smoke, not a real model or answer-quality acceptance.

Run against an explicitly configured index and native identity. No model API is
called, no production configuration or source ACL is changed, and no chats are
persisted. Actual registry, search/index, ONNX, source guards and binding release
checks execute. Output contains diagnostics rather than source text.
"""
import argparse
import json
import re
import sys
from pathlib import Path

from agent.agent import Agent
from agent.config.settings import settings
from agent.schemas.chat import InternalChatRequest
from agent.service.permission_service import PermissionService


def source_view(messages):
    for message in reversed(messages):
        text = message.get('content') or ''
        for prefix in ('[TOOL_OBSERVATIONS]\n', 'Current source view (references define exact quote scopes):\n'):
            if prefix in text:
                return json.JSONDecoder().raw_decode(text.split(prefix, 1)[1])[0]
    return {'actions': [], 'documents': [], 'excerpts': [], 'catalog': []}


class ControlledToolModel:
    """Deterministic API-contract fixture; never used by the application runtime."""
    def __init__(self, *, invalid_quote=False):
        self.invalid_quote = invalid_quote
        self.calls = []

    def chat(self, messages, tools=None, **kwargs):
        view = source_view(messages)
        self.calls.append({'tools_open': bool(tools),
                           'history_present': any(m['role'] == 'assistant' for m in messages)})
        if tools:
            assert all(action['success'] for action in view['actions']), view['actions']
            ids = [item['doc_id'] for item in view['excerpts'] + view['documents'] + view['catalog']]
            steps = [
                ('search_documents', {'query': 'document requirements', 'mode': 'hybrid', 'top_k': 3}),
                ('search_documents', {'query': 'source access requirements', 'mode': 'bm25', 'top_k': 3}),
                ('find_documents', {'top_k': 3}),
                ('get_document', {'doc_ids': list(dict.fromkeys(ids))[:1]}),
            ]
            name, arguments = steps[len(view['actions'])] if len(view['actions']) < len(steps) else ('prepare_answer', {})
            return {'role': 'assistant', 'content': None, 'tool_calls': [
                {'id': f'controlled-{len(self.calls)}', 'type': 'function',
                 'function': {'name': name, 'arguments': json.dumps(arguments)}}]}
        references = list(view['excerpts'])
        for document in view['documents']:
            for reference in document['references']:
                content = reference.get('quote_scope') or document['content'][reference['start']:reference['end']]
                references.append({'citation_id': reference['citation_id'], 'content': content})
        assert references, 'No real citable evidence returned by the tools'
        reference = references[0]
        content = reference['content']
        sentences = re.findall(r'[^\n.!?]{30,180}[.!?]', content)
        quote = next((s.strip() for s in sentences if '|' not in s and '`' not in s), content.strip()[:160])
        return {'role': 'assistant', 'content': json.dumps({'answer': quote, 'claims': [
            {'text': quote, 'supports': [{'citation_id': reference['citation_id'],
             'quote': 'ABSENT CONTROLLED QUOTE 8217046' if self.invalid_quote else quote}]}]})}


def run_smoke(user_id, doc_id=None):
    assert settings.PERSISTENT_MEMORY_ENABLED, 'Enable trusted persistent Memory for the multi-turn probe'
    permissions = PermissionService()
    allowed = permissions.get_accessible_doc_ids_strict(user_id)
    if doc_id is None:
        documents = Path(settings.RESEARCH_DOCUMENTS_DIR)
        candidates = []
        for value in allowed:
            path = documents / f'{value}.json'
            if path.exists():
                document = json.loads(path.read_text(encoding='utf-8'))
                if document.get('chunks') and document.get('content'):
                    candidates.append((len(document['content']), value))
        assert candidates, 'No allowed parsed documents'
        doc_id = min(candidates)[1]
    assert doc_id in allowed
    model = ControlledToolModel()
    agent = Agent(llm=model, permission_service=permissions)
    from data_persistence.lightweight_index import LightweightIndex
    assert isinstance(agent.registry.get('search_documents').backend, LightweightIndex)
    assert agent.registry.get('search_documents')._milvus_store is None
    tail = []
    output = {'kind': 'controlled_model_real_retrieval', 'turns': []}
    for turn, question in enumerate([
            'Describe the documented requirements.',
            'For the same document, verify the source and restate its requirements.'], 1):
        start = len(model.calls)
        memory = {'actor': {'user_id': user_id, 'authenticated': True}, 'chat_id': 'controlled-thinking-smoke',
                  'revision': 1, 'current_message_id': f'user-{turn}', 'current_sequence': turn * 2 - 1,
                  'tail': tail, 'provenance_complete': True}
        request = InternalChatRequest(query=question, user_id=user_id, session_id=memory['chat_id'],
            weight_mode='thinking', filters={'doc_ids': [doc_id]}, memory_context=memory)
        response = agent.chat(request)
        result = agent.last_run_result
        assert response.status == 'success', response.model_dump_json()
        assert response.answer and response.citations and response.evidence_provenance.complete
        assert result.verification['method'] == 'source_binding_only'
        assert all(c['verdict'] == 'not_evaluated' for c in result.verification['claims'])
        assert result.budget['verifications'] == 0
        assert [call.tool_name for call in result.tool_calls] == ['search_documents', 'search_documents', 'find_documents', 'get_document']
        if turn == 2:
            assert model.calls[start]['history_present'], 'Prior verified answer did not reach the follow-up model call'
        output['turns'].append({'status': response.status, 'model_calls': result.iterations,
            'tool_calls': [c.model_dump() for c in result.tool_calls], 'citation_count': len(response.citations),
            'verification': result.verification['method'], 'semantic_calls': result.budget['verifications'],
            'history_present': model.calls[start]['history_present']})
        deps = [d.model_dump() for d in response.evidence_provenance.dependencies]
        tail += [dict(id=f'user-{turn}', sequence=turn*2-1, revision=1, role='user', content=question,
                      provenance_complete=True),
                 dict(id=f'answer-{turn}', sequence=turn*2, revision=1, role='assistant', content=response.answer,
                      source_dependencies=deps, provenance_complete=True)]
    # Invalid exact quotes must exhaust bounded repair without releasing an answer.
    agent = Agent(llm=ControlledToolModel(invalid_quote=True), permission_service=permissions)
    response = agent.chat(InternalChatRequest(query='Verify this document.', user_id=user_id,
        session_id='controlled-negative', weight_mode='thinking', filters={'doc_ids': [doc_id]},
        memory_context={'actor': {'user_id': user_id, 'authenticated': True}, 'chat_id': 'controlled-negative',
                        'revision': 1, 'current_message_id': 'negative', 'current_sequence': 1, 'tail': []}))
    assert response.status == 'quality_validation_failed' and not response.answer
    output['invalid_quote'] = {'status': response.status, 'answer_released': False}
    output['semantic_modules_loaded'] = [m for m in ('torch', 'transformers', 'agent.evidence.gate') if m in sys.modules]
    assert not output['semantic_modules_loaded'], output['semantic_modules_loaded']
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user-id', required=True)
    parser.add_argument('--doc-id')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = run_smoke(args.user_id, args.doc_id)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({'turns': len(result['turns']), 'invalid_quote': result['invalid_quote'],
                      'semantic_modules_loaded': result['semantic_modules_loaded']}))
