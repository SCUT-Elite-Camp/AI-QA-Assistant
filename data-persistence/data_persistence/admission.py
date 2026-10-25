"""Shared atomic rate admission and durable model reservations."""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import os
import time
from uuid import uuid4

from .runtime import RuntimeRepository, RuntimeCapacity, enabled, redis_client, namespace
from .execution_context import CURRENT_EXECUTION, assert_execution

MODEL_ACTOR = ContextVar('model_actor', default=None)

BUCKET_LUA = """
local clock=redis.call('TIME')
local now=tonumber(clock[1])+tonumber(clock[2])/1000000
local balances={}
for i,key in ipairs(KEYS) do
  local cap=tonumber(ARGV[(i-1)*3+1]); local refill=tonumber(ARGV[(i-1)*3+2]); local cost=tonumber(ARGV[(i-1)*3+3])
  local old=redis.call('HMGET',key,'tokens','time')
  local balance=math.min(cap,(tonumber(old[1]) or cap)+math.max(0,now-(tonumber(old[2]) or now))*refill)
  if balance<cost then return 0 end
  balances[i]=balance-cost
end
for i,key in ipairs(KEYS) do
  redis.call('HSET',key,'tokens',balances[i],'time',now)
  redis.call('EXPIRE',key,120)
end
return 1
"""


def rate_admit(actor_id, category='submit'):
    key = hashlib.sha256(actor_id.encode()).hexdigest()
    user_rpm = int(os.getenv('USER_SUBMISSIONS_PER_MINUTE', '12'))
    global_rpm = int(os.getenv('GLOBAL_SUBMISSIONS_PER_MINUTE', '120'))
    if min(user_rpm, global_rpm) < 1:
        raise ValueError('invalid_rate_limit')
    keys = [f'{namespace()}:quota:{{admission}}:{category}:user:{key}', f'{namespace()}:quota:{{admission}}:{category}:global']
    if redis_client('quota').eval(BUCKET_LUA, len(keys), *keys, user_rpm,user_rpm/60,1,global_rpm,global_rpm/60,1) != 1:
        raise RuntimeCapacity('rate_limit_exceeded')


@contextmanager
def model_actor_scope(actor_id):
    token = MODEL_ACTOR.set(actor_id)
    try:
        yield
    finally:
        MODEL_ACTOR.reset(token)


def actor_for_model():
    current = CURRENT_EXECUTION.get()
    if current:
        return current['actor_id']
    try:
        from agent.service.access_guard import CURRENT_ACCESS_GUARD
        guard = CURRENT_ACCESS_GUARD.get()
        if guard:
            return guard.user_id
    except ImportError:
        pass
    actor = MODEL_ACTOR.get()
    if not actor:
        raise RuntimeError('model_actor_missing')
    return actor


class ModelReservation:
    def __init__(self, endpoint, payload, timeout):
        self.repository = RuntimeRepository()
        self.ident = uuid4().hex
        self.settled = False
        actor_id = actor_for_model()
        current = CURRENT_EXECUTION.get()
        provider = hashlib.sha256(endpoint.rsplit('/chat/completions',1)[0].encode()).hexdigest()
        estimated_input = len(json.dumps(payload.get('messages',[]),ensure_ascii=False).encode())+1024
        estimated_output = int(payload.get('max_completion_tokens',payload.get('max_tokens',2048)))
        if estimated_output < 1:
            raise ValueError('invalid_model_token_reservation')
        # Redis is a dependency and fast gate; PostgreSQL enforces hard slots
        # and rolling token limits even if Redis loses its latest counters.
        redis_client('quota').ping()
        with self.repository.transaction() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('model-admission',0))")
            assert_execution(db)
            account = db.execute('SELECT disabled FROM public.users WHERE id=%s', (actor_id,)).fetchone()
            if not account or account['disabled']:
                raise RuntimeError('model_actor_forbidden')
            now = time.time()
            # Unknown provider work does not become free capacity merely
            # because its owner died or a local timeout elapsed. Reconcile
            # uncertain records against provider evidence before releasing.
            slots = db.execute("SELECT count(*) AS n FROM runtime_model_reservations WHERE state IN ('reserved','uncertain')").fetchone()['n']
            usage = db.execute('SELECT count(*) AS n,coalesce(sum(coalesce(used_input,reserved_input)+coalesce(used_output,reserved_output)),0) AS tokens FROM runtime_model_reservations WHERE model_key=%s AND created_at>%s', (provider,now-60)).fetchone()
            if (slots >= self.repository.limit(db,'MODEL_MAX_CONCURRENT') or usage['n'] >= self.repository.limit(db,'MODEL_REQUESTS_PER_MINUTE') or usage['tokens']+estimated_input+estimated_output > self.repository.limit(db,'MODEL_TOKENS_PER_MINUTE')):
                raise RuntimeCapacity('model_capacity_exhausted')
            duration = float(timeout[-1] if isinstance(timeout,tuple) else timeout or 180)
            db.execute("INSERT INTO runtime_model_reservations(id,actor_id,run_id,model_key,reserved_input,reserved_output,state,lease_until,created_at) VALUES(%s,%s,%s,%s,%s,%s,'reserved',%s,%s)", (self.ident,actor_id,current['run_id'] if current else None,provider,estimated_input,estimated_output,now+duration+30,now))

    def settle(self, *, usage=None, completed=False, rejected=False,provider_request_id=None):
        if self.settled:
            return
        usage = usage or {}
        incoming, outgoing = usage.get('prompt_tokens'), usage.get('completion_tokens')
        if rejected:
            incoming = outgoing = 0
        with self.repository.transaction() as db:
            db.execute('UPDATE runtime_model_reservations SET used_input=%s,used_output=%s,state=%s,provider_request_id=%s WHERE id=%s AND state=\'reserved\'', (incoming if type(incoming) is int and incoming>=0 else None,outgoing if type(outgoing) is int and outgoing>=0 else None,'completed' if completed or rejected else 'uncertain',str(provider_request_id)[:200] if provider_request_id else None,self.ident))
        self.settled = True


def admitted_post(send, endpoint, **kwargs):
    if not enabled():
        return send(endpoint, **kwargs)
    deadline=time.monotonic()+float(os.getenv('MODEL_ADMISSION_WAIT_SECONDS','15'))
    while True:
        try:
            reservation = ModelReservation(endpoint,kwargs.get('json') or {},kwargs.get('timeout',180))
            break
        except RuntimeCapacity:
            if time.monotonic()>=deadline: raise
            time.sleep(min(0.5,max(0,deadline-time.monotonic())))
    try:
        from agent.service.access_guard import check_model_access
        from deep_research.access import check_research_model_access
        check_model_access()
        check_research_model_access()
    except BaseException:
        reservation.settle(rejected=True)
        raise
    try:
        response = send(endpoint, **kwargs)
    except BaseException:
        reservation.settle()
        raise
    if not kwargs.get('stream'):
        try:
            body = response.json()
            reservation.settle(usage=body.get('usage'),completed=response.status_code<400,rejected=response.status_code in {413,429},provider_request_id=body.get('id') or response.headers.get('x-request-id'))
        except Exception:
            reservation.settle(completed=response.status_code<400)
        return response
    original_close, original_lines = response.close, response.iter_lines
    state = {'done':False,'usage':None,'request_id':response.headers.get('x-request-id')}

    def lines(*args, **options):
        for line in original_lines(*args, **options):
            text = line.decode('utf-8',errors='replace') if isinstance(line,bytes) else line
            if text.startswith('data:'):
                raw = text[5:].strip()
                if raw == '[DONE]':
                    state['done'] = True
                else:
                    try:
                        item = json.loads(raw)
                        if item.get('id'):state['request_id']=item['id']
                        if item.get('usage'):
                            state['usage'] = item['usage']
                        if any(choice.get('finish_reason') for choice in item.get('choices',[])):
                            state['done'] = True
                    except (ValueError,TypeError):
                        pass
            yield line

    def close():
        try:
            original_close()
        finally:
            reservation.settle(usage=state['usage'],completed=state['done'],rejected=response.status_code in {413,429},provider_request_id=state['request_id'])
    response.iter_lines, response.close = lines, close
    return response
