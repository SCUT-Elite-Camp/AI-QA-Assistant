"""Opt-in actual PostgreSQL/Redis tests, never the application's runtime DB."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import pytest

from data_persistence.runtime import RuntimeRepository,RuntimeConflict,RuntimeCapacity,redis_client,namespace
from data_persistence.execution_context import execution_scope,ExecutionLost,assert_execution
from data_persistence.sql_database import PostgresConnection,bind_sql

@pytest.fixture
def shared(monkeypatch):
    url=os.getenv('AI_QA_TEST_DATABASE_URL')
    if not url: pytest.skip('AI_QA_TEST_DATABASE_URL is not configured')
    from urllib.parse import urlparse
    if not urlparse(url).path.rsplit('/',1)[-1].startswith('aiqa_scaling'):
        pytest.fail('Shared runtime tests require an aiqa_scaling disposable database')
    monkeypatch.setenv('DATABASE_URL',url)
    monkeypatch.setenv('MULTI_INSTANCE_ENABLED','true')
    monkeypatch.setenv('AI_QA_SCHEMA_MIGRATION','true')
    monkeypatch.setenv('RUNTIME_NAMESPACE','test-'+uuid4().hex)
    redis_url=os.getenv('AI_QA_TEST_REDIS_URL','redis://127.0.0.1:26379/0')
    for kind in ('SESSION','EVENTS','QUOTA'): monkeypatch.setenv(f'REDIS_{kind}_URL',redis_url)
    redis_client.cache_clear()
    repository=RuntimeRepository(url)
    repository.migrate()
    actor='test-'+uuid4().hex
    with repository.transaction() as db:
        db.execute("INSERT INTO users(id,email,name,avatar,username,provider,provider_id,created_at) VALUES(%s,%s,'Test User','','test','sso',%s,extract(epoch from now())::bigint)",(actor,actor+'@example.invalid',actor))
    yield repository,actor
    with repository.transaction() as db:
        db.execute('DELETE FROM runtime_model_reservations WHERE actor_id=%s',(actor,))
        if db.execute("SELECT to_regclass('research.research_jobs') AS name").fetchone()['name']:
            ids=[row['research_id'] for row in db.execute("SELECT research_id FROM research.research_jobs WHERE payload_json::jsonb->>'user_id'=%s",(actor,)).fetchall()]
            for table in ('research_model_usage','research_agent_meter','research_tool_usage','research_entities','research_checkpoints','research_events','research_approvals','research_tasks','research_plans','research_manifests','research_jobs'):
                if ids:db.execute(f'DELETE FROM research.{table} WHERE research_id=ANY(%s)',(ids,))
        for table in ('runtime_outbox','runtime_events'):
            db.execute(f'DELETE FROM {table} WHERE run_id IN (SELECT id FROM runtime_runs WHERE actor_id=%s)',(actor,))
        db.execute('DELETE FROM runtime_runs WHERE actor_id=%s',(actor,))
        db.execute('DELETE FROM auth_sessions WHERE user_id=%s',(actor,))
        db.execute('DELETE FROM users WHERE id=%s',(actor,))
    client=redis_client()
    keys=list(client.scan_iter(namespace()+':*'))
    if keys: client.delete(*keys)
    redis_client.cache_clear()

def enqueue(repository,actor,**kwargs):
    return repository.enqueue(actor_id=actor,kind='chat',request_key=kwargs.pop('key',uuid4().hex),request=kwargs.pop('request',{'query':'What is the retention period?'}),**kwargs)

def test_idempotent_submit_and_payload_binding(shared):
    repository,actor=shared
    first=enqueue(repository,actor,key='stable')
    assert enqueue(repository,actor,key='stable')['id']==first['id']
    with pytest.raises(RuntimeConflict,match='payload_conflict'):
        enqueue(repository,actor,key='stable',request={'query':'Different question'})

def test_two_workers_only_one_owner_and_stale_fence_rejected(shared):
    repository,actor=shared
    run=enqueue(repository,actor)
    with ThreadPoolExecutor(2) as pool:
        claimed=list(pool.map(lambda _:repository.claim(run['id'],'chat'),range(2)))
    owner=next(item for item in claimed if item)
    assert sum(item is not None for item in claimed)==1
    with repository.transaction() as db:
        db.execute('UPDATE runtime_runs SET lease_until=0 WHERE id=%s',(run['id'],))
    replacement=repository.claim(run['id'],'chat')
    assert replacement['fence']>owner['fence']
    with execution_scope(run['id'],owner['fence'],owner['owner_token'],actor):
        with repository.transaction() as db,pytest.raises(ExecutionLost): assert_execution(db)
    with pytest.raises(ExecutionLost): repository.finish(owner)
    repository.finish(replacement,result={'message_id':'message-1'})

def test_database_events_survive_redis_stream_loss(shared):
    repository,actor=shared
    run=enqueue(repository,actor)
    repository.relay()
    client=redis_client()
    assert client.xlen(f'{namespace()}:ev:{run["id"]}')==1
    client.delete(f'{namespace()}:ev:{run["id"]}')
    claimed=repository.claim(run['id'],'chat')
    repository.finish(claimed)
    assert [event['seq'] for event in repository.events(run['id'])]==[1,2,3]
    assert [event['event_type'] for event in repository.events(run['id'],after=2)]==['run.completed']

def test_cancel_invalidates_owner_and_is_idempotent(shared):
    repository,actor=shared
    run=enqueue(repository,actor)
    owner=repository.claim(run['id'],'chat')
    assert repository.cancel(run['id'],actor)['state']=='cancelled'
    repository.cancel(run['id'],actor)
    assert len(repository.events(run['id']))==3
    assert not repository.heartbeat(owner)
    with pytest.raises(ExecutionLost): repository.finish(owner)

def test_private_postgres_fts_and_sqlite_literal_binding(shared):
    repository,_=shared
    assert bind_sql("SELECT '?' AS literal, ? AS value, '50%' AS rate")=="SELECT '?' AS literal, %s AS value, '50%%' AS rate"
    db=PostgresConnection(os.environ['DATABASE_URL'],'private_files')
    try:
        from data_persistence.private_files import AttachmentStore
        store=AttachmentStore(os.environ['DATABASE_URL'])
        identity=uuid4().hex
        store.connection().execute('INSERT INTO evidence_fts(evidence_id,attachment_id,content) VALUES(?,?,?)',(identity,identity,'Retention duration is seven years.'))
        rows=store.connection().execute('SELECT evidence_id,attachment_id,bm25(evidence_fts) AS rank FROM evidence_fts WHERE evidence_fts MATCH ? AND attachment_id IN (?) ORDER BY rank LIMIT ?',('retention',identity,5)).fetchall()
        assert rows[0]['evidence_id']==identity
        store.connection().execute('DELETE FROM evidence_fts WHERE evidence_id=?',(identity,))
    finally: db.close()

def test_model_hard_quota_survives_redis_counter_loss(shared):
    repository,actor=shared
    from data_persistence.admission import ModelReservation,model_actor_scope
    with repository.transaction() as db:
        old=db.execute("SELECT value FROM runtime_limits WHERE name='MODEL_MAX_CONCURRENT'").fetchone()['value']
        db.execute("UPDATE runtime_limits SET value=1 WHERE name='MODEL_MAX_CONCURRENT'")
    try:
        with model_actor_scope(actor):
            first=ModelReservation('https://model.example.invalid/chat/completions',{'max_tokens':100},10)
            with pytest.raises(RuntimeCapacity): ModelReservation('https://model.example.invalid/chat/completions',{'max_tokens':100},10)
            first.settle(usage={'prompt_tokens':10,'completion_tokens':20},completed=True)
            second=ModelReservation('https://model.example.invalid/chat/completions',{'max_tokens':100},10)
            second.settle(rejected=True)
    finally:
        with repository.transaction() as db: db.execute("UPDATE runtime_limits SET value=%s WHERE name='MODEL_MAX_CONCURRENT'",(old,))

def test_uncertain_provider_call_keeps_its_slot_after_timeout(shared):
    repository,actor=shared
    from data_persistence.admission import ModelReservation,model_actor_scope
    with repository.transaction() as db:
        old=db.execute("SELECT value FROM runtime_limits WHERE name='MODEL_MAX_CONCURRENT'").fetchone()['value']
        db.execute("UPDATE runtime_limits SET value=1 WHERE name='MODEL_MAX_CONCURRENT'")
    try:
        with model_actor_scope(actor):
            first=ModelReservation('https://model.example.invalid/chat/completions',{'max_tokens':100},1)
            first.settle(provider_request_id='provider-fixture-1')
            with repository.transaction() as db:
                db.execute('UPDATE runtime_model_reservations SET lease_until=0 WHERE id=%s',(first.ident,))
                row=db.execute('SELECT state,provider_request_id FROM runtime_model_reservations WHERE id=%s',(first.ident,)).fetchone()
            assert row=={'state':'uncertain','provider_request_id':'provider-fixture-1'}
            with pytest.raises(RuntimeCapacity):ModelReservation('https://model.example.invalid/chat/completions',{'max_tokens':100},1)
    finally:
        with repository.transaction() as db:db.execute("UPDATE runtime_limits SET value=%s WHERE name='MODEL_MAX_CONCURRENT'",(old,))

def test_lost_execution_projection_is_rebuilt_from_database(shared):
    repository,actor=shared
    run=enqueue(repository,actor)
    owner=repository.claim(run['id'],'chat')
    client=redis_client('quota')
    keys=repository.quota_keys('chat',actor)
    client.delete(*keys)
    second=enqueue(repository,actor)
    replacement=repository.claim(second['id'],'chat')
    assert client.zcard(keys[0])==2
    assert client.zscore(keys[0],owner['owner_token']) is not None
    repository.finish(replacement)
    repository.finish(owner)

def test_research_state_and_event_are_atomic_and_approval_requeues(shared):
    repository,actor=shared
    from deep_research.repository import SQLiteResearchRepository
    from agent.schemas.research import ResearchJob,ResearchRequest,SourceScope,ResearchJobStatus,ResearchEventType
    research=SQLiteResearchRepository(os.environ['DATABASE_URL'])
    identity='research-'+uuid4().hex
    try:
        job=ResearchJob(research_id=identity,user_id=actor,request=ResearchRequest(query='What is the documented retention period?',source_scope=SourceScope(document_ids=['fixture-doc'])))
        research.create_job(job)
        assert repository.get(identity)['state']=='queued'
        owner=repository.claim(identity,'research')
        with execution_scope(identity,owner['fence'],owner['owner_token'],actor):
            research.transition_job(identity,expected_statuses=[ResearchJobStatus.CREATED],status=ResearchJobStatus.PLANNING)
            research.transition_job(identity,expected_statuses=[ResearchJobStatus.PLANNING],status=ResearchJobStatus.AWAITING_APPROVAL)
            # Post-stage bookkeeping must still work before the Worker yields.
            research.append_event(research_id=identity,event_key='plan-finished',event_type=ResearchEventType.STAGE_COMPLETED,message='Plan ready.')
        repository.finish(owner,state='awaiting_approval')
        assert repository.get(identity)['state']=='awaiting_approval'
        research.transition_job(identity,expected_statuses=[ResearchJobStatus.AWAITING_APPROVAL],status=ResearchJobStatus.READY)
        assert repository.get(identity)['state']=='queued'
        replacement=repository.claim(identity,'research')
        assert replacement['fence']>owner['fence']
        with execution_scope(identity,owner['fence'],owner['owner_token'],actor),pytest.raises(ExecutionLost):
            research.append_event(research_id=identity,event_key='stale',event_type=ResearchEventType.STAGE_COMPLETED,message='Must not commit.')
        assert all('query' not in json.loads(item['payload_json']) for item in repository.events(identity))
    finally:research.close()

def test_postgres_checkpoint_rejects_stale_worker(shared):
    repository,actor=shared
    import psycopg
    from psycopg.rows import dict_row
    from langgraph.checkpoint.base import empty_checkpoint
    from deep_research.shared_checkpointer import FencedPostgresSaver
    run=enqueue(repository,actor)
    owner=repository.claim(run['id'],'chat')
    with psycopg.connect(os.environ['DATABASE_URL'],autocommit=True,prepare_threshold=0,row_factory=dict_row) as connection:
        saver=FencedPostgresSaver(connection);saver.setup()
        config={'configurable':{'thread_id':run['id'],'checkpoint_ns':''}}
        with execution_scope(run['id'],owner['fence'],owner['owner_token'],actor):
            saved=saver.put(config,empty_checkpoint(),{'source':'input','step':0,'parents':{}},{})
            assert saver.get_tuple(saved) is not None
        repository.cancel(run['id'],actor)
        with execution_scope(run['id'],owner['fence'],owner['owner_token'],actor),pytest.raises(ExecutionLost):
            saver.put(config,empty_checkpoint(),{'source':'input','step':1,'parents':{}},{})
        saver.delete_thread(run['id'])

def test_exhausted_research_recovery_finishes_native_job_too(shared):
    repository,actor=shared
    from deep_research.repository import SQLiteResearchRepository
    from agent.schemas.research import ResearchJob,ResearchRequest,SourceScope,ResearchJobStatus
    research=SQLiteResearchRepository(os.environ['DATABASE_URL'])
    identity='research-'+uuid4().hex
    try:
        research.create_job(ResearchJob(research_id=identity,user_id=actor,request=ResearchRequest(query='What is the documented retention period?',source_scope=SourceScope(document_ids=['fixture-doc']))))
        owner=repository.claim(identity,'research')
        with execution_scope(identity,owner['fence'],owner['owner_token'],actor):
            research.transition_job(identity,expected_statuses=[ResearchJobStatus.CREATED],status=ResearchJobStatus.PLANNING)
        with repository.transaction() as db:db.execute('UPDATE runtime_runs SET lease_until=0,attempt=3 WHERE id=%s',(identity,))
        assert repository.claim(identity,'research') is None
        assert research.get_job(identity).status==ResearchJobStatus.FAILED
        assert repository.get(identity)['state']=='failed'
        assert repository.events(identity)[-1]['event_type']=='run.failed'
    finally:research.close()

def test_real_stream_worker_processes_a_durable_command_once(shared):
    repository,actor=shared
    from cluster_worker import Worker
    run=enqueue(repository,actor)
    repository.reconcile()
    repository.relay()
    calls=[]
    worker=Worker('chat',repository=repository,executor=lambda task:(calls.append(task['id']) or {'status':'completed','message_id':'fixture-result'}))
    worker.scan_once(block=1)
    assert repository.get(run['id'])['state']=='completed'
    assert calls==[run['id']]
    worker.scan_once(block=1)
    assert calls==[run['id']]
