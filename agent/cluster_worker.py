"""Independent Redis Streams consumers and outbox relay.

Run from agent/: python -m cluster_worker migrate|relay|chat|research.
"""
from __future__ import annotations
import argparse
import json
import logging
import os
from pathlib import Path
import signal
import sys
from threading import Event, Thread
import time
from uuid import uuid4

ROOT=Path(__file__).resolve().parent.parent
for directory in ('data-persistence','data-pipeline','toolset'):
    sys.path.insert(0,str(ROOT/directory))

from data_persistence.runtime import RuntimeRepository, RuntimeCapacity, redis_client, namespace, enabled, TERMINAL
from data_persistence.execution_context import execution_scope, ExecutionLost

logger=logging.getLogger('aiqa.cluster')


class Worker:
    def __init__(self,kind,*,executor=None,repository=None):
        if kind not in {'chat','research'}: raise ValueError('invalid_worker_kind')
        self.kind=kind
        self.repository=repository or RuntimeRepository()
        self.executor=executor or self.execute
        self.consumer=f"{os.getenv('APP_INSTANCE_ID','worker')}-{uuid4().hex}"
        self.key=f'{namespace()}:cmd:{kind}'
        self.group=f'{kind}-workers-v1'
        self.research_runtime=None
        self.container=None

    def execute(self,run):
        if self.kind=='chat':
            import requests
            origin=os.getenv('WEB_INTERNAL_BASE_URL','')
            token=os.getenv('AGENT_INTERNAL_TOKEN','')
            if not origin.startswith(('http://','https://')) or not token: raise RuntimeError('web_worker_not_configured')
            response=requests.post(origin.rstrip('/')+'/api/internal/runtime/chat-execute',
                headers={'X-Agent-Internal-Token':token,'X-Execution-ID':run['id'],'X-Execution-Fence':str(run['fence']),'X-Execution-Token':run['owner_token']},
                json={},timeout=(5,240),allow_redirects=False)
            response.raise_for_status()
            return response.json()
        if self.research_runtime is None:
            from agent.runtime.lifecycle import get_application_container
            from deep_research.execution import ResearchRuntimeService
            from deep_research.access import ResearchAccessPolicy
            from agent.config.settings import settings
            self.container=get_application_container()
            agent=self.container.startup()
            self.container.warmup_retrieval()
            self.research_runtime=ResearchRuntimeService.from_enterprise_catalog(
                search_tool=agent.registry.get_tool('search_documents'),read_tool=agent.registry.get_tool('get_document'),
                access_policy=ResearchAccessPolicy(agent.permission_service),database_path=settings.RESEARCH_DATABASE_PATH)
        runtime=self.research_runtime
        job=runtime.control_plane.get_job(run['id'])
        if job.status.value in {'created','planning'}: runtime.control_plane.resume_planning_job(run['id'])
        elif job.status.value=='ready':
            runtime.control_plane.claim_for_execution(run['id'])
            runtime.team_runtime.run(run['id'])
        elif job.status.value in {'researching','synthesizing'}: runtime.team_runtime.resume(run['id'])
        job=runtime.control_plane.get_job(run['id'])
        if job.status.value not in TERMINAL | {'awaiting_approval'}: raise RuntimeError('research_execution_incomplete')
        return {'status':job.status.value}

    def process(self,message_id,payload):
        redis=redis_client()
        if payload.get('schema_version')!=1 or payload.get('kind')!=self.kind or not isinstance(payload.get('run_id'),str):
            redis.xadd(f'{namespace()}:cmd:dead',{'code':'invalid_command','message_id':message_id})
            redis.xack(self.key,self.group,message_id)
            return
        try: run=self.repository.claim(payload['run_id'],self.kind)
        except RuntimeCapacity:
            return  # Durable reconciliation retries without a hot requeue loop.
        if not run:
            try: current=self.repository.get(payload['run_id'])
            except KeyError:
                redis.xack(self.key,self.group,message_id); return
            if current['state'] in TERMINAL | {'awaiting_approval'}: redis.xack(self.key,self.group,message_id)
            return
        stopped=Event()
        def heartbeat():
            while not stopped.wait(10):
                try:
                    if not self.repository.heartbeat(run): return
                except Exception: return
        thread=Thread(target=heartbeat,daemon=True); thread.start()
        try:
            with execution_scope(run['id'],run['fence'],run['owner_token'],run['actor_id']):
                result=self.executor(run)
            state=result.get('status','completed') if self.kind=='research' else 'completed'
            self.repository.finish(run,state=state,result=result)
            redis.xack(self.key,self.group,message_id)
        except ExecutionLost:
            pass  # New owner/cancellation decides the authoritative outcome.
        except Exception as exc:
            logger.warning('worker attempt failed kind=%s error=%s',self.kind,type(exc).__name__)
            try:
                if self.kind=='research':
                    with self.repository.transaction() as db:
                        from data_persistence.execution_context import assert_execution
                        with execution_scope(run['id'],run['fence'],run['owner_token'],run['actor_id']):
                            assert_execution(db)
                            self.repository.fail_research(db,run['id'])
                self.repository.finish(run,state='failed',error_code='execution_failed')
                redis.xack(self.key,self.group,message_id)
            except ExecutionLost: pass
        finally:
            stopped.set(); thread.join(timeout=1)

    def scan_once(self,block=1000):
        import redis as redis_module
        redis=redis_client()
        try: redis.xgroup_create(self.key,self.group,id='0-0',mkstream=True)
        except redis_module.ResponseError as exc:
            if 'BUSYGROUP' not in str(exc): raise
        reclaimed=redis.xautoclaim(self.key,self.group,self.consumer,min_idle_time=60000,start_id='0-0',count=1)
        messages=reclaimed[1]
        if not messages:
            batches=redis.xreadgroup(self.group,self.consumer,{self.key:'>'},count=1,block=block)
            messages=batches[0][1] if batches else []
        for message_id,fields in messages:
            try: payload=json.loads(fields.get('payload','{}'))
            except ValueError: payload={}
            self.process(message_id,payload)
        return len(messages)

    def close(self):
        if self.research_runtime: self.research_runtime.close()
        if self.container: self.container.shutdown()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('role',choices=['migrate','relay','chat','research'])
    args=parser.parse_args()
    repository=RuntimeRepository()
    if args.role=='migrate':
        os.environ['AI_QA_SCHEMA_MIGRATION']='true'
        repository.migrate()
        from deep_research.repository import SQLiteResearchRepository
        from data_persistence.private_files import AttachmentStore
        import psycopg
        from psycopg.rows import dict_row
        from langgraph.checkpoint.postgres import PostgresSaver
        with SQLiteResearchRepository(os.environ['DATABASE_URL']):pass
        private=AttachmentStore(os.environ['DATABASE_URL']);private.connection().close()
        with psycopg.connect(os.environ['DATABASE_URL'],autocommit=True,prepare_threshold=0,row_factory=dict_row) as connection:
            PostgresSaver(connection).setup()
        print('Shared runtime, Research, checkpoint and private-file schemas migrated'); return
    if not enabled(): raise RuntimeError('MULTI_INSTANCE_ENABLED_required')
    stop=Event()
    signal.signal(signal.SIGINT,lambda *_:stop.set())
    signal.signal(signal.SIGTERM,lambda *_:stop.set())
    worker=Worker(args.role,repository=repository) if args.role!='relay' else None
    last_maintenance=0
    try:
        while not stop.is_set():
            try:
                if worker: worker.scan_once()
                else:
                    repository.reconcile(); repository.relay()
                    if time.monotonic()-last_maintenance>60:
                        repository.maintenance();last_maintenance=time.monotonic()
                    stop.wait(0.05)
            except Exception as exc:
                logger.warning('runtime dependency interrupted error=%s',type(exc).__name__)
                stop.wait(2)
    finally:
        if worker: worker.close()


if __name__=='__main__': main()
