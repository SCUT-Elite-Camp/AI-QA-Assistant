import { createHash, randomUUID } from 'node:crypto'
import { HTTPError } from 'nitro'
import type { HTTPEvent } from 'nitro/h3'
import { sql } from 'drizzle-orm'
import { publicMessageLanguage } from '../../shared/utils/queryLanguage'
import { prepareChatTurn } from '../routes/api/chats/[id].post'
import { persistCurrentUserMessage } from './messageLifecycle'
import { multiInstanceEnabled, runtimeNamespace, runtimeRedis } from './sharedRuntime'
import { executeSharedSql } from './drizzle'

const canonical = (value: unknown): string => {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`
  if (value && typeof value === 'object') return `{${Object.entries(value).sort(([a],[b]) => a.localeCompare(b)).map(([k,v])=>`${JSON.stringify(k)}:${canonical(v)}`).join(',')}}`
  return JSON.stringify(value) ?? 'null'
}
const rows = <T>(result: unknown) => (result as { rows: T[] }).rows
const rateScript = `local t=redis.call('TIME'); local now=tonumber(t[1])+tonumber(t[2])/1000000; local balances={};
for i,k in ipairs(KEYS) do local cap=tonumber(ARGV[(i-1)*2+1]); local refill=tonumber(ARGV[(i-1)*2+2]); local old=redis.call('HMGET',k,'tokens','time'); local n=math.min(cap,(tonumber(old[1]) or cap)+math.max(0,now-(tonumber(old[2]) or now))*refill); if n<1 then return 0 end; balances[i]=n-1 end;
for i,k in ipairs(KEYS) do redis.call('HSET',k,'tokens',balances[i],'time',now); redis.call('EXPIRE',k,120) end; return 1`

export async function admitSubmission(actorId: string) {
  const redis = await runtimeRedis('quota')
  const user = Number(process.env.USER_SUBMISSIONS_PER_MINUTE || 12)
  const global = Number(process.env.GLOBAL_SUBMISSIONS_PER_MINUTE || 120)
  if (![user,global].every(n=>Number.isSafeInteger(n)&&n>0)) throw new Error('invalid_submission_limit')
  const principal = createHash('sha256').update(actorId).digest('hex')
  const prefix = `${runtimeNamespace()}:quota:{admission}:submit`
  const allowed = await redis.eval(rateScript, { keys: [`${prefix}:user:${principal}`,`${prefix}:global`], arguments: [String(user),String(user/60),String(global),String(global/60)] })
  if (allowed !== 1) throw new HTTPError({ statusCode: 429, statusMessage: 'rate_limit_exceeded', headers: { 'Retry-After':'5' } })
}

export async function submitChatRun(event: HTTPEvent) {
  if (!multiInstanceEnabled()) throw new HTTPError({ statusCode: 404 })
  const { actor,chat,body,last,query,safeParts,db } = await prepareChatTurn(event)
  const requestKey = event.req.headers.get('Idempotency-Key') || last.id
  if (requestKey.length>200) throw new HTTPError({ statusCode:400,statusMessage:'invalid_idempotency_key' })
  const request = { ...body, messages:[{...last,parts:safeParts}] }
  const encoded = canonical(request)
  if(encoded.length>262144)throw new HTTPError({statusCode:413,statusMessage:'question_payload_too_large'})
  const fingerprint = createHash('sha256').update(encoded).digest('hex')
  const responseLanguage = publicMessageLanguage(query)
  return db.transaction(async tx => {
    await executeSharedSql(tx,sql`SELECT pg_advisory_xact_lock(hashtextextended('runtime-admission',0))`)
    const existing = rows<{id:string,request_hash:string}>(await executeSharedSql(tx,sql`SELECT id,request_hash FROM runtime_runs WHERE actor_id=${actor.userId} AND kind='chat' AND request_key=${requestKey}`))[0]
    if (existing) {
      if (existing.request_hash!==fingerprint) throw new HTTPError({statusCode:409,statusMessage:'idempotency_payload_conflict'})
      return { run_id:existing.id,events_url:`/api/chat-runs/${existing.id}/events`,actor_scope:createHash('sha256').update(actor.userId).digest('hex'),response_language:responseLanguage }
    }
    await admitSubmission(actor.userId)
    const pending = rows<{n:string}>(await executeSharedSql(tx,sql`SELECT count(*) AS n FROM runtime_runs WHERE kind='chat' AND state='queued'`))[0]
    if (Number(pending?.n)>=Number(process.env.CHAT_QUEUE_LIMIT || 100)) throw new HTTPError({statusCode:429,statusMessage:'task_queue_full',headers:{'Retry-After':'5'}})
    await executeSharedSql(tx,sql`SELECT id FROM chats WHERE id=${chat.id} FOR UPDATE`)
    const active = rows(await executeSharedSql(tx,sql`SELECT id FROM runtime_runs WHERE chat_id=${chat.id} AND state IN ('queued','running')`))
    if (active.length) throw new HTTPError({statusCode:409,statusMessage:'chat_run_already_active'})
    await persistCurrentUserMessage(tx as unknown as typeof db,{chatId:chat.id,id:last.id,parts:safeParts})
    const runId = `run-${randomUUID().replaceAll('-','')}`
    const now = Date.now()/1000
    const history = rows<{history_revision:number}>(await executeSharedSql(tx,sql`SELECT history_revision FROM chats WHERE id=${chat.id}`))[0]!
    const stored = canonical({...request,history_revision:history.history_revision})
    await executeSharedSql(tx,sql`INSERT INTO runtime_runs(id,kind,actor_id,chat_id,request_key,request_hash,request_json,created_at,updated_at)
      VALUES(${runId},'chat',${actor.userId},${chat.id},${requestKey},${fingerprint},${stored},${now},${now})`)
    await executeSharedSql(tx,sql`SELECT runtime_append_event(${runId},'run.queued','{"status":"queued"}')`)
    const commandId=randomUUID()
    const command=JSON.stringify({schema_version:1,command_id:commandId,run_id:runId,kind:'chat'})
    await executeSharedSql(tx,sql`INSERT INTO runtime_outbox(id,run_id,category,payload_json,created_at) VALUES(${commandId},${runId},'command',${command},${now})`)
    return {run_id:runId,events_url:`/api/chat-runs/${runId}/events`,actor_scope:createHash('sha256').update(actor.userId).digest('hex'),response_language:responseLanguage}
  }).catch(error=>{
    if(error instanceof HTTPError)throw error
    let cause:unknown=error
    for(let depth=0;depth<5 && cause;depth++){
      const detail=cause as {message?:string,cause?:unknown}
      if(['rate_limit_exceeded','task_queue_full','user_queue_full'].includes(detail.message || ''))throw new HTTPError({statusCode:429,statusMessage:detail.message,headers:{'Retry-After':'5'}})
      cause=detail.cause
    }
    // Drizzle query errors include bound message bodies. Do not expose/log
    // them through the default HTTP error renderer.
    throw new HTTPError({statusCode:503,statusMessage:'shared_runtime_unavailable'})
  })
}
