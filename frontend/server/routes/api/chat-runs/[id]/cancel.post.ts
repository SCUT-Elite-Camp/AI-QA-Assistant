import { defineHandler, HTTPError } from 'nitro'
import { getRouterParam } from 'nitro/h3'
import { authorizeRun,publicRun } from '../../../../utils/runtimeEvents'
import { runtimePool } from '../../../../utils/sharedRuntime'
import { requireCsrf } from '../../../../utils/attachmentAuth'
import { requireOwnedChat } from '../../../../utils/chatAccess'
export default defineHandler(async event=>{
  requireCsrf(event)
  const run=await authorizeRun(event,getRouterParam(event,'id') || '')
  if(run.kind!=='chat') throw new HTTPError({statusCode:404})
  await requireOwnedChat(event,run.chat_id!,'editor')
  const client=await runtimePool().connect()
  try{
    await client.query('BEGIN')
    const result=await client.query("UPDATE runtime_runs SET state='cancelled',fence=fence+1,owner_token=NULL,lease_until=NULL,updated_at=extract(epoch from clock_timestamp()) WHERE id=$1 AND state IN ('queued','running') RETURNING id",[run.id])
    if(result.rows.length) await client.query("SELECT runtime_append_event($1,'run.cancelled','{\"status\":\"cancelled\"}')",[run.id])
    await client.query('COMMIT')
  }catch(error){await client.query('ROLLBACK');throw error}finally{client.release()}
  return publicRun(await authorizeRun(event,run.id))
})
