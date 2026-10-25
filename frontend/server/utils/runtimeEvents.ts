import { HTTPError } from 'nitro'
import { getQuery, type HTTPEvent } from 'nitro/h3'
import { runtimePool, runtimeRedis, runtimeNamespace, multiInstanceEnabled } from './sharedRuntime'
import { readRuntimeSession } from './redisSession'
import { requireOwnedChat } from './chatAccess'
import { fetchResearchBackend } from './researchBackend'
import { randomUUID } from 'node:crypto'
import { logger } from './logger'

export interface RuntimeRun { id:string, kind:'chat'|'research', actor_id:string, chat_id:string|null, state:string, last_seq:string, result_json:string|null, error_code:string|null }
const terminal = new Set(['completed','failed','cancelled','awaiting_approval'])
const encode = new TextEncoder()
const watchers = new Map<string,{ listeners:Set<()=>void>,position:string }>()
let watching=false

// One transport reader per active resource on this BFF, shared by tabs/users.
// It carries notifications only; each subscriber checks its own authorization
// and reads the authoritative journal before releasing any event.
async function watchRun(id:string, notify:()=>void) {
  await runtimeRedis('events')
  let item=watchers.get(id)
  if(!item){item={listeners:new Set(),position:'0-0'};watchers.set(id,item)}
  item.listeners.add(notify)
  if(!watching){watching=true;void pumpNotifications()}
  return ()=>{item!.listeners.delete(notify);if(!item!.listeners.size)watchers.delete(id)}
}

async function pumpNotifications(){
  const readers:Awaited<ReturnType<typeof runtimeRedis>>[]=[]
  try{
    while(watchers.size){
      const resources=[...watchers.entries()]
      const chunks=[]
      for(let offset=0;offset<resources.length;offset+=128)chunks.push(resources.slice(offset,offset+128))
      await Promise.all(chunks.map(async(chunk,index)=>{
        if(!readers[index]){
          const client=(await runtimeRedis('events')).duplicate();client.on('error',()=>{});await client.connect();readers[index]=client
        }
        const prefix=`${runtimeNamespace()}:ev:`
        const streams=chunk.map(([id,item])=>({key:prefix+id,id:item.position}))
        const result=await readers[index]!.xRead(streams,{BLOCK:1000,COUNT:100}) as unknown as {name:string,messages:{id:string}[]}[] | null
        for(const batch of result || []){
          const item=watchers.get(batch.name.slice(prefix.length))
          if(item){for(const message of batch.messages)item.position=message.id;item.listeners.forEach(wake=>wake())}
        }
      }))
      while(readers.length>chunks.length){try{readers.pop()?.destroy()}catch{}}
    }
  }catch{watchers.forEach(item=>item.listeners.forEach(wake=>wake()))}
  finally{
    readers.forEach(reader=>{try{reader.destroy()}catch{}});watching=false
    if(watchers.size)setTimeout(()=>{if(!watching && watchers.size){watching=true;void pumpNotifications()}},1000)
  }
}

export async function authorizeRun(event:HTTPEvent,id:string):Promise<RuntimeRun> {
  if(!multiInstanceEnabled() || !/^(?:run|research)-[a-zA-Z0-9-]{1,100}$/.test(id)) throw new HTTPError({statusCode:404})
  const scope=await readRuntimeSession(event,id)
  const run=scope as RuntimeRun
  if(run.kind==='chat') {
    // Preserve the special source gate on Research-derived transcripts and
    // their branches. Ordinary chats use the fresh joined ownership check.
    if(scope.parent_chat_id || run.chat_id!.startsWith('research-'))await requireOwnedChat(event,run.chat_id!,'viewer')
  }
  else {
    const response=await fetchResearchBackend(scope.identity_id,`jobs/${id}`)
    if(!response.ok) throw new HTTPError({statusCode:response.status,statusMessage:'research_access_denied'})
    await response.body?.cancel()
  }
  return run
}

export function runCursor(run:RuntimeRun,seq=Number(run.last_seq)) { return `v1:${run.kind==='chat'?'chat_run':'research_job'}:${run.id}:1:${seq}` }

export function parseRunCursor(run:RuntimeRun,value:unknown) {
  if(value===undefined || value==='') return 0
  if(typeof value!=='string') throw new HTTPError({statusCode:400,statusMessage:'invalid_event_cursor'})
  const prefix=runCursor(run,0).slice(0,-1)
  const suffix=value.startsWith(prefix)?value.slice(prefix.length):''
  const seq=Number(suffix)
  if(!/^\d+$/.test(suffix) || !Number.isSafeInteger(seq) || seq>Number(run.last_seq)) throw new HTTPError({statusCode:400,statusMessage:'invalid_event_cursor'})
  return seq
}

export function publicRun(run:RuntimeRun) {
  return {id:run.id,kind:run.kind,status:run.state,cursor:runCursor(run),last_seq:Number(run.last_seq),result_url:`/api/chat-runs/${run.id}/result`}
}

const connectionScript=`local t=redis.call('TIME'); local now=tonumber(t[1]); for _,k in ipairs(KEYS) do redis.call('ZREMRANGEBYSCORE',k,'-inf',now) end;
if ARGV[4]=='release' then for _,k in ipairs(KEYS) do redis.call('ZREM',k,ARGV[1]) end; return 1 end;
if ARGV[4]=='renew' then for _,k in ipairs(KEYS) do if not redis.call('ZSCORE',k,ARGV[1]) then return 0 end end
else for i,k in ipairs(KEYS) do if redis.call('ZCARD',k)>=tonumber(ARGV[i+1]) then return 0 end end end;
for _,k in ipairs(KEYS) do redis.call('ZADD',k,now+45,ARGV[1]); redis.call('EXPIRE',k,60) end; return 1`

export function safeRuntimePayload(payload:Record<string,unknown>) {
  const allowed=new Set(['status','stage','attempt','error_code'])
  if(Object.keys(payload).some(key=>!allowed.has(key)))throw new Error('unsafe_runtime_event')
  if(payload.status && !['queued','running','created','planning','ready','researching','synthesizing','awaiting_approval','completed','failed','cancelled'].includes(String(payload.status)))throw new Error('unsafe_runtime_status')
  if(payload.stage && !['created','queued','running','preparing','retrieving','generating','verifying','persisting','planning','awaiting_approval','ready','researching','synthesizing','parallel_exploration','coordinator_synthesis','review_report','repair_report','coordinator_check','publish_report','completed','failed','cancelled'].includes(String(payload.stage)))throw new Error('unsafe_runtime_stage')
  if(payload.attempt!==undefined && (!Number.isSafeInteger(payload.attempt)||Number(payload.attempt)<1||Number(payload.attempt)>100))throw new Error('unsafe_runtime_attempt')
  if(payload.error_code && !['execution_failed','attempts_exhausted','queue_timeout'].includes(String(payload.error_code)))throw new Error('unsafe_runtime_error')
  return payload
}

export async function runtimeEventResponse(event:HTTPEvent,id:string) {
  let run=await authorizeRun(event,id)
  const query=getQuery(event).after
  const header=event.req.headers.get('Last-Event-ID') || undefined
  if(query && header && query!==header) throw new HTTPError({statusCode:400,statusMessage:'conflicting_event_cursor'})
  let cursor=parseRunCursor(run,header || query)
  const db=runtimePool()
  const first=await db.query('SELECT min(seq) AS first FROM runtime_events WHERE run_id=$1',[id])
  if((first.rows[0].first && Number(first.rows[0].first)>cursor+1) || (!first.rows[0].first && Number(run.last_seq)>cursor)) throw new HTTPError({statusCode:409,statusMessage:'event_cursor_expired'})
  await runtimeRedis('events')
  const redis=await runtimeRedis('quota')
  const connectionId=randomUUID()
  const prefix=`${runtimeNamespace()}:quota:{subscriptions}`
  const keys=[`${prefix}:user:${run.actor_id}`,`${prefix}:global`]
  const lease=async(action:string)=>redis.eval(connectionScript,{keys,arguments:[connectionId,String(Number(process.env.USER_MAX_SUBSCRIPTIONS || 2)),String(Number(process.env.GLOBAL_MAX_SUBSCRIPTIONS || 12000)),action]})
  if(await lease('acquire')!==1) throw new HTTPError({statusCode:429,statusMessage:'subscription_capacity_exhausted',headers:{'Retry-After':'5'}})
  let closed=false
  let wake=()=>{}
  let wakeGeneration=0
  let unsubscribe=()=>{}
  const cleanup=()=>{ if(closed)return; closed=true; wake(); unsubscribe(); void lease('release').catch(()=>{}) }
  event.req.signal.addEventListener('abort',cleanup,{once:true})
  const stream=new ReadableStream<Uint8Array>({
    async start(controller) {
      try {
        unsubscribe=await watchRun(id,()=>{wakeGeneration++;wake()})
        let heartbeat=Date.now()
        while(!closed) {
          const beforeWake=wakeGeneration
          const result=await db.query('SELECT * FROM runtime_events WHERE run_id=$1 AND seq>$2 ORDER BY seq LIMIT 100',[id,cursor])
          if(result.rows.length || Date.now()-heartbeat>=15000)run=await authorizeRun(event,id)
          for(const item of result.rows) {
            if(closed) break
            const sequence=Number(item.seq)
            if(sequence!==cursor+1) { controller.enqueue(encode.encode('event: snapshot.required\ndata: {}\n\n')); cleanup(); break }
            if(!/^run\.(queued|started|stage_changed|retry_scheduled|completed|failed|cancelled|result_available)$/.test(item.event_type))throw new Error('unsafe_runtime_event_type')
            const payload={schema_version:1,event_id:item.event_id,resource_id:id,seq:sequence,type:item.event_type,payload:safeRuntimePayload(JSON.parse(item.payload_json))}
            controller.enqueue(encode.encode(`id: ${runCursor(run,sequence)}\nevent: ${item.event_type}\ndata: ${JSON.stringify(payload)}\n\n`))
            cursor=sequence
          }
          if(closed || (terminal.has(run.state) && cursor>=Number(run.last_seq))) break
          if(!result.rows.length && Number(run.last_seq)>cursor){controller.enqueue(encode.encode('event: snapshot.required\ndata: {}\n\n'));break}
          if(Date.now()-heartbeat>=15000) {
            if(await lease('renew')!==1) throw new Error('subscription_lease_lost')
            controller.enqueue(encode.encode(': heartbeat\n\n')); heartbeat=Date.now()
          }
          if(result.rows.length===100) continue
          if((controller.desiredSize ?? 0)<-100) throw new Error('slow_subscription')
          await new Promise<void>(resolve=>{ const timer=setTimeout(resolve,5000); wake=()=>{clearTimeout(timer);resolve()};if(wakeGeneration!==beforeWake)wake() })
        }
      } catch(error) {
        // Never log the query, bound body, cookie, source or arbitrary message.
        const failure=error as {statusCode?:number,code?:string}
        logger.warn({component:'runtime_subscription',statusCode:failure.statusCode,
          databaseCode:/^[0-9A-Z]{5}$/.test(failure.code || '')?failure.code:undefined},'runtime subscription interrupted')
        if(!closed) controller.enqueue(encode.encode('event: connection.error\ndata: {"code":"subscription_interrupted"}\n\n'))
      } finally { cleanup(); try{controller.close()}catch{} }
    },
    cancel:cleanup,
  })
  return new Response(stream,{headers:{'Content-Type':'text/event-stream','Cache-Control':'private, no-store','X-Accel-Buffering':'no'}})
}
