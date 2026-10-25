import { createClient } from 'redis'
import { createHash,createHmac,timingSafeEqual } from 'node:crypto'

type Environment=Record<string,string|undefined>
type Client=ReturnType<typeof createClient>
let client:Client|undefined
let pending:Promise<Client>|undefined
let connectionUrl=''
let retryAfter=0
const counters:Record<string,number>={}
const count=(outcome:string)=>{counters[outcome]=(counters[outcome] || 0)+1}
export const contentCacheMetrics=()=>({...counters})
export const cacheFlag=(name:string,env:Environment=process.env)=>['true','1','yes','on'].includes(env[name]?.trim().toLowerCase() || '')

export function cacheConfiguration(env:Environment=process.env){
  const url=env.REDIS_CACHE_URL || '',secret=env.CACHE_SIGNING_KEY || ''
  const namespace=env.RUNTIME_NAMESPACE || 'aiqa-development'
  const timeout=Number(env.CACHE_TIMEOUT_MS || 200),maximum=Number(env.CACHE_MAX_ENTRY_BYTES || 524288)
  let valid=false
  try{const parsed=new URL(url);valid=['redis:','rediss:'].includes(parsed.protocol) && Boolean(parsed.hostname)}catch{}
  if(!valid || secret.length<32 || !/^[a-zA-Z0-9_-]{1,80}$/.test(namespace) || !Number.isInteger(timeout) || timeout<20 || timeout>2000 || !Number.isInteger(maximum) || maximum<1024 || maximum>2097152)throw new Error('content_cache_configuration_invalid')
  return {url,secret,namespace,timeout,maximum}
}

export function contentCacheKey(kind:string,identity:unknown){
  return `${cacheConfiguration().namespace}:cache:v1:${kind}:`+createHash('sha256').update(JSON.stringify(identity)).digest('hex')
}

async function bounded<T>(operation:Promise<T>,milliseconds:number):Promise<T>{
  let timer:ReturnType<typeof setTimeout>|undefined
  try{return await Promise.race([operation,new Promise<never>((_,reject)=>{timer=setTimeout(()=>reject(new Error('cache_timeout')),milliseconds)})])}
  finally{clearTimeout(timer)}
}

async function connection(){
  const config=cacheConfiguration()
  if(Date.now()<retryAfter)throw new Error('cache_backoff')
  if(connectionUrl && connectionUrl!==config.url){await closeContentCache()}
  if(client?.isReady)return client
  if(!pending){
    connectionUrl=config.url
    const next=createClient({url:config.url,disableOfflineQueue:true,socket:{connectTimeout:config.timeout,reconnectStrategy:false}})
    client=next;next.on('error',()=>{})
    pending=next.connect().then(()=>next).catch(error=>{try{next.destroy()}catch{};pending=undefined;client=undefined;throw error})
  }
  return pending
}

export async function closeContentCache(){
  try{client?.destroy()}catch{}
  client=undefined;pending=undefined;connectionUrl='';retryAfter=0
}

function decode(key:string,encoded:string){
  const {maximum,secret}=cacheConfiguration()
  if(Buffer.byteLength(encoded)>maximum)throw new Error('cache_entry_too_large')
  const entry=JSON.parse(encoded)
  if(entry.v!==1 || typeof entry.data!=='string' || !/^[a-f0-9]{64}$/.test(entry.mac))throw new Error('cache_entry_invalid')
  const expected=createHmac('sha256',secret).update(key+'\n'+entry.data).digest()
  if(!timingSafeEqual(Buffer.from(entry.mac,'hex'),expected))throw new Error('cache_signature_invalid')
  return JSON.parse(entry.data)
}

export async function readContentCache<T>(kind:string,identities:unknown[]):Promise<(T|undefined)[]>{
  if(!identities.length)return []
  const keys=identities.map(identity=>contentCacheKey(kind,identity))
  try{
    const values=await bounded(connection().then(c=>c.mGet(keys)),cacheConfiguration().timeout)
    return values.map((value,index)=>{
      if(value===null){count(`${kind}:miss`);return undefined}
      try{const decoded=decode(keys[index]!,value);count(`${kind}:hit`);return decoded as T}
      catch{count(`${kind}:invalid`);return undefined}
    })
  }catch{
    count(`${kind}:error`);await closeContentCache();retryAfter=Date.now()+5000
    return identities.map(()=>undefined)
  }
}

export async function writeContentCache(kind:string,entries:{identity:unknown,value:unknown}[],ttl:number){
  if(!entries.length)return
  if(!Number.isInteger(ttl) || ttl<1 || ttl>86400)throw new Error('invalid_cache_ttl')
  try{
    await bounded(connection().then(async c=>{
      const {secret,maximum}=cacheConfiguration()
      const batch=c.multi()
      for(const entry of entries){
        const key=contentCacheKey(kind,entry.identity),data=JSON.stringify(entry.value)
        const encoded=JSON.stringify({v:1,data,mac:createHmac('sha256',secret).update(key+'\n'+data).digest('hex')})
        if(Buffer.byteLength(encoded)<=maximum)batch.set(key,encoded,{EX:ttl})
        else count(`${kind}:oversize`)
      }
      await batch.exec()
    }),cacheConfiguration().timeout)
  }catch{count(`${kind}:write_error`)}
}
