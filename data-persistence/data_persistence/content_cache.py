"""Optional signed Redis data cache. Never stores authorization decisions."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from urllib.parse import urlparse

_ACTOR=ContextVar('content_cache_actor',default=None)
_WRITE=ContextVar('content_cache_write',default=True)
_PROJECTIONS=ContextVar('content_cache_projections',default=None)
_FLAGS={'memory':'MEMORY_CACHE_ENABLED','rag':'RAG_CACHE_ENABLED','knowledge':'KNOWLEDGE_CACHE_ENABLED','static':'STATIC_CACHE_ENABLED'}
_TTL={'memory':300,'rag':60,'knowledge':300,'static':86400}
_stats={}
_lock=threading.Lock()
_retry_after={}


def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)


def configuration(environment=None):
    env=os.environ if environment is None else environment
    url=env.get('REDIS_CACHE_URL','')
    secret=env.get('CACHE_SIGNING_KEY','')
    namespace=env.get('RUNTIME_NAMESPACE') or 'aiqa-development'
    timeout=int(env.get('CACHE_TIMEOUT_MS','200'))
    maximum=int(env.get('CACHE_MAX_ENTRY_BYTES','524288'))
    try:valid_url=urlparse(url).scheme in {'redis','rediss'} and bool(urlparse(url).hostname) and (urlparse(url).port or 6379)>0
    except ValueError:valid_url=False
    if not valid_url or len(secret)<32 or not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}',namespace) or not 20<=timeout<=2000 or not 1024<=maximum<=2097152:
        raise ValueError('content_cache_configuration_invalid')
    return url,secret,namespace,timeout/1000,maximum


def enabled(kind):
    return os.getenv(_FLAGS[kind],'false').strip().lower() in {'true','1','yes','on'}


def validate_configuration():
    if any(enabled(kind) for kind in _FLAGS):configuration()


@contextmanager
def actor_scope(actor):
    token=_ACTOR.set(actor)
    try:yield
    finally:_ACTOR.reset(token)


def current_actor():
    try:
        from agent.service.access_guard import CURRENT_ACCESS_GUARD
        guard=CURRENT_ACCESS_GUARD.get()
        if guard:return guard.user_id
    except ImportError:pass
    return _ACTOR.get()


def skip_write():_WRITE.set(False)


@contextmanager
def projection_scope():
    token=_PROJECTIONS.set({'entries':{},'bytes':0})
    try:yield
    finally:_PROJECTIONS.reset(token)


def _count(kind,outcome):
    with _lock:_stats[(kind,outcome)]=_stats.get((kind,outcome),0)+1


def metrics():
    with _lock:return {f'{kind}:{outcome}':count for (kind,outcome),count in _stats.items()}


@lru_cache(maxsize=4)
def _client(url,timeout):
    import redis
    from redis.retry import Retry
    from redis.backoff import NoBackoff
    return redis.Redis.from_url(url,decode_responses=True,socket_connect_timeout=timeout,socket_timeout=timeout,
                                max_connections=32,retry_on_timeout=False,retry=Retry(NoBackoff(),0))


def key_for(kind,identity,config=None):
    _,_,namespace,_,_=config or configuration()
    return f'{namespace}:cache:v1:{kind}:'+hashlib.sha256(canonical(identity).encode()).hexdigest()


def _encode(key,value,secret):
    data=canonical(value)
    return canonical({'v':1,'data':data,'mac':hmac.new(secret.encode(),(key+'\n'+data).encode(),hashlib.sha256).hexdigest()})


def _decode(key,encoded,secret,maximum):
    if len(encoded.encode())>maximum:raise ValueError('cache_entry_too_large')
    item=json.loads(encoded)
    if item.get('v')!=1 or not isinstance(item.get('data'),str):raise ValueError('cache_entry_invalid')
    expected=hmac.new(secret.encode(),(key+'\n'+item['data']).encode(),hashlib.sha256).hexdigest()
    if not isinstance(item.get('mac'),str) or not hmac.compare_digest(item['mac'],expected):raise ValueError('cache_signature_invalid')
    return json.loads(item['data'])


def get_or_load(kind,identity,loader,*,cache_when=lambda value:True):
    if not enabled(kind):return loader()
    config=configuration()
    url,secret,_,timeout,maximum=config
    if time.monotonic()<_retry_after.get(url,0):
        _count(kind,'bypass');return loader()
    key=key_for(kind,identity,config)
    owner=secrets.token_hex(16)
    locked=False
    try:
        client=_client(url,timeout)
        encoded=client.get(key)
        if encoded is not None:
            try:
                value=_decode(key,encoded,secret,maximum);_count(kind,'hit');return value
            except (ValueError,TypeError,AttributeError):
                _count(kind,'invalid');client.delete(key)
        _count(kind,'miss')
        locked=bool(client.set(key+':fill',owner,nx=True,px=5000))
        if not locked:
            # Bounded coalescing only. Never wait for another request's model.
            for _ in range(3):
                time.sleep(.02)
                encoded=client.get(key)
                if encoded is not None:
                    try:return _decode(key,encoded,secret,maximum)
                    except (ValueError,TypeError,AttributeError):break
    except Exception:
        _retry_after[url]=time.monotonic()+5
        _count(kind,'error');return loader()
    token=_WRITE.set(True)
    try:
        value=loader()  # Exceptions and partial/fallback results are not cached.
        if _WRITE.get() and cache_when(value):
            try:
                encoded=_encode(key,value,secret)
                if len(encoded.encode())<=maximum:
                    ttl=int(os.getenv(f'{kind.upper()}_CACHE_TTL_SECONDS',str(_TTL[kind])))
                    if not 1<=ttl<=86400:raise ValueError('invalid_cache_ttl')
                    client.set(key,encoded,ex=ttl)
                else:_count(kind,'oversize')
            except Exception:_count(kind,'write_error')
        return value
    finally:
        _WRITE.reset(token)
        if locked:
            try:client.eval("if redis.call('GET',KEYS[1])==ARGV[1] then return redis.call('DEL',KEYS[1]) end return 0",1,key+':fill',owner)
            except Exception:pass


def file_stamp(path):
    try:
        stat=path.stat()
        return [stat.st_mtime_ns,stat.st_ctime_ns,stat.st_size,stat.st_ino]
    except OSError:return None


def load_projection(path):
    """Parsed hot projection only; live source/permission loaders stay uncached."""
    stamp=file_stamp(path)
    if stamp is None:return {}
    local=_PROJECTIONS.get() if enabled('knowledge') else None
    identity={'path':str(path.resolve()),'stamp':stamp}
    local_key=canonical(identity)
    if local is not None and local_key in local['entries']:return local['entries'][local_key]
    def load():
        value=json.loads(path.read_text('utf-8'))
        return value if isinstance(value,dict) else {}
    value=get_or_load('knowledge',identity,load,cache_when=bool)
    if local is not None and len(local['entries'])<32:
        size=len(canonical(value).encode())
        if size<=configuration()[-1] and local['bytes']+size<=2097152:
            local['entries'][local_key]=value;local['bytes']+=size
    return value if isinstance(value,dict) else {}
