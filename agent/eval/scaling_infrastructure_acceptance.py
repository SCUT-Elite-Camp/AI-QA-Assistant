"""Actual dual-BFF/PostgreSQL/Redis protocol test with a synthetic Agent.

This deliberately does NOT establish real model quality, native source
permission acceptance, high availability, multi-host or 10,000-user capacity.
"""
import argparse
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread,Event
import time
from uuid import uuid4
from urllib.parse import urlparse

ROOT=Path(__file__).resolve().parents[2]
for folder in ('data-persistence','data-pipeline','toolset','agent'):sys.path.insert(0,str(ROOT/folder))
import requests
from data_persistence.runtime import RuntimeRepository
from cluster_worker import Worker


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--port',type=int,default=13211)
    args=parser.parse_args()
    url=os.environ['AI_QA_TEST_DATABASE_URL']
    if not urlparse(url).path.startswith('/aiqa_scaling'):raise ValueError('disposable_aiqa_scaling_database_required')
    args.output.mkdir(parents=True,exist_ok=True)
    env=os.environ.copy()
    ident=uuid4().hex
    secret=uuid4().hex+uuid4().hex
    redis_url=os.getenv('AI_QA_TEST_REDIS_URL','redis://127.0.0.1:26379/0')
    env.update(DATABASE_URL=url,MULTI_INSTANCE_ENABLED='true',NODE_ENV='production',
        RUNTIME_NAMESPACE='accept-'+ident,SESSION_COOKIE_SECURE='false',SESSION_SECRET=secret,
        SSO_ENABLED='true',SSO_GATEWAY_SECRET=secret,ALLOW_DEV_LOGIN='false',
        AGENT_API_KEY=secret,AGENT_INTERNAL_TOKEN=secret,
        AGENT_BASE_URL=f'http://127.0.0.1:{args.port+2}',WEB_INTERNAL_BASE_URL=f'http://127.0.0.1:{args.port+1}',
        PERSONAL_LIBRARY_ENABLED='false',ATTACHMENTS_ENABLED='false',PERSISTENT_MEMORY_ENABLED='false',
        SHARED_STORAGE_ROOT=str(args.output/'runtime'),TOPICS_DATA_DIR=str(args.output/'runtime'/'topics'))
    for kind in ('SESSION','QUOTA','EVENTS'):env[f'REDIS_{kind}_URL']=redis_url
    # The Python worker/relay use the same isolated configuration as both BFFs.
    os.environ.update(env)
    calls=[]
    class AgentStub(BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def do_POST(self):
            size=int(self.headers.get('content-length','0'));body=json.loads(self.rfile.read(size))
            if self.path!='/api/internal/chat/retrieval/stream':self.send_error(404);return
            calls.append(body['query'])
            proof={'schema_version':'evidence.provenance.v1','complete':True,'dependencies':[]}
            self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
            def send(kind,data):self.wfile.write(f'event: {kind}\ndata: {json.dumps(data)}\n\n'.encode());self.wfile.flush()
            send('source',{'evidence_provenance':proof});send('answer-start',{})
            time.sleep(4)
            send('token',{'content':'Four.'});send('answer',{'content':'Four.'});send('citations',[])
            send('done',{'status':'success','evidence_provenance':proof})
    server=ThreadingHTTPServer(('127.0.0.1',args.port+2),AgentStub)
    server_thread=Thread(target=server.serve_forever,daemon=True);server_thread.start()
    processes=[];logs=[];stop=Event();worker=None
    report={'real_model':False,'native_permissions':False,'multi_host':False,'capacity_test':False,'checks':{}}
    try:
        for offset in (0,1):
            process_env={**env,'NITRO_PORT':str(args.port+offset),'NITRO_HOST':'127.0.0.1','APP_INSTANCE_ID':f'accept-web-{offset}'}
            log=(args.output/f'web-{offset}.txt').open('w',encoding='utf-8');logs.append(log)
            process=subprocess.Popen(['node',str(args.build/'server'/'index.mjs')],env=process_env,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            processes.append(process)
        for offset in (0,1):
            deadline=time.monotonic()+30
            while True:
                try:
                    response=requests.get(f'http://127.0.0.1:{args.port+offset}/api/runtime/ready',timeout=1)
                    if response.ok:break
                except requests.RequestException:pass
                if time.monotonic()>deadline:raise RuntimeError('BFF startup timeout; inspect output logs')
                time.sleep(.2)
        client=requests.Session()
        first=f'http://127.0.0.1:{args.port}';second=f'http://127.0.0.1:{args.port+1}'
        def login(actor,origin):
            body={'userId':actor,'username':actor,'name':'Infrastructure Test','email':actor+'@example.invalid','departments':[]}
            timestamp=str(int(time.time()));nonce=uuid4().hex
            canonical=json.dumps(body,sort_keys=True,separators=(',',':'))
            signature=hmac.new(secret.encode(),f'{timestamp}\n{nonce}\n{canonical}'.encode(),hashlib.sha256).hexdigest()
            proof={'X-SSO-Timestamp':timestamp,'X-SSO-Nonce':nonce,'X-SSO-Signature':signature}
            result=client.post(origin+'/api/auth/sso/login',json=body,headers=proof,timeout=10)
            result.raise_for_status()
            assert requests.post(origin+'/api/auth/sso/login',json=body,headers=proof,timeout=10).status_code in (401,403)
            report['checks']['sso_proof_replay_denied']=True
        actor='accept-'+ident
        assert requests.post(first+'/api/auth/sso/login',json={'userId':actor,'username':actor,'name':'Untrusted','email':actor+'@example.invalid','departments':[]},timeout=10).status_code in (401,403)
        report['checks']['unsigned_sso_denied']=True
        login(actor,first)
        assert client.get(second+'/api/session',timeout=5).json()['user']['id']==actor
        report['checks']['cross_replica_session']=True
        csrf=client.cookies.get('csrf-token');headers={'X-CSRF-Token':csrf}
        created=client.post(first+'/api/chats',json={'input':'What is two plus two?','knowledge_base_retrieval_enabled':False},headers=headers,timeout=10);created.raise_for_status()
        chat=created.json()
        saved=client.get(first+'/api/chats/'+chat['id'],timeout=5).json()
        payload={'messages':[saved['messages'][0]]}
        accepted=client.post(first+'/api/chats/'+chat['id'],json=payload,headers=headers,timeout=10);accepted.raise_for_status()
        run_id=accepted.json()['run_id']
        assert client.get(first+f'/api/chat-runs/{run_id}/events?after=v1:chat_run:{run_id}:1:99999',timeout=5).status_code==400
        assert client.post(second+'/api/internal/runtime/chat-execute',json={},timeout=5).status_code in (401,403)
        report['checks'].update(future_cursor_denied=True,internal_execution_requires_server_token=True)
        repository=RuntimeRepository(url)
        def relay():
            while not stop.wait(.05):
                try:repository.reconcile();repository.relay()
                except Exception as error:
                    report.setdefault('relay_errors',[]).append(type(error).__name__)
        relay_thread=Thread(target=relay,daemon=True);relay_thread.start()
        worker=Worker('chat',repository=repository)
        def consume():
            while not stop.is_set():worker.scan_once(block=100)
        worker_thread=Thread(target=consume,daemon=True);worker_thread.start()
        cursor=''
        with client.get(first+f'/api/chat-runs/{run_id}/events',stream=True,timeout=(5,20)) as response:
            response.raise_for_status()
            for line in response.iter_lines(chunk_size=1,decode_unicode=True):
                if line.startswith('id: '):cursor=line[4:];break
        assert cursor
        processes[0].terminate();processes[0].wait(timeout=10)
        received=[]
        with client.get(second+f'/api/chat-runs/{run_id}/events',headers={'Last-Event-ID':cursor},stream=True,timeout=(5,30)) as response:
            response.raise_for_status()
            for line in response.iter_lines(chunk_size=1,decode_unicode=True):
                if line.startswith('event: '):received.append(line[7:])
                if line=='event: run.completed':break
        snapshot=client.get(second+f'/api/chat-runs/{run_id}',timeout=5);snapshot.raise_for_status()
        assert snapshot.json()['status']=='completed',snapshot.text
        result=client.get(second+f'/api/chat-runs/{run_id}/result',timeout=5);result.raise_for_status()
        assert result.json()['message']['parts'][0]['text']=='Four.'
        retry=client.post(second+'/api/chats/'+chat['id'],json=payload,headers=headers,timeout=10);retry.raise_for_status()
        assert retry.json()['run_id']==run_id
        assert len(calls)==1
        report['checks'].update(cross_replica_resume=True,disconnect_does_not_cancel=True,idempotent_retry=True,single_model_stub_call=True,final_result_read=True)
        report['events_received']=received
        with repository.transaction() as db:
            assert db.execute("SELECT count(*) AS n FROM messages WHERE chat_id=%s AND role='assistant'",(chat['id'],)).fetchone()['n']==1
        report['checks']['single_assistant_persistence']=True
        temp_payload={'messages':[{'id':'temp-'+ident,'role':'user','parts':[{'type':'text','text':'What is two plus two?'}]}],'selectedText':'Arithmetic'}
        temporary=client.post(second+'/api/chats/temp-ask',json=temp_payload,headers=headers,timeout=10);temporary.raise_for_status()
        assert temporary.status_code==202 and temporary.json()['temporary'] is True
        temporary_retry=client.post(second+'/api/chats/temp-ask',json=temp_payload,headers=headers,timeout=10);temporary_retry.raise_for_status()
        assert temporary_retry.json()['run_id']==temporary.json()['run_id']
        temp_run=temporary.json()['run_id']
        with client.get(second+f'/api/chat-runs/{temp_run}/events',stream=True,timeout=(5,30)) as response:
            response.raise_for_status()
            for line in response.iter_lines(chunk_size=1,decode_unicode=True):
                if line=='event: run.completed':break
        temporary_result=client.get(second+f'/api/chat-runs/{temp_run}/result',timeout=5);temporary_result.raise_for_status()
        assert temporary_result.json()['message']['parts'][0]['text']=='Four.'
        assert len(calls)==2
        report['checks']['temporary_selection_durable_and_idempotent']=True
        cancelled_chat=client.post(second+'/api/chats',json={'input':'What is two plus two?','knowledge_base_retrieval_enabled':False},headers=headers,timeout=10);cancelled_chat.raise_for_status()
        cancelled_id=cancelled_chat.json()['id']
        initial=client.get(second+'/api/chats/'+cancelled_id,timeout=5).json()
        submitted=client.post(second+'/api/chats/'+cancelled_id,json={'messages':[initial['messages'][0]]},headers=headers,timeout=10);submitted.raise_for_status()
        cancelled_run=submitted.json()['run_id']
        deadline=time.monotonic()+10
        while len(calls)<3:
            if time.monotonic()>deadline:raise RuntimeError('cancellation_fixture_did_not_start')
            time.sleep(.05)
        cancelled=client.post(second+f'/api/chat-runs/{cancelled_run}/cancel',json={},headers=headers,timeout=5);cancelled.raise_for_status()
        assert cancelled.json()['status']=='cancelled'
        report['checks']['cancel_invalidates_active_execution']=True
        time.sleep(5)  # The synthetic provider finishes after cancellation.
        with repository.transaction() as db:
            assert db.execute("SELECT count(*) AS n FROM messages WHERE chat_id=%s AND role='assistant'",(cancelled_id,)).fetchone()['n']==0
        assert repository.get(cancelled_run)['state']=='cancelled'
        report['checks']['cancel_blocks_late_assistant']=True
        logout=client.delete(second+'/api/session',headers=headers,timeout=5);logout.raise_for_status()
        assert client.get(second+f'/api/chat-runs/{run_id}/result',timeout=5).status_code==401
        report['checks']['logout_blocks_resume']=True
        report['passed']=True
    except BaseException as error:
        report['passed']=False;report['error_type']=type(error).__name__
        raise
    finally:
        stop.set()
        if worker:worker.close()
        for process in processes:
            if process.poll() is None:process.terminate();process.wait(timeout=10)
        for log in logs:log.close()
        server.shutdown();server.server_close()
        (args.output/'result.json').write_text(json.dumps(report,indent=2)+'\n','utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
