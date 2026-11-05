import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agent.api import config_routes as routes
from agent.config.llm_store import load_llm_overrides, write_llm_overrides
from agent.config.settings import settings
from agent.llm.llm_client import LLMClient

PRODUCT_CHAT = LLMClient.chat


@pytest.fixture
def provider():
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            calls.append((self.path, self.headers.get('Authorization'), payload))
            content = {'choices': [{'message': {'role': 'assistant', 'content': 'Controlled configuration test reply.'}}]}
            if payload['model'] == 'empty-model':
                content = {'choices': []}
            body = json.dumps(content).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f'http://127.0.0.1:{server.server_port}/v1', calls
    server.shutdown()
    thread.join()
    server.server_close()


def test_save_reload_and_real_http_transport_use_new_configuration(monkeypatch, tmp_path, provider):
    base, calls = provider
    target = tmp_path / 'private' / 'llm.env'
    monkeypatch.setenv('LLM_CONFIG_PATH', str(target))
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    for key in ['LLM_HTTP_PROXY', 'HTTPS_PROXY', 'HTTP_PROXY']:
        monkeypatch.delenv(key, raising=False)
    for key in ['LLM_API_BASE', 'LLM_MODEL', 'ANSWER_FAST_MODEL', 'LLM_API_KEY', 'LLM_TEMPERATURE', 'LLM_MAX_TOKENS', 'LLM_TIMEOUT']:
        monkeypatch.setattr(settings, key, getattr(settings, key))
        monkeypatch.setenv(key, str(getattr(settings, key)))
    resets = []
    monkeypatch.setattr(routes.chat_routes, 'get_application_container', lambda: SimpleNamespace(shutdown=lambda: resets.append(True)))
    payload = routes.LLMSaveRequest(llm_api_base=base+'/', llm_model='configured-model', llm_api_key='fixture-key', llm_http_proxy='')
    assert routes.save_llm_config(payload).success
    assert resets == [True]
    assert settings.ANSWER_FAST_MODEL == settings.LLM_MODEL == 'configured-model'
    # A restart starts from the deployment environment; the restricted override must win.
    monkeypatch.setenv('LLM_MODEL', 'old-deployment-model')
    load_llm_overrides()
    assert __import__('os').environ['LLM_MODEL'] == 'configured-model'
    assert __import__('os').environ['LLM_API_KEY'] == 'fixture-key'
    result = routes.test_llm_connection(routes.LLMTestRequest(llm_api_base=base, llm_model='configured-model', llm_http_proxy=''))
    assert result.success and result.reply == 'Controlled configuration test reply.'
    client = LLMClient(fallback_models=(), attempts_per_model=1)
    try:
        response = PRODUCT_CHAT(client, [{'role': 'user', 'content': 'Verify the saved model API.'}])
    finally:
        client._session.close()
    assert response['content'] == 'Controlled configuration test reply.'
    assert all(path == '/v1/chat/completions' and auth == 'Bearer fixture-key' and body['model'] == 'configured-model' for path, auth, body in calls)
    assert 'fixture-key' not in routes.get_llm_config().model_dump_json()


def test_empty_success_response_is_not_a_successful_connection(monkeypatch, provider):
    base, _ = provider
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    monkeypatch.delenv('LLM_HTTP_PROXY', raising=False)
    result = routes.test_llm_connection(routes.LLMTestRequest(llm_api_base=base, llm_model='empty-model', llm_api_key='fixture-key', llm_http_proxy=''))
    assert not result.success and 'no assistant text' in result.error


def test_switching_provider_cannot_forward_existing_secret(monkeypatch):
    monkeypatch.setattr(settings, 'LLM_API_BASE', 'https://old.example/v1')
    monkeypatch.setattr(settings, 'LLM_API_KEY', 'private-existing-key')
    with pytest.raises(HTTPException) as error:
        routes.test_llm_connection(routes.LLMTestRequest(llm_api_base='https://new.example/v1', llm_model='test-model'))
    assert error.value.status_code == 422


def test_override_roundtrip_and_security_allowlist(monkeypatch, tmp_path):
    path = tmp_path / 'llm.env'
    key = "fixture'key\\$value#suffix"
    write_llm_overrides(path, {'LLM_API_KEY': key, 'SOURCE_ACCESS_MODE': 'unsafe'})
    with path.open('a') as output:
        output.write('SOURCE_ACCESS_MODE=unsafe\n')
    monkeypatch.setenv('LLM_CONFIG_PATH', str(path))
    monkeypatch.setenv('LLM_API_KEY', 'old')
    monkeypatch.setenv('SOURCE_ACCESS_MODE', 'native')
    load_llm_overrides()
    assert __import__('os').environ['LLM_API_KEY'] == key
    assert __import__('os').environ['SOURCE_ACCESS_MODE'] == 'native'


def test_failed_persistence_does_not_apply_runtime_config(monkeypatch, tmp_path):
    monkeypatch.setenv('LLM_CONFIG_PATH', str(tmp_path / 'llm.env'))
    before = settings.LLM_MODEL
    def denied(*args):
        raise PermissionError('private filesystem detail')
    monkeypatch.setattr(routes, 'write_llm_overrides', denied)
    with pytest.raises(HTTPException) as error:
        routes.save_llm_config(routes.LLMSaveRequest(llm_api_base='https://provider.example/v1', llm_model='new-model', llm_api_key='fixture-key'))
    assert error.value.status_code == 503
    assert settings.LLM_MODEL == before
