"""Opt-in SSE infrastructure load test on a marked disposable database.

Creates synthetic users/sessions/runs, opens real HTTP connections to two
compiled BFFs and publishes a progress burst through the actual outbox relay.
It does not execute models, retrieval or native source permission checks.
"""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from uuid import uuid4
from urllib.parse import urlparse

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'data-persistence'))
import httpx
import psycopg
import redis
from data_persistence.runtime import RuntimeRepository


async def exercise(args,fixtures,repository,report):
    errors=[];connections=[];readers=[];latencies=[]
    semaphore=asyncio.Semaphore(100)
    delivery=asyncio.Event();committed=[0.0]
    limits=httpx.Limits(max_connections=args.connections+10,max_keepalive_connections=args.connections+10)
    async with httpx.AsyncClient(limits=limits,timeout=httpx.Timeout(60,read=120),trust_env=False) as client:
        async def listen(response,iterator):
            try:
                async for line in iterator:
                    if line.startswith('data: '):
                        value=json.loads(line[6:])
                        if value.get('code'):errors.append(str(value['code']))
                        if value.get('seq')==2:
                            latencies.append((time.monotonic()-committed[0])*1000)
                            if len(latencies)==args.connections:delivery.set()
            except Exception as error:errors.append(type(error).__name__)
        async def connect(index,fixture):
            async with semaphore:
                try:
                    request=client.build_request('GET',f'http://127.0.0.1:{args.port+index%2}/api/chat-runs/{fixture[2]}/events',headers={'Cookie':f'qa_session_v2={fixture[1]}'})
                    response=await client.send(request,stream=True)
                    if response.status_code!=200:
                        errors.append(f'HTTP_{response.status_code}');await response.aclose();return
                    iterator=response.aiter_lines()
                    async for line in iterator:
                        if line.startswith('data: '):
                            first=json.loads(line[6:])
                            if first.get('seq')!=1:
                                errors.append(str(first.get('code') or 'invalid_initial_event'))
                                await response.aclose();return
                            break
                    else:
                        errors.append('initial_event_missing');await response.aclose();return
                    connections.append(response)
                    readers.append(asyncio.create_task(listen(response,iterator)))
                    if len(connections)%1000==0:print(f'Connected {len(connections)} SSE clients',flush=True)
                except Exception as error:errors.append(type(error).__name__)
        started=time.monotonic()
        await asyncio.gather(*(connect(index,fixture) for index,fixture in enumerate(fixtures)))
        report['connected']=len(connections);report['connect_seconds']=round(time.monotonic()-started,3)
        if len(connections)!=args.connections:raise RuntimeError('not_all_sse_connections_opened')
        await asyncio.sleep(args.idle_seconds)
        def publish():
            with repository.transaction() as db:
                now=time.time()
                ids=[fixture[2] for fixture in fixtures]
                db.execute('UPDATE runtime_runs SET last_seq=2 WHERE id=ANY(%s)',(ids,))
                for run_id in ids:
                    event_id=uuid4().hex
                    payload=json.dumps({'status':'running','stage':'verifying'})
                    db.execute("INSERT INTO runtime_events VALUES(%s,2,%s,'run.stage_changed',%s,%s)",(run_id,event_id,payload,now))
                    encoded=json.dumps({'schema_version':1,'event_id':event_id,'run_id':run_id,'seq':2,'type':'run.stage_changed','payload':json.loads(payload),'occurred_at':now})
                    db.execute("INSERT INTO runtime_outbox(id,run_id,category,seq,payload_json,created_at) VALUES(%s,%s,'event',2,%s,%s)",(event_id,run_id,encoded,now))
            committed[0]=time.monotonic()
            while repository.relay():pass
        await asyncio.to_thread(publish)
        try:await asyncio.wait_for(delivery.wait(),timeout=90)
        except TimeoutError:pass
        report['events_received']=len(latencies)
        report['connection_errors']=errors[:20];report['error_count']=len(errors)
        ordered=sorted(latencies)
        report['event_latency_ms']={f'p{percent}':round(ordered[min(len(ordered)-1,int(len(ordered)*percent/100))],2) for percent in (50,95,99)} if ordered else {}
        for task in readers:task.cancel()
        await asyncio.gather(*readers,return_exceptions=True)
        await asyncio.gather(*(response.aclose() for response in connections),return_exceptions=True)
        report['delivery_passed']=len(connections)==args.connections and len(latencies)==args.connections and not errors
        report['event_p95_target_ms']=args.event_p95_ms
        report['latency_slo_passed']=bool(ordered) and report['event_latency_ms']['p95']<=args.event_p95_ms
        report['passed']=report['delivery_passed'] and report['latency_slo_passed']


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--connections',type=int,default=1000);parser.add_argument('--idle-seconds',type=int,default=20)
    parser.add_argument('--event-p95-ms',type=float,default=1000)
    parser.add_argument('--port',type=int,default=13221)
    args=parser.parse_args()
    if not 1<=args.connections<=10000:raise ValueError('connections_out_of_range')
    if args.event_p95_ms<=0:raise ValueError('event_p95_target_out_of_range')
    url=os.environ['AI_QA_TEST_DATABASE_URL']
    if not urlparse(url).path.startswith('/aiqa_scaling'):raise ValueError('disposable_database_required')
    args.output.mkdir(parents=True,exist_ok=True)
    namespace='load-'+uuid4().hex
    env={**os.environ,'DATABASE_URL':url,'MULTI_INSTANCE_ENABLED':'true','NODE_ENV':'production','RUNTIME_NAMESPACE':namespace,
         'SESSION_COOKIE_SECURE':'false','SHARED_STORAGE_ROOT':str(args.output/'runtime'),'AGENT_BASE_URL':'http://127.0.0.1:9',
         'PERSONAL_LIBRARY_ENABLED':'false','ATTACHMENTS_ENABLED':'false','ALLOW_DEV_LOGIN':'false','SESSION_SECRET':secrets.token_hex(32)}
    redis_url=os.getenv('AI_QA_TEST_REDIS_URL','redis://127.0.0.1:26379/0')
    for kind in ('SESSION','QUOTA','EVENTS'):env[f'REDIS_{kind}_URL']=redis_url
    os.environ.update(env)
    repository=RuntimeRepository(url);client=redis.Redis.from_url(redis_url,decode_responses=True)
    now=int(time.time());fixtures=[];processes=[];logs=[];old_limit=None
    report={'requested':args.connections,'real_model':False,'native_permissions':False,'multi_host':False,'synthetic_sessions':True}
    try:
        with repository.transaction() as db:
            old_limit=db.execute("SELECT value FROM runtime_limits WHERE name='GLOBAL_SUBMISSIONS_PER_MINUTE'").fetchone()['value']
            db.execute("UPDATE runtime_limits SET value=%s WHERE name='GLOBAL_SUBMISSIONS_PER_MINUTE'",(args.connections+1000,))
            for index in range(args.connections):fixtures.append((f'{namespace}-{index}',secrets.token_hex(32),f'run-{namespace}-{index}'))
            with db.cursor().copy('COPY users(id,email,name,avatar,username,provider,provider_id,created_at) FROM STDIN') as copy:
                for actor,_,_ in fixtures:copy.write_row((actor,actor+'@example.invalid','Load Fixture','',actor,'sso',actor,now))
            with db.cursor().copy('COPY chats(id,user_id,title,created_at) FROM STDIN') as copy:
                for actor,_,run in fixtures:copy.write_row((run,actor,'Connection fixture',now))
            with db.cursor().copy('COPY auth_sessions(session_hash,user_id,auth_epoch,expires_at) FROM STDIN') as copy:
                for actor,token,_ in fixtures:copy.write_row((hashlib.sha256(token.encode()).hexdigest(),actor,0,now+3600))
            with db.cursor().copy('COPY runtime_runs(id,kind,actor_id,chat_id,request_key,request_hash,request_json,state,last_seq,created_at,updated_at) FROM STDIN') as copy:
                for actor,_,run in fixtures:copy.write_row((run,'chat',actor,run,run,run,'{}','running',1,now,now))
            with db.cursor().copy('COPY runtime_events(run_id,seq,event_id,event_type,payload_json,occurred_at) FROM STDIN') as copy:
                for _,_,run in fixtures:copy.write_row((run,1,uuid4().hex,'run.started','{"status":"running","stage":"generating"}',now))
        pipe=client.pipeline(transaction=False)
        for actor,token,_ in fixtures:pipe.set(f'{namespace}:session:{hashlib.sha256(token.encode()).hexdigest()}',json.dumps({'userId':actor,'expiresAt':now+3600,'idleUntil':now+1800}),ex=1800)
        pipe.execute()
        for offset in (0,1):
            log=(args.output/f'web-{offset}.txt').open('w',encoding='utf-8');logs.append(log)
            processes.append(subprocess.Popen(['node',str(args.build/'server'/'index.mjs')],env={**env,'NITRO_HOST':'127.0.0.1','NITRO_PORT':str(args.port+offset)},stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)))
        import requests
        for offset in (0,1):
            deadline=time.monotonic()+30
            while True:
                try:
                    if requests.get(f'http://127.0.0.1:{args.port+offset}/api/runtime/ready',timeout=1).ok:break
                except requests.RequestException:pass
                if time.monotonic()>deadline:raise RuntimeError('BFF startup timeout')
                time.sleep(.2)
        asyncio.run(exercise(args,fixtures,repository,report))
    except BaseException as error:
        report['passed']=False;report['error_type']=type(error).__name__;raise
    finally:
        for process in processes:
            if process.poll() is None:process.terminate();process.wait(timeout=10)
        for log in logs:log.close()
        ids=[fixture[2] for fixture in fixtures];actors=[fixture[0] for fixture in fixtures]
        with repository.transaction() as db:
            for table in ('runtime_outbox','runtime_events'):db.execute(f'DELETE FROM {table} WHERE run_id=ANY(%s)',(ids,))
            db.execute('DELETE FROM runtime_runs WHERE id=ANY(%s)',(ids,))
            db.execute('DELETE FROM auth_sessions WHERE user_id=ANY(%s)',(actors,))
            db.execute('DELETE FROM chats WHERE id=ANY(%s)',(ids,));db.execute('DELETE FROM users WHERE id=ANY(%s)',(actors,))
            if old_limit is not None:db.execute("UPDATE runtime_limits SET value=%s WHERE name='GLOBAL_SUBMISSIONS_PER_MINUTE'",(old_limit,))
        keys=list(client.scan_iter(namespace+':*'))
        if keys:client.delete(*keys)
        (args.output/'result.json').write_text(json.dumps(report,indent=2)+'\n','utf-8')
    print(json.dumps(report,indent=2))
    if not report.get('passed'):raise SystemExit(1)


if __name__=='__main__':main()
