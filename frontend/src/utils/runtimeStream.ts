export interface RuntimeEvent { type:string, seq:number, resource_id:string, payload:{status?:string,stage?:string,error_code?:string} }
export interface StreamFrame { id:string, event:string, data:string }

export async function* readSseFrames(body:ReadableStream<Uint8Array>,signal?:AbortSignal):AsyncGenerator<StreamFrame> {
  const reader=body.getReader()
  const decoder=new TextDecoder()
  let pending=''
  try{
    while(!signal?.aborted){
      const {done,value}=await reader.read()
      pending=(pending+decoder.decode(value,{stream:!done})).replace(/\r\n/g,'\n')
      let boundary:number
      while((boundary=pending.indexOf('\n\n'))>=0){
        const lines=pending.slice(0,boundary).split('\n');pending=pending.slice(boundary+2)
        const field=(name:string)=>lines.filter(line=>line.startsWith(name+':')).map(line=>line.slice(name.length+1).replace(/^ /,'')).join('\n')
        if(field('data'))yield {id:field('id'),event:field('event') || 'message',data:field('data')}
      }
      if(pending.length>262144)throw new Error('event_frame_too_large')
      if(done)break
    }
  }finally{await reader.cancel().catch(()=>{})}
}

export async function consumeRuntimeEvents(options:{
  runId:string, url:string, signal:AbortSignal, fetcher?:typeof fetch, storageKey?:string,
  onEvent:(event:RuntimeEvent)=>Promise<void>|void,
  onReset?:(snapshot:{status:string,cursor:string})=>Promise<void>|void,
  onReconnect?:(error:unknown)=>void,
}) {
  const fetcher=options.fetcher || fetch
  let cursor=''
  const key=options.storageKey || `aiqa-runtime:${options.runId}`
  try{cursor=sessionStorage.getItem(key) || ''}catch{}
  let failures=0
  while(!options.signal.aborted){
    try{
      const response=await fetcher(options.url,{signal:options.signal,credentials:'same-origin',headers:cursor?{'Last-Event-ID':cursor}:{}})
      if(response.status===409){
        const snapshotResponse=await fetcher(`/api/chat-runs/${encodeURIComponent(options.runId)}`,{signal:options.signal,credentials:'same-origin'})
        if(!snapshotResponse.ok)throw Object.assign(new Error('snapshot_unavailable'),{fatal:[400,401,403,404].includes(snapshotResponse.status)})
        const snapshot=await snapshotResponse.json()
        await options.onReset?.(snapshot)
        cursor=snapshot.cursor
        try{sessionStorage.setItem(key,cursor)}catch{}
        if(['completed','failed','cancelled','awaiting_approval'].includes(snapshot.status))return
        continue
      }
      if(!response.ok || !response.body)throw Object.assign(new Error('event_subscription_failed'),{fatal:[400,401,403,404].includes(response.status)})
      for await(const frame of readSseFrames(response.body,options.signal)){
        if(frame.event==='snapshot.required'){
          const refreshed=await fetcher(`/api/chat-runs/${encodeURIComponent(options.runId)}`,{signal:options.signal,credentials:'same-origin'})
          if(!refreshed.ok)throw Object.assign(new Error('snapshot_unavailable'),{fatal:[400,401,403,404].includes(refreshed.status)})
          const snapshot=await refreshed.json()
          await options.onReset?.(snapshot)
          cursor=snapshot.cursor
          try{sessionStorage.setItem(key,cursor)}catch{}
          if(['completed','failed','cancelled','awaiting_approval'].includes(snapshot.status))return
          break
        }
        if(frame.event==='connection.error')throw new Error('event_subscription_interrupted')
        const event=JSON.parse(frame.data) as RuntimeEvent
        if(event.resource_id!==options.runId || !frame.id || !Number.isSafeInteger(event.seq))throw Object.assign(new Error('invalid_runtime_event'),{fatal:true})
        const applied=cursor?Number(cursor.slice(cursor.lastIndexOf(':')+1)):0
        if(event.seq<=applied)continue
        if(event.seq!==applied+1){cursor='';throw new Error('event_sequence_gap')}
        // Persist only after application succeeds. Network reconnection never
        // submits another question or advances past a failed UI update.
        await options.onEvent(event)
        cursor=frame.id;failures=0
        try{sessionStorage.setItem(key,cursor)}catch{}
        if(['run.completed','run.failed','run.cancelled'].includes(event.type) || event.payload.status==='awaiting_approval')return
      }
      if(options.signal.aborted)return
      // A finished run may have no further events after the saved cursor.
      const snapshotResponse=await fetcher(`/api/chat-runs/${encodeURIComponent(options.runId)}`,{signal:options.signal,credentials:'same-origin'})
      if(snapshotResponse.ok){
        const snapshot=await snapshotResponse.json()
        if(['completed','failed','cancelled','awaiting_approval'].includes(snapshot.status)){await options.onReset?.(snapshot);return}
      }
      throw new Error('event_connection_closed')
    }catch(error){
      if(options.signal.aborted)return
      if((error as {fatal?:boolean}).fatal)throw error
      options.onReconnect?.(error)
      const delay=Math.min(30000,1000*2**Math.min(failures++,5))*(0.75+Math.random()*0.5)
      await new Promise<void>(resolve=>{
        const abort=()=>{clearTimeout(timer);resolve()}
        const timer=setTimeout(()=>{options.signal.removeEventListener('abort',abort);resolve()},delay)
        options.signal.addEventListener('abort',abort,{once:true})
      })
    }
  }
}
