import { defineHandler, HTTPError } from 'nitro'
import { H3Event } from 'nitro/h3'
import { randomUUID } from 'node:crypto'
import { runtimePool } from '../../../../utils/sharedRuntime'
import { requireRuntimeInternal } from '../../../../utils/runtimeInternalAuth'
import { runtimeExecution,assertRuntimeWrite } from '../../../../utils/runtimeExecution'
import { executeChatTurn } from '../../chats/[id].post'
import { useDrizzle,tables,eq } from '../../../../utils/drizzle'

export default defineHandler(async event=>{
  requireRuntimeInternal(event)
  const runId=event.req.headers.get('X-Execution-ID') || ''
  const fence=Number(event.req.headers.get('X-Execution-Fence'))
  const token=event.req.headers.get('X-Execution-Token') || ''
  const {rows}=await runtimePool().query("SELECT * FROM runtime_runs WHERE id=$1 AND fence=$2 AND owner_token=$3 AND kind='chat' AND state='running' AND lease_until>extract(epoch from clock_timestamp())",[runId,fence,token])
  const run=rows[0]
  if(!run)throw new HTTPError({statusCode:409,statusMessage:'execution_lease_lost'})
  return runtimeExecution.run({runId,fence,token,actorId:run.actor_id},async()=>{
    await assertRuntimeWrite(useDrizzle())
    const csrf=randomUUID()
    const request=new Request(`http://runtime.invalid/api/chats/${encodeURIComponent(run.chat_id)}`,{
      method:'POST',headers:{'Content-Type':'application/json','Cookie':`csrf-token=${csrf}`,'X-CSRF-Token':csrf},body:run.request_json,
    })
    const executionEvent=new H3Event(request,{params:{id:run.chat_id}})
    const response=await executeChatTurn(executionEvent)
    const reader=response.body!.getReader()
    const decoder=new TextDecoder()
    let pending=''
    let status:string|undefined
    try{
      while(true){
        const chunk=await reader.read()
        if(chunk.done)break
        pending+=decoder.decode(chunk.value,{stream:true})
        let boundary:number
        while((boundary=pending.indexOf('\n\n'))>=0){
          const frame=pending.slice(0,boundary); pending=pending.slice(boundary+2)
          const data=frame.split('\n').filter(line=>line.startsWith('data:')).map(line=>line.slice(5).trim()).join('\n')
          if(data && data!=='[DONE]'){
            const item=JSON.parse(data)
            if(item.type==='data-answer-status') status=item.data?.status
          }
        }
        if(pending.length>262144)throw new Error('invalid_internal_stream')
      }
    }finally{await reader.cancel().catch(()=>{})}
    await assertRuntimeWrite(useDrizzle())
    const stored=JSON.parse(run.request_json)
    const messageId=`${stored.messages.at(-1).id}:assistant`
    const message=await useDrizzle().query.messages.findFirst({where:eq(tables.messages.id,messageId)})
    if(message)return {message_id:messageId,status:'completed'}
    if(status==='no_relevant_context')return {status}
    throw new HTTPError({statusCode:502,statusMessage:'chat_execution_failed'})
  })
})
