"""Real loopback connection refusal with the installed Redis client."""
import socket
from data_persistence import content_cache as cache


def test_optional_cache_connection_refusal_uses_authoritative_loader(monkeypatch):
    with socket.socket() as reserved:
        reserved.bind(('127.0.0.1',0))
        monkeypatch.setenv('REDIS_CACHE_URL',f'redis://127.0.0.1:{reserved.getsockname()[1]}/0')
        monkeypatch.setenv('RUNTIME_NAMESPACE','cache-outage-test')
        monkeypatch.setenv('CACHE_SIGNING_KEY','test-only-key-with-at-least-32-characters')
        monkeypatch.setenv('RAG_CACHE_ENABLED','true')
        before=cache.metrics()
        calls=[]
        def load():calls.append(1);return ['Fresh authoritative candidates.']
        assert cache.get_or_load('rag','refused',load)==['Fresh authoritative candidates.']
        assert cache.get_or_load('rag','refused',load)==['Fresh authoritative candidates.']
        after=cache.metrics()
        assert after['rag:error']==before.get('rag:error',0)+1
        assert after['rag:bypass']==before.get('rag:bypass',0)+1
        assert calls==[1,1]
        cache._retry_after.clear()
