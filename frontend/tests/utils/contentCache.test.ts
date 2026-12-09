import { describe,it,expect,vi,beforeEach,afterEach } from 'vitest'
import { randomUUID } from 'node:crypto'

const fake=vi.hoisted(()=>({values:new Map<string,string>(),mGet:vi.fn(),denied:false,down:false}))
vi.mock('redis',()=>({createClient:()=>({isReady:true,on:vi.fn(),connect:async()=>{},destroy:vi.fn(),mGet:fake.mGet,
  multi:()=>{const writes:[string,string][]=[];return {set:(key:string,value:string)=>{writes.push([key,value])},exec:async()=>{if(fake.down)throw new Error('Unavailable');for(const [key,value] of writes)fake.values.set(key,value)}}}})}))
vi.mock('../../server/utils/sourceAccess',async original=>({...await original<object>(),
  assertSourceDependencies:vi.fn(async()=>{if(fake.denied)throw new Error('Source revoked')}),
  assertMessageSources:vi.fn(async()=>{if(fake.denied)throw new Error('Source revoked')}),
}))

import { closeContentCache,readContentCache,contentCacheKey,writeContentCache } from '../../server/utils/contentCache'
import { tables,useDrizzle } from '../../server/utils/drizzle'
import { appendMessage,createCurrentMessageHandoff } from '../../server/utils/messageLifecycle'
import { readTailMessages,getActiveSnapshot,writeSnapshot,archiveSnapshot,truncateHistoryAndInvalidateMemory } from '../../server/utils/memoryRepository'
import { buildPersistentMemoryContext } from '../../server/utils/persistentMemoryContext'

beforeEach(()=>{
  fake.values.clear();fake.denied=false;fake.down=false
  fake.mGet.mockImplementation(async(keys:string[])=>{if(fake.down)throw new Error('Unavailable');return keys.map(key=>fake.values.get(key) ?? null)})
  vi.stubEnv('MEMORY_CACHE_ENABLED','true');vi.stubEnv('REDIS_CACHE_URL','redis://cache.test.invalid:6379/0');vi.stubEnv('CACHE_SIGNING_KEY','test-only-key-at-least-32-characters-long')
})
afterEach(async()=>{vi.useRealTimers();await closeContentCache();vi.unstubAllEnvs();vi.restoreAllMocks()})

async function fixture(){
  const db=useDrizzle(),user='cache-'+randomUUID(),chat='cache-'+randomUUID()
  await db.insert(tables.chats).values({id:chat,userId:user,title:'Cache fixture'})
  const message=await appendMessage(db,{chatId:chat,id:randomUUID(),role:'user',parts:[{type:'text',text:'What is the retention period?'},{type:'data-evidence-provenance',data:{schema_version:'evidence.provenance.v1',complete:true,dependencies:[]}}]})
  return {db,user,chat,message,input:{actorUserId:user,chatId:chat,historyRevision:message.historyRevision,afterSequence:0,limit:24}}
}

describe('content cache with authoritative SQLite metadata',()=>{
  it('avoids repeat body SQL, loads only new messages and keeps owner checks live',async()=>{
    const {db,input,chat,user}=await fixture()
    const execute=vi.spyOn(db.$client,'execute')
    const bodies=()=>execute.mock.calls.filter(([statement])=>{const sql=typeof statement==='string'?statement:statement.sql;return /select/i.test(sql) && sql.includes('from "messages"') && sql.includes('"parts"')})
    const first=await readTailMessages(db,input)
    expect(bodies()).toHaveLength(1)
    expect(await readTailMessages(db,input)).toEqual(first)
    expect(bodies()).toHaveLength(1)
    const second=await appendMessage(db,{chatId:chat,id:randomUUID(),role:'assistant',parts:[{type:'text',text:'Seven years.'}]})
    const before=bodies().length
    expect(await readTailMessages(db,input)).toHaveLength(2)
    expect(bodies()).toHaveLength(before+1)
    const last=bodies().at(-1)![0] as {args:unknown[]}
    expect(last.args).toContain(second.id);expect(last.args).not.toContain(first[0]!.id)
    const reads=fake.mGet.mock.calls.length
    await expect(readTailMessages(db,{...input,actorUserId:user+'-other'})).rejects.toThrow('Chat not found')
    expect(fake.mGet).toHaveBeenCalledTimes(reads)
  })
  it('does not reuse archived snapshots or history from a changed revision',async()=>{
    const {db,input,message}=await fixture()
    await writeSnapshot(db,{...input,version:1,summary:'Earlier verified conversation.',coveredFromMessageId:message.id,coveredToMessageId:message.id,coveredFromSequence:1,coveredToSequence:1})
    expect((await getActiveSnapshot(db,input))?.summary).toBe('Earlier verified conversation.')
    await archiveSnapshot(db,{...input,version:1})
    expect(await getActiveSnapshot(db,input)).toBeUndefined()
    await readTailMessages(db,input)
    const changed=await truncateHistoryAndInvalidateMemory(db,{...input,messageId:message.id,type:'edit'})
    expect(await readTailMessages(db,{...input,historyRevision:changed.historyRevision})).toEqual([])
  })
  it('rechecks source permissions on warm contexts and falls back when Redis fails',async()=>{
    const {db,input,chat,user}=await fixture()
    const current=await appendMessage(db,{chatId:chat,id:randomUUID(),role:'user',parts:[{type:'text',text:'Does that include archived records?'}]})
    const handoff=createCurrentMessageHandoff(user,current)
    expect((await buildPersistentMemoryContext(db,handoff)).tail).toHaveLength(1)
    fake.denied=true
    expect((await buildPersistentMemoryContext(db,handoff)).tail).toHaveLength(0)
    fake.down=true
    expect(await readTailMessages(db,input)).toHaveLength(2)
  })
  it.each(['true', 'false'])('retains the latest verified candidates after a snapshot (cache=%s)', async enabled => {
    vi.stubEnv('MEMORY_CACHE_ENABLED', enabled)
    const { db, input, chat, user, message } = await fixture()
    const messages = [message]
    for (let sequence = 2; sequence <= 35; sequence++) {
      messages.push(await appendMessage(db, {
        chatId: chat, id: randomUUID(), role: sequence % 2 ? 'user' : 'assistant',
        parts: [{ type: 'text', text: `Message ${sequence}` }],
      }))
    }
    await writeSnapshot(db, {
      ...input, version: 1, summary: 'Earlier verified conversation.',
      coveredFromMessageId: message.id, coveredToMessageId: messages[24]!.id,
      coveredFromSequence: 1, coveredToSequence: 25,
      evidenceProvenance: { schema_version: 'evidence.provenance.v1', complete: true, dependencies: [] },
    })
    const handoff = createCurrentMessageHandoff(user, messages[34]!)
    const context = await buildPersistentMemoryContext(db, handoff)
    expect(context.snapshot?.covered_to_sequence).toBe(25)
    expect(context.tail.map(item => item.sequence)).toEqual([26, 27, 28, 29, 30, 31, 32, 33, 34])
  })
  it('rejects altered entries and signatures copied to another resource',async()=>{
    const identity={user:'alice',chat:'one'}
    await writeContentCache('memory',[{identity,value:{text:'Original'}}],60)
    const key=contentCacheKey('memory',identity),encoded=fake.values.get(key)!
    fake.values.set(key,encoded.replace('Original','Injected'))
    expect(await readContentCache('memory',[identity])).toEqual([undefined])
    const other={user:'bob',chat:'two'}
    fake.values.set(contentCacheKey('memory',other),encoded)
    expect(await readContentCache('memory',[other])).toEqual([undefined])
    expect(key).not.toContain('alice')
  })
  it('bounds a Redis command that never resolves',async()=>{
    fake.mGet.mockImplementation(()=>new Promise(()=>{}))
    vi.useFakeTimers()
    const pending=readContentCache('memory',[{actor:'alice',chat:'one'}])
    await vi.advanceTimersByTimeAsync(201)
    expect(await pending).toEqual([undefined])
  })
})
