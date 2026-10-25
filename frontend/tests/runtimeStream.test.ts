import { describe,it,expect,vi } from 'vitest'
import { readSseFrames,consumeRuntimeEvents } from '../src/utils/runtimeStream'

const response=(frames:string[])=>new Response(new ReadableStream({start(controller){for(const frame of frames)controller.enqueue(new TextEncoder().encode(frame));controller.close()}}))
const frame=(seq:number,type='run.stage_changed')=>`id: v1:chat_run:run-test:1:${seq}\nevent: ${type}\ndata: ${JSON.stringify({resource_id:'run-test',seq,type,payload:{status:type==='run.completed'?'completed':'running'}})}\n\n`

describe('resumable runtime events',()=>{
  it('parses CRLF and UTF-8 frames split across network chunks',async()=>{
    const input=response(['id: 1\r','\nevent: run.started\r\ndata: {"status":','"running"}\r\n\r','\n: heartbeat\r\n\r\n'])
    const result=[]
    for await(const item of readSseFrames(input.body!))result.push(item)
    expect(result).toEqual([{id:'1',event:'run.started',data:'{"status":"running"}'}])
  })
  it('deduplicates a replayed event and applies the terminal event once',async()=>{
    const applied:number[]=[]
    const fetcher=vi.fn(async()=>response([frame(1),frame(1),frame(2,'run.completed')]))
    await consumeRuntimeEvents({runId:'run-test',url:'/events',signal:new AbortController().signal,fetcher:fetcher as typeof fetch,onEvent:event=>{applied.push(event.seq)}})
    expect(applied).toEqual([1,2]);expect(fetcher).toHaveBeenCalledTimes(1)
  })
  it('does not reconnect on a current permission denial',async()=>{
    const fetcher=vi.fn(async()=>new Response(null,{status:403}))
    await expect(consumeRuntimeEvents({runId:'run-test',url:'/events',signal:new AbortController().signal,fetcher:fetcher as typeof fetch,onEvent:()=>{}})).rejects.toThrow('subscription_failed')
    expect(fetcher).toHaveBeenCalledTimes(1)
  })
  it('replaces an expired cursor through an authorized snapshot',async()=>{
    const fetcher=vi.fn().mockResolvedValueOnce(new Response(null,{status:409})).mockResolvedValueOnce(Response.json({status:'completed',cursor:'v1:chat_run:run-test:1:10'}))
    const reset=vi.fn()
    await consumeRuntimeEvents({runId:'run-test',url:'/events',signal:new AbortController().signal,fetcher:fetcher as typeof fetch,onEvent:()=>{},onReset:reset})
    expect(reset).toHaveBeenCalledWith({status:'completed',cursor:'v1:chat_run:run-test:1:10'})
  })
})
