import { describe,it,expect,vi } from 'vitest'
import { Pool } from 'pg'
import { H3Event } from 'nitro/h3'
import { createHash,randomUUID } from 'node:crypto'

const configured=Boolean(process.env.AI_QA_TEST_DATABASE_URL)
const event=(cookie='')=>new H3Event(new Request('http://localhost/api/session',{headers:{Cookie:cookie}}))

describe.skipIf(!configured)('actual PostgreSQL/Redis session replicas',()=>{
  it('shares sessions, revokes across replicas and rejects a restored Redis key',async()=>{
    const url=process.env.AI_QA_TEST_DATABASE_URL!
    if(!new URL(url).pathname.startsWith('/aiqa_scaling'))throw new Error('Disposable aiqa_scaling database required')
    const original={...process.env}
    const db=new Pool({connectionString:url})
    const actor=`test-${randomUUID()}`
    process.env.DATABASE_URL=url;process.env.MULTI_INSTANCE_ENABLED='true';process.env.RUNTIME_NAMESPACE=`test-${randomUUID()}`
    process.env.SHARED_STORAGE_ROOT=process.env.AI_QA_VITEST_TEMP_ROOT
    process.env.REDIS_SESSION_URL=process.env.AI_QA_TEST_REDIS_URL || 'redis://127.0.0.1:26379/0'
    let closeA:(()=>Promise<void>)|undefined
    let closeB:(()=>Promise<void>)|undefined
    const fixture=randomUUID()
    const runId=`run-test-${fixture}`
    try{
      await db.query("INSERT INTO users(id,email,name,avatar,username,provider,provider_id,created_at) VALUES($1,$2,'Test User','','test','sso',$1,extract(epoch from now())::bigint)",[actor,`${actor}@example.invalid`])
      vi.resetModules()
      const replicaA=await import('../../server/utils/redisSession')
      const runtimeA=await import('../../server/utils/sharedRuntime');closeA=runtimeA.closeSharedRuntime
      const firstEvent=event()
      const first=await replicaA.useRedisSession(firstEvent,false)
      await first.update({user:{id:actor,name:'Test User',avatar:'',username:'test'}})
      const cookie=firstEvent.res.headers.get('set-cookie')!.split(';')[0]!
      const hash=createHash('sha256').update(cookie.split('=')[1]!).digest('hex')
      const key=`${process.env.RUNTIME_NAMESPACE}:session:${hash}`
      const redisA=await runtimeA.runtimeRedis('session')
      const encoded=await redisA.get(key)
      vi.resetModules()
      const replicaB=await import('../../server/utils/redisSession')
      const runtimeB=await import('../../server/utils/sharedRuntime');closeB=runtimeB.closeSharedRuntime
      expect((await replicaB.useRedisSession(event(cookie),false)).data.user?.id).toBe(actor)
      await db.query("INSERT INTO topics(id,title,main_chat_id,created_at) VALUES($1,'Test topic',$1,extract(epoch from now())::bigint)",[fixture])
      await db.query('INSERT INTO chats(id,user_id,topic_id,created_at) VALUES($1,$2,$1,extract(epoch from now())::bigint)',[fixture,actor])
      await db.query("INSERT INTO topic_members(topic_id,user_id,role,created_at) VALUES($1,$2,'viewer',extract(epoch from now())::bigint)",[fixture,actor])
      await db.query("INSERT INTO runtime_runs(id,kind,actor_id,chat_id,request_key,request_hash,request_json,state,created_at,updated_at) VALUES($1,'chat',$2,$3,$1,'test','{}','completed',extract(epoch from now()),extract(epoch from now()))",[runId,actor,fixture])
      expect((await replicaB.readRuntimeSession(event(cookie),runId)).topic_role).toBe('viewer')
      await db.query('UPDATE users SET disabled=true WHERE id=$1',[actor])
      await expect(replicaB.readRuntimeSession(event(cookie),runId)).rejects.toMatchObject({statusCode:401})
      await db.query('UPDATE users SET disabled=false,auth_epoch=auth_epoch+1 WHERE id=$1',[actor])
      await expect(replicaB.readRuntimeSession(event(cookie),runId)).rejects.toMatchObject({statusCode:401})
      await db.query('UPDATE users SET auth_epoch=auth_epoch-1 WHERE id=$1',[actor])
      await db.query('DELETE FROM topic_members WHERE topic_id=$1',[fixture])
      await expect(replicaB.readRuntimeSession(event(cookie),runId)).rejects.toMatchObject({statusCode:403})
      await first.clear()
      expect((await replicaB.useRedisSession(event(cookie),false)).data.user).toBeUndefined()
      await redisA.set(key,encoded!,{EX:60})
      expect((await replicaB.useRedisSession(event(cookie),false)).data.user).toBeUndefined()
      await redisA.del(key)
    }finally{
      await closeA?.();await closeB?.()
      await db.query('DELETE FROM runtime_runs WHERE id=$1',[runId])
      await db.query('DELETE FROM chats WHERE id=$1',[fixture])
      await db.query('DELETE FROM topics WHERE id=$1',[fixture])
      await db.query('DELETE FROM auth_sessions WHERE user_id=$1',[actor])
      await db.query('DELETE FROM users WHERE id=$1',[actor]);await db.end()
      for(const key of ['DATABASE_URL','MULTI_INSTANCE_ENABLED','RUNTIME_NAMESPACE','REDIS_SESSION_URL','SHARED_STORAGE_ROOT','AI_QA_DATA_DIR','RESEARCH_DOCUMENTS_DIR','BM25_INDEX_PATH','TOPICS_DATA_DIR','ATTACHMENT_DATA_DIR']){if(original[key]===undefined)delete process.env[key];else process.env[key]=original[key]}
      vi.resetModules()
    }
  })
})
