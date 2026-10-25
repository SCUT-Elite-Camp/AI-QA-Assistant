import { createUIMessageStream,createUIMessageStreamResponse } from 'ai'
import { consumeRuntimeEvents } from './runtimeStream'

const activeRuns=new Map<string,string>()

export function createResumableChatFetch(enabled:boolean,fetcher:typeof fetch=fetch):typeof fetch {
  return async(input,init)=>{
    if(!enabled)return fetcher(input,init)
    const url=new URL(typeof input==='string'?input:input instanceof URL?input.href:input.url,window.location.origin)
    const chatId=url.pathname.match(/^\/api\/chats\/([^/]+)/)?.[1]
    if(!chatId)return fetcher(input,init)
    const accepted=await fetcher(input,init)
    if(accepted.status===204)return accepted
    if(!accepted.ok)return accepted
    if(!accepted.headers.get('content-type')?.includes('application/json'))return accepted
    const job=await accepted.json() as {run_id?:string|null,actor_scope?:string,chat_id?:string,temporary?:boolean,current_message_id?:string}
    if(!job.run_id)return new Response(null,{status:204})
    const runId=job.run_id
    const activeChat=job.chat_id || chatId
    activeRuns.set(activeChat,runId)
    const signal=init?.signal || new AbortController().signal
    let delivered=false
    const stream=createUIMessageStream({
      execute:async({writer})=>{
        if(job.temporary)writer.write({type:'data-temp-chat',data:{chatId:job.chat_id,messageIds:[]}})
        const finish=async(status:string)=>{
          if(delivered)return
          if(status!=='completed'){
            delivered=true
            writer.write({type:'data-answer-status',data:{status,persisted:false}})
            if(status==='failed')throw new Error('The question could not be completed. Open the saved task to review its status.')
            return
          }
          const result=await fetcher(`/api/chat-runs/${runId}/result`,{credentials:'same-origin',signal})
          if(!result.ok)throw Object.assign(new Error('The result is unavailable or its sources are no longer accessible.'),{fatal:[401,403,404,409].includes(result.status)})
          const answer=await result.json()
          if(!answer.message){writer.write({type:'data-answer-status',data:{status:answer.status,persisted:false}});delivered=true;return}
          const message=answer.message
          writer.write({type:'start',messageId:message.id})
          if(job.temporary)writer.write({type:'data-temp-chat',data:{chatId:job.chat_id,messageIds:[job.current_message_id,message.id]}})
          for(const part of message.parts || []){
            if(part.type==='text'){
              writer.write({type:'text-start',id:message.id})
              writer.write({type:'text-delta',id:message.id,delta:part.text})
              writer.write({type:'text-end',id:message.id})
            }else if(part.type==='tool-rag_search'){
              writer.write({type:'tool-input-available',toolCallId:message.id,toolName:'rag_search',input:part.input})
              writer.write({type:'tool-output-available',toolCallId:message.id,output:part.output})
            }else if(part.type?.startsWith('data-'))writer.write(part)
          }
          delivered=true
        }
        try{
          await consumeRuntimeEvents({runId,url:`/api/chat-runs/${runId}/events`,signal,fetcher,
            storageKey:`aiqa-runtime:${job.actor_scope || ''}:${runId}`,
            onEvent:async event=>{
              writer.write({type:'data-run-progress',transient:true,data:event.payload})
              if(['completed','failed','cancelled'].includes(event.payload.status || ''))await finish(event.payload.status!)
            },onReset:async snapshot=>{if(['completed','failed','cancelled'].includes(snapshot.status))await finish(snapshot.status)},
          })
        }finally{if(!signal.aborted)activeRuns.delete(activeChat)}
      },
    })
    return createUIMessageStreamResponse({stream})
  }
}

export async function cancelActiveRuntimeChat(chatId:string,headers:Record<string,string>) {
  const runId=activeRuns.get(chatId)
  if(!runId)return
  const response=await fetch(`/api/chat-runs/${runId}/cancel`,{method:'POST',headers,credentials:'same-origin'})
  if(!response.ok)throw new Error('The cancellation request could not be confirmed.')
  activeRuns.delete(chatId)
}
