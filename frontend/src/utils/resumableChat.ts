import { createUIMessageStream,createUIMessageStreamResponse } from 'ai'
import { publicChatRequestLanguage, publicNoRelevantContextMessageForLanguage, publicRuntimeFailureMessage } from '../../shared/utils/queryLanguage'
import { consumeRuntimeEvents } from './runtimeStream'

const activeRuns=new Map<string,string>()

class PublicRuntimeFailure extends Error {
  constructor(readonly publicMessage:string,readonly fatal=false){super(publicMessage)}
}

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
    const job=await accepted.json() as {run_id?:string|null,actor_scope?:string,chat_id?:string,temporary?:boolean,current_message_id?:string,response_language?:unknown}
    if(!job.run_id)return new Response(null,{status:204})
    const runId=job.run_id
    const activeChat=job.chat_id || chatId
    const language=job.response_language==='zh' || job.response_language==='en'
      ?job.response_language
      :publicChatRequestLanguage(init?.body)
    activeRuns.set(activeChat,runId)
    const signal=init?.signal || new AbortController().signal
    let delivered=false
    const stream=createUIMessageStream({
      onError:(error)=>error instanceof PublicRuntimeFailure
        ?error.publicMessage
        :publicRuntimeFailureMessage('failed',language),
      execute:async({writer})=>{
        if(job.temporary)writer.write({type:'data-temp-chat',data:{chatId:job.chat_id,messageIds:[]}})
        const finish=async(status:string)=>{
          if(delivered)return
          if(status!=='completed'){
            delivered=true
            writer.write({type:'data-answer-status',data:{status,persisted:false}})
            if(status==='failed')throw new PublicRuntimeFailure(publicRuntimeFailureMessage('failed',language),true)
            return
          }
          const result=await fetcher(`/api/chat-runs/${runId}/result`,{credentials:'same-origin',signal})
          if(!result.ok)throw new PublicRuntimeFailure(publicRuntimeFailureMessage('result_unavailable',language),[401,403,404,409].includes(result.status))
          const answer=await result.json()
          if(!answer.message){
            const answerStatus=answer.status || 'no_relevant_context'
            const statusId=answerStatus==='no_relevant_context'?`no-context:${runId}`:`status:${runId}`
            const delta=answerStatus==='no_relevant_context'
              ?publicNoRelevantContextMessageForLanguage(language)
              :publicRuntimeFailureMessage('unverified',language)
            writer.write({type:'start',messageId:statusId})
            if(job.temporary && job.current_message_id){
              writer.write({type:'data-temp-chat',data:{chatId:job.chat_id,messageIds:[job.current_message_id]}})
            }
            writer.write({type:'data-answer-status',data:{status:answerStatus,persisted:false}})
            writer.write({type:'text-start',id:statusId})
            writer.write({type:'text-delta',id:statusId,delta})
            writer.write({type:'text-end',id:statusId})
            delivered=true
            return
          }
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
