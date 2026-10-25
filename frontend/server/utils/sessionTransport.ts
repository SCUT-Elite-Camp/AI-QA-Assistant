import { HTTPError } from 'nitro'
import { getRequestIP,type HTTPEvent } from 'nitro/h3'

export function getSessionCookieSecure(environment:Record<string,string|undefined>=process.env):boolean {
  const explicit=environment.SESSION_COOKIE_SECURE
  if(explicit!==undefined && !['true','false'].includes(explicit))throw new Error('Invalid SESSION_COOKIE_SECURE')
  return explicit===undefined?environment.NODE_ENV==='production':explicit==='true'
}

export function assertSessionTransport(event:HTTPEvent,secure=getSessionCookieSecure()) {
  if(secure || process.env.NODE_ENV==='test')return
  const host=new URL(event.req.url).hostname
  const ip=getRequestIP(event,{xForwardedFor:false})
  if(!['localhost','127.0.0.1','[::1]','::1'].includes(host) || !['127.0.0.1','::1','::ffff:127.0.0.1'].includes(ip || ''))throw new HTTPError({statusCode:503,statusMessage:'insecure_session_cookie_is_loopback_only'})
}
