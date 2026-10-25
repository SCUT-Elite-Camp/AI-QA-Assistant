import { AsyncLocalStorage } from 'node:async_hooks'
import { HTTPError } from 'nitro'
import { sql } from 'drizzle-orm'
import { executeSharedSql } from './drizzle'
import { runtimePool } from './sharedRuntime'

export interface RuntimeExecution { runId: string, fence: number, token: string, actorId: string }
export const runtimeExecution = new AsyncLocalStorage<RuntimeExecution>()

export async function assertRuntimeWrite(db: unknown) {
  const current = runtimeExecution.getStore()
  if (!current) return
  const result = await executeSharedSql(db,sql`SELECT r.id FROM public.runtime_runs r JOIN public.chats c ON c.id=r.chat_id WHERE r.id=${current.runId}
    AND r.fence=${current.fence} AND r.owner_token=${current.token} AND r.actor_id=${current.actorId}
    AND r.state='running' AND r.lease_until>extract(epoch from clock_timestamp())
    AND c.history_revision=(r.request_json::jsonb->>'history_revision')::integer FOR SHARE OF r,c`)
  if (!(result as unknown as { rows: unknown[] }).rows.length) throw new HTTPError({ statusCode: 409, statusMessage: 'execution_lease_lost' })
}

export async function emitRuntimeStage(stage:'preparing'|'retrieving'|'generating'|'verifying'|'persisting') {
  const current=runtimeExecution.getStore()
  if(!current)return
  const db=await runtimePool().connect()
  try{
    await db.query('BEGIN')
    const row=await db.query("SELECT id FROM runtime_runs WHERE id=$1 AND fence=$2 AND owner_token=$3 AND state='running' AND lease_until>extract(epoch from clock_timestamp()) FOR UPDATE",[current.runId,current.fence,current.token])
    if(!row.rows.length)throw new Error('execution_lease_lost')
    await db.query("SELECT runtime_append_event($1,'run.stage_changed',$2)",[current.runId,JSON.stringify({stage,status:'running'})])
    await db.query('COMMIT')
  }catch(error){await db.query('ROLLBACK');throw error}finally{db.release()}
}
