"""Opt-in real Redis data-cache roundtrip, never real model/native acceptance."""
import os
from uuid import uuid4
import pytest
from data_persistence import content_cache as cache


def test_actual_redis_shared_signed_hit_ttl_and_disabled_backend(monkeypatch):
    url=os.getenv('AI_QA_TEST_REDIS_URL')
    if not url:pytest.skip('AI_QA_TEST_REDIS_URL is not configured')
    namespace='cache-test-'+uuid4().hex
    monkeypatch.setenv('REDIS_CACHE_URL',url);monkeypatch.setenv('RUNTIME_NAMESPACE',namespace)
    monkeypatch.setenv('CACHE_SIGNING_KEY','test-only-signing-key-at-least-32-characters')
    monkeypatch.setenv('RAG_CACHE_ENABLED','true')
    cache._retry_after.clear()
    client=cache._client(url,.2)
    calls=[]
    identity={'actor':'fixture-user','query':'What is the retention period?','version':'1'}
    try:
        assert cache.get_or_load('rag',identity,lambda:(calls.append(1) or ['Seven years.']))==['Seven years.']
        # A separate connection observes the same signed entry, not an in-process map.
        import redis
        other=redis.Redis.from_url(url,decode_responses=True)
        assert other.ttl(cache.key_for('rag',identity))>0
        monkeypatch.setattr(cache,'_client',lambda *_:other)
        assert cache.get_or_load('rag',identity,lambda:pytest.fail('Unexpected backend call'))==['Seven years.']
        assert calls==[1]
        other.set(cache.key_for('rag',identity),'invalid-json',ex=30)
        assert cache.get_or_load('rag',identity,lambda:['Fresh result.'])==['Fresh result.']
        other.close()
    finally:
        keys=list(client.scan_iter(namespace+':*'))
        if keys:client.delete(*keys)
        cache._retry_after.clear()
