import { defineHandler } from 'nitro'
import { getRouterParam } from 'nitro/h3'
import { publicChatRequestLanguage } from '../../../../../../shared/utils/queryLanguage'
import { requireOwnedChat } from '../../../../../utils/chatAccess'
import { runtimePool,multiInstanceEnabled } from '../../../../../utils/sharedRuntime'
export default defineHandler(async event=>{
  if(!multiInstanceEnabled())return {run_id:null}
  const {actor,chat}=await requireOwnedChat(event,getRouterParam(event,'id') || '','viewer')
  const {rows}=await runtimePool().query<{id:string,request_json:string}>(
    "SELECT id,request_json FROM runtime_runs WHERE chat_id=$1 AND actor_id=$2 AND kind='chat' AND state IN ('queued','running') ORDER BY created_at DESC LIMIT 1",
    [chat.id,actor.userId],
  )
  const run=rows[0]
  return run ? {run_id:run.id,response_language:publicChatRequestLanguage(run.request_json)} : {run_id:null}
})
