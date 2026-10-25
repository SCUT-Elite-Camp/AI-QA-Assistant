import { defineHandler, HTTPError } from 'nitro'
import { getRouterParam } from 'nitro/h3'
import { authorizeRun } from '../../../../utils/runtimeEvents'
import { useDrizzle,tables,eq,and } from '../../../../utils/drizzle'
import { assertMessageSources } from '../../../../utils/sourceAccess'
export default defineHandler(async event=>{
  const run=await authorizeRun(event,getRouterParam(event,'id') || '')
  if(run.kind!=='chat') throw new HTTPError({statusCode:404})
  if(run.state!=='completed') throw new HTTPError({statusCode:409,statusMessage:'result_not_ready'})
  const stored=run.result_json?JSON.parse(run.result_json):{}
  if(!stored.message_id)return {status:stored.status || 'no_relevant_context',message:null}
  const message=await useDrizzle().query.messages.findFirst({where:and(eq(tables.messages.chatId,run.chat_id!),eq(tables.messages.id,stored.message_id))})
  if(!message)throw new HTTPError({statusCode:409,statusMessage:'result_unavailable'})
  await assertMessageSources(run.actor_id,message)
  return {status:'completed',message:{id:message.id,role:message.role,parts:message.parts}}
})
