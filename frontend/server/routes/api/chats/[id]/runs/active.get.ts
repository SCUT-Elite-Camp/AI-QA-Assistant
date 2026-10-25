import { defineHandler } from 'nitro'
import { getRouterParam } from 'nitro/h3'
import { requireOwnedChat } from '../../../../../utils/chatAccess'
import { runtimePool,multiInstanceEnabled } from '../../../../../utils/sharedRuntime'
export default defineHandler(async event=>{
  if(!multiInstanceEnabled())return {run_id:null}
  const {actor,chat}=await requireOwnedChat(event,getRouterParam(event,'id') || '','viewer')
  const {rows}=await runtimePool().query("SELECT id FROM runtime_runs WHERE chat_id=$1 AND actor_id=$2 AND state IN ('queued','running') ORDER BY created_at DESC LIMIT 1",[chat.id,actor.userId])
  return {run_id:rows[0]?.id || null}
})
