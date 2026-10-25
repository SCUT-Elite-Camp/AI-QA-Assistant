"""PostgreSQL authority and Redis transport for resumable executions."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from functools import lru_cache
from uuid import uuid4
from contextlib import contextmanager

from .execution_context import ExecutionLost

TERMINAL = frozenset({'completed', 'failed', 'cancelled'})
EVENT_TYPES = frozenset({'run.queued','run.started','run.stage_changed','run.retry_scheduled','run.completed','run.failed','run.cancelled','run.result_available'})

EXECUTION_QUOTA_LUA="""
local rows=cjson.decode(ARGV[1]);redis.call('DEL',KEYS[1],KEYS[2])
for _,row in ipairs(rows) do
  redis.call('ZADD',KEYS[1],row[2],row[1])
  if row[3]==ARGV[2] then redis.call('ZADD',KEYS[2],row[2],row[1]) end
end
if redis.call('ZCARD',KEYS[1])>=tonumber(ARGV[3]) or redis.call('ZCARD',KEYS[2])>=tonumber(ARGV[4]) then return 0 end
redis.call('ZADD',KEYS[1],ARGV[6],ARGV[5]);redis.call('ZADD',KEYS[2],ARGV[6],ARGV[5])
redis.call('EXPIRE',KEYS[1],60);redis.call('EXPIRE',KEYS[2],60);return 1
"""


def enabled():
    flag = os.getenv('MULTI_INSTANCE_ENABLED', 'false')
    if flag not in {'true', 'false'}:
        raise ValueError('invalid_MULTI_INSTANCE_ENABLED')
    return flag == 'true'


def namespace():
    value = os.getenv('RUNTIME_NAMESPACE', 'aiqa-development')
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', value):
        raise ValueError('invalid_RUNTIME_NAMESPACE')
    return value


@lru_cache(maxsize=4)
def database_pool(url):
    from psycopg_pool import ConnectionPool
    return ConnectionPool(url, min_size=1, max_size=int(os.getenv('RUNTIME_DATABASE_POOL_MAX','5')), timeout=5,open=True,
                          kwargs={'autocommit': True, 'connect_timeout': 5,
                                  'options': '-c search_path=public -c statement_timeout=30000 -c lock_timeout=10000'})


@lru_cache(maxsize=8)
def redis_client(kind='events'):
    import redis
    url = os.getenv(f'REDIS_{kind.upper()}_URL')
    if not url:
        raise RuntimeError('shared_redis_not_configured')
    return redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=3, socket_timeout=6, max_connections=100)


class RuntimeConflict(ValueError):
    pass


class RuntimeCapacity(RuntimeError):
    pass


class RuntimeRepository:
    def __init__(self, url=None):
        url = url or os.getenv('DATABASE_URL', '')
        if not url.startswith(('postgresql://', 'postgres://')):
            raise ValueError('shared_database_not_configured')
        self.pool = database_pool(url)
        self._maintenance_after=''

    @contextmanager
    def transaction(self):
        from psycopg.rows import dict_row
        with self.pool.connection() as connection:
            connection.row_factory = dict_row
            with connection.transaction():
                yield connection

    def migrate(self):
        from pathlib import Path
        with self.transaction() as db:
            db.execute(Path(__file__).with_name('runtime_schema.sql').read_text('utf-8'), prepare=False)
            # Limits are installed centrally by this explicit deployment step.
            # Per-replica environment differences cannot raise hard limits.
            for row in db.execute('SELECT name FROM runtime_limits').fetchall():
                if row['name'] in os.environ:
                    value=int(os.environ[row['name']])
                    if value<1: raise ValueError('invalid_runtime_limit')
                    db.execute('UPDATE runtime_limits SET value=%s WHERE name=%s',(value,row['name']))

    @staticmethod
    def limit(db,name):
        return int(db.execute('SELECT value FROM runtime_limits WHERE name=%s',(name,)).fetchone()['value'])

    @staticmethod
    def _event(db, run_id, kind, payload):
        if kind not in EVENT_TYPES or set(payload) - {'stage','status','attempt','error_code','message_id'}:
            raise ValueError('unsafe_runtime_event')
        db.execute('SELECT public.runtime_append_event(%s,%s,%s)', (run_id, kind, json.dumps(payload)))

    def enqueue(self, *, actor_id, kind, request_key, request, chat_id=None, run_id=None):
        if kind not in {'chat', 'research'} or not actor_id or not request_key or len(request_key) > 200:
            raise ValueError('invalid_run_request')
        encoded = json.dumps(request, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        fingerprint = hashlib.sha256(encoded.encode()).hexdigest()
        with self.transaction() as db:
            # One admission lock covers the final available queue item and
            # prevents an unbounded accepted backlog during a submission burst.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('runtime-admission',0))")
            existing = db.execute('SELECT * FROM runtime_runs WHERE actor_id=%s AND kind=%s AND request_key=%s', (actor_id, kind, request_key)).fetchone()
            if existing:
                if existing['request_hash'] != fingerprint:
                    raise RuntimeConflict('idempotency_payload_conflict')
                return existing
            count = db.execute("SELECT count(*) AS n FROM runtime_runs WHERE kind=%s AND state='queued'", (kind,)).fetchone()['n']
            if count >= int(os.getenv(f'{kind.upper()}_QUEUE_LIMIT', '100' if kind == 'chat' else '10')):
                raise RuntimeCapacity('task_queue_full')
            if chat_id and db.execute("SELECT 1 FROM runtime_runs WHERE chat_id=%s AND state IN ('queued','running')", (chat_id,)).fetchone():
                raise RuntimeConflict('chat_run_already_active')
            run_id = run_id or 'run-' + uuid4().hex
            now = time.time()
            db.execute('INSERT INTO runtime_runs(id,kind,actor_id,chat_id,request_key,request_hash,request_json,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)', (run_id, kind, actor_id, chat_id, request_key, fingerprint, encoded, now, now))
            self._event(db, run_id, 'run.queued', {'status':'queued'})
            self._command(db, run_id, kind)
            return db.execute('SELECT * FROM runtime_runs WHERE id=%s', (run_id,)).fetchone()

    @staticmethod
    def _command(db, run_id, kind):
        command_id = uuid4().hex
        db.execute("INSERT INTO runtime_outbox(id,run_id,category,payload_json,created_at) VALUES(%s,%s,'command',%s,%s)", (command_id, run_id, json.dumps({'schema_version':1, 'command_id':command_id, 'run_id':run_id, 'kind':kind}), time.time()))

    def get(self, run_id, actor_id=None):
        with self.transaction() as db:
            row = db.execute('SELECT * FROM runtime_runs WHERE id=%s' + (' AND actor_id=%s' if actor_id else ''), (run_id, actor_id) if actor_id else (run_id,)).fetchone()
        if row is None:
            raise KeyError('run_not_found')
        return row

    def claim(self, run_id, kind, ttl=45):
        with self.transaction() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('runtime-admission',0))")
            run = db.execute('SELECT * FROM runtime_runs WHERE id=%s AND kind=%s FOR UPDATE', (run_id, kind)).fetchone()
            now = time.time()
            if not run or run['state'] in TERMINAL or run['state'] == 'awaiting_approval' or run['next_attempt_at'] > now:
                return None
            if run['state'] == 'running' and run['lease_until'] and run['lease_until'] > now:
                return None
            global_limit = self.limit(db,f'{kind.upper()}_MAX_CONCURRENT')
            user_limit = self.limit(db,f'{kind.upper()}_USER_MAX_CONCURRENT')
            active = db.execute("SELECT actor_id,owner_token,lease_until FROM runtime_runs WHERE kind=%s AND state='running' AND lease_until > %s AND id<>%s", (kind, now, run_id)).fetchall()
            if len([r for r in active if r is not None]) >= global_limit or sum(r['actor_id'] == run['actor_id'] for r in active) >= user_limit:
                raise RuntimeCapacity('execution_capacity_exhausted')
            if run['attempt'] >= 3:
                if kind=='research':self.fail_research(db,run_id,'attempts_exhausted')
                db.execute("UPDATE runtime_runs SET state='failed',owner_token=NULL,lease_until=NULL,error_code='attempts_exhausted',fence=fence+1,updated_at=%s WHERE id=%s", (now,run_id))
                self._event(db, run_id, 'run.failed', {'error_code':'attempts_exhausted','status':'failed'})
                return None
            token = uuid4().hex
            if enabled():
                actor_hash=hashlib.sha256(run['actor_id'].encode()).hexdigest()
                keys=self.quota_keys(kind,run['actor_id'])
                projection=[[row['owner_token'],row['lease_until'],hashlib.sha256(row['actor_id'].encode()).hexdigest()] for row in active]
                # Rebuild from the locked durable reservations before admission:
                # stale counters and Redis failover cannot reset actual quotas.
                if redis_client('quota').eval(EXECUTION_QUOTA_LUA,2,*keys,json.dumps(projection),actor_hash,global_limit,user_limit,token,now+ttl)!=1:
                    raise RuntimeCapacity('execution_capacity_exhausted')
            row = db.execute("UPDATE runtime_runs SET state='running',fence=fence+1,owner_token=%s,lease_until=%s,attempt=attempt+1,updated_at=%s WHERE id=%s RETURNING *", (token, now+ttl, now, run_id)).fetchone()
            self._event(db, run_id, 'run.started', {'status':'running','attempt':row['attempt']})
            return row

    @staticmethod
    def quota_keys(kind,actor_id):
        prefix=f'{namespace()}:quota:{{execution}}:{kind}'
        return [prefix+':global',prefix+':user:'+hashlib.sha256(actor_id.encode()).hexdigest()]

    def heartbeat(self, run, ttl=45):
        with self.transaction() as db:
            row = db.execute("UPDATE runtime_runs SET lease_until=%s WHERE id=%s AND fence=%s AND owner_token=%s AND state='running' AND lease_until>%s RETURNING id", (time.time()+ttl,run['id'],run['fence'],run['owner_token'],time.time())).fetchone()
        if row and enabled():
            try:
                client=redis_client('quota')
                for key in self.quota_keys(run['kind'],run['actor_id']):client.zadd(key,{run['owner_token']:time.time()+ttl},xx=True)
            except Exception:return False
        return bool(row)

    def finish(self, run, *, state='completed', result=None, error_code=None):
        if state not in TERMINAL | {'awaiting_approval'}:
            raise ValueError('invalid_run_terminal')
        with self.transaction() as db:
            row = db.execute("UPDATE runtime_runs SET state=%s,result_json=%s,error_code=%s,owner_token=NULL,lease_until=NULL,updated_at=%s WHERE id=%s AND fence=%s AND owner_token=%s AND state='running' AND lease_until>%s RETURNING id", (state, json.dumps(result) if result is not None else None,error_code,time.time(),run['id'],run['fence'],run['owner_token'],time.time())).fetchone()
            if not row:
                raise ExecutionLost('execution_lease_lost')
            payload = {'status':state}
            if error_code:
                payload['error_code'] = 'execution_failed'
            self._event(db, run['id'], f'run.{state}' if state in TERMINAL else 'run.stage_changed', payload)
        if enabled():
            try:
                for key in self.quota_keys(run['kind'],run['actor_id']):redis_client('quota').zrem(key,run['owner_token'])
            except Exception:pass  # Durable completion remains final; projection rebuild removes stale leases.

    def cancel(self, run_id, actor_id):
        with self.transaction() as db:
            row = db.execute("UPDATE runtime_runs SET state='cancelled',fence=fence+1,owner_token=NULL,lease_until=NULL,updated_at=%s WHERE id=%s AND actor_id=%s AND state NOT IN ('completed','failed','cancelled') RETURNING id", (time.time(),run_id,actor_id)).fetchone()
            if row:
                self._event(db, run_id, 'run.cancelled', {'status':'cancelled'})
        return self.get(run_id, actor_id)

    def events(self, run_id, after=0, limit=100):
        if after < 0 or not 1 <= limit <= 100:
            raise ValueError('invalid_event_cursor')
        with self.transaction() as db:
            return db.execute('SELECT * FROM runtime_events WHERE run_id=%s AND seq>%s ORDER BY seq LIMIT %s', (run_id,after,limit)).fetchall()

    def relay(self, limit=500):
        redis = redis_client()
        count = 0
        with self.transaction() as db:
            # One short relay critical section keeps per-resource commit order.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('runtime-outbox',0))")
            rows = db.execute('SELECT * FROM runtime_outbox WHERE published_at IS NULL ORDER BY created_at,id LIMIT %s FOR UPDATE', (limit,)).fetchall()
            pipeline=redis.pipeline(transaction=False)
            for item in rows:
                if item['category'] == 'command':
                    payload = json.loads(item['payload_json'])
                    key = f"{namespace()}:cmd:{payload['kind']}"
                else:
                    key = f"{namespace()}:ev:{item['run_id']}"
                pipeline.xadd(key, {'payload':item['payload_json'], 'outbox_id':item['id']})
            if rows:
                pipeline.execute()
                db.execute('UPDATE runtime_outbox SET published_at=%s WHERE id=ANY(%s)', (time.time(),[item['id'] for item in rows]))
                count=len(rows)
        return count

    def reconcile(self):
        with self.transaction() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('runtime-reconcile',0))")
            expired=db.execute("SELECT id,kind FROM runtime_runs WHERE state='queued' AND updated_at < extract(epoch from clock_timestamp())-CASE WHEN kind='chat' THEN %s ELSE %s END LIMIT 100 FOR UPDATE SKIP LOCKED",(int(os.getenv('CHAT_QUEUE_WAIT_SECONDS','30')),int(os.getenv('RESEARCH_QUEUE_WAIT_SECONDS','300')))).fetchall()
            for run in expired:
                if run['kind']=='research':
                    self.fail_research(db,run['id'],'queue_timeout')
                db.execute("UPDATE runtime_runs SET state='failed',fence=fence+1,error_code='queue_timeout',updated_at=%s WHERE id=%s",(time.time(),run['id']))
                self._event(db,run['id'],'run.failed',{'status':'failed','error_code':'queue_timeout'})
            runs = db.execute("SELECT id,kind FROM runtime_runs WHERE (state='queued' OR (state='running' AND lease_until < %s)) AND next_attempt_at < %s AND last_dispatch_at < %s ORDER BY updated_at LIMIT 100 FOR UPDATE SKIP LOCKED", (time.time(),time.time(),time.time()-10)).fetchall()
            for run in runs:
                self._command(db,run['id'],run['kind'])
                db.execute('UPDATE runtime_runs SET last_dispatch_at=%s WHERE id=%s', (time.time(),run['id']))
            return len(runs)

    @staticmethod
    def fail_research(db,run_id,code='execution_failed'):
        from datetime import datetime,timezone
        row=db.execute('SELECT payload_json FROM research.research_jobs WHERE research_id=%s FOR UPDATE',(run_id,)).fetchone()
        if not row:return
        payload=json.loads(row['payload_json'])
        if payload['status'] in TERMINAL:return
        payload.update(status='failed',error_code=code,failure_stage=payload.get('current_stage'),updated_at=datetime.now(timezone.utc).isoformat())
        db.execute("UPDATE research.research_jobs SET status='failed',payload_json=%s,updated_at=%s WHERE research_id=%s",(json.dumps(payload),payload['updated_at'],run_id))

    def maintenance(self):
        redis=redis_client()
        hot=int(os.getenv('EVENT_HOT_RETENTION_SECONDS','7200'))
        journal=int(os.getenv('EVENT_JOURNAL_RETENTION_SECONDS','604800'))
        if hot<60 or journal<hot:raise ValueError('invalid_event_retention')
        now=time.time()
        with self.transaction() as db:
            # Limit each sweep; independent sweeps eventually visit every run.
            rows=db.execute("SELECT id,state,updated_at FROM runtime_runs WHERE id>%s ORDER BY id LIMIT 1000",(self._maintenance_after,)).fetchall()
            self._maintenance_after=rows[-1]['id'] if len(rows)==1000 else ''
            for row in rows:
                key=f"{namespace()}:ev:{row['id']}"
                if row['state'] in TERMINAL and row['updated_at'] < now-hot:redis.delete(key)
                else:redis.xtrim(key,minid=f'{int((now-hot)*1000)}-0',approximate=True)
            db.execute("DELETE FROM runtime_outbox WHERE created_at<%s AND published_at IS NOT NULL AND run_id IN (SELECT id FROM runtime_runs WHERE state IN ('completed','failed','cancelled'))",(now-journal,))
            db.execute("DELETE FROM runtime_events WHERE occurred_at<%s AND run_id IN (SELECT id FROM runtime_runs WHERE state IN ('completed','failed','cancelled'))",(now-journal,))
            db.execute('DELETE FROM auth_sessions WHERE expires_at<%s',(int(now)-60,))
        for kind in ('chat','research'):
            key=f'{namespace()}:cmd:{kind}'
            if not redis.exists(key):continue
            groups=redis.xinfo_groups(key)
            if not groups:continue
            positions=[]
            for group in groups:
                positions.append(group['last-delivered-id'])
                pending=redis.xpending_range(key,group['name'],min='-',max='+',count=1)
                if pending:positions.append(pending[0]['message_id'])
            earliest=min(positions,key=lambda value:tuple(map(int,value.split('-'))))
            redis.xtrim(key,minid=earliest,approximate=False)
