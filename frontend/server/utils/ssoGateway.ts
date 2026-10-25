import { createHmac,timingSafeEqual } from 'node:crypto'
import { HTTPError } from 'nitro'
import type { HTTPEvent } from 'nitro/h3'
import { runtimeRedis,runtimeNamespace,multiInstanceEnabled } from './sharedRuntime'
import { isLocalDevelopmentRequest } from './developmentAccess'

export function canonicalIdentity(value:unknown):string {
  if(Array.isArray(value))return `[${value.map(canonicalIdentity).join(',')}]`
  if(value && typeof value==='object')return `{${Object.entries(value).sort(([a],[b])=>a.localeCompare(b)).map(([key,item])=>`${JSON.stringify(key)}:${canonicalIdentity(item)}`).join(',')}}`
  return JSON.stringify(value) ?? 'null'
}

export async function verifySsoGateway(event:HTTPEvent,body:unknown) {
  const secret=process.env.SSO_GATEWAY_SECRET || ''
  if(!secret && !multiInstanceEnabled() && isLocalDevelopmentRequest(event))return
  if(secret.length<32)throw new HTTPError({statusCode:503,statusMessage:'sso_gateway_not_configured'})
  const timestamp=event.req.headers.get('X-SSO-Timestamp') || ''
  const nonce=event.req.headers.get('X-SSO-Nonce') || ''
  const signature=event.req.headers.get('X-SSO-Signature') || ''
  if(!/^\d{10}$/.test(timestamp) || Math.abs(Date.now()/1000-Number(timestamp))>60 || !/^[a-zA-Z0-9_-]{20,100}$/.test(nonce) || !/^[a-f0-9]{64}$/.test(signature))throw new HTTPError({statusCode:401,statusMessage:'sso_gateway_proof_invalid'})
  const expected=createHmac('sha256',secret).update(`${timestamp}\n${nonce}\n${canonicalIdentity(body)}`).digest()
  if(!timingSafeEqual(Buffer.from(signature,'hex'),expected))throw new HTTPError({statusCode:401,statusMessage:'sso_gateway_proof_invalid'})
  const redis=await runtimeRedis('session')
  if(!await redis.set(`${runtimeNamespace()}:sso-nonce:${nonce}`,'1',{NX:true,EX:180}))throw new HTTPError({statusCode:401,statusMessage:'sso_gateway_proof_replayed'})
}
