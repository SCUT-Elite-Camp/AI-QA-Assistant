import { createHash, randomBytes } from 'node:crypto'
import { HTTPError } from 'nitro'
import { getCookie, setCookie, deleteCookie, type HTTPEvent } from 'nitro/h3'
import { runtimeNamespace, runtimePool, runtimeRedis } from './sharedRuntime'
import type { UserSession } from './session'
import { assertSessionTransport } from './sessionTransport'

const COOKIE = 'qa_session_v2'
const digest = (value: string) => createHash('sha256').update(value).digest('hex')
const invalid = () => new HTTPError({ statusCode: 401, statusMessage: 'login_required' })
const unavailable = () => new HTTPError({ statusCode: 503, statusMessage: 'session_store_unavailable' })
export function currentSessionRecord(record:{userId?:unknown,expiresAt?:unknown,idleUntil?:unknown},userId:string,disabled:boolean,expiresAt:unknown) {
  const now=Math.floor(Date.now()/1000)
  return !disabled && Number.isSafeInteger(record.expiresAt) && Number.isSafeInteger(record.idleUntil)
    && Number(expiresAt)>=Number(record.expiresAt) && Number(expiresAt)>now && Number(record.expiresAt)>now
    && Number(record.idleUntil)>now && Number(record.idleUntil)<=Number(record.expiresAt) && record.userId===userId
}
const limits = () => {
  const idle = Number(process.env.SESSION_IDLE_SECONDS || 1800)
  const absolute = Number(process.env.SESSION_ABSOLUTE_SECONDS || 28800)
  if (![idle, absolute].every(n => Number.isSafeInteger(n) && n > 0) || idle > absolute) throw unavailable()
  return { idle, absolute }
}

export async function useRedisSession(event: HTTPEvent, secure: boolean) {
  const redis = await runtimeRedis('session')
  const db = runtimePool()
  let token = getCookie(event, COOKIE)
  let hash: string | undefined
  let data: UserSession = {} as UserSession
  const key = (value: string) => `${runtimeNamespace()}:session:${value}`
  if (token) {
    if (!/^[a-f0-9]{64}$/.test(token)) throw invalid()
    hash = digest(token)
    try {
      const encoded = await redis.get(key(hash))
      if (!encoded) throw invalid()
      const record = JSON.parse(encoded)
      const { rows } = await db.query(`SELECT u.id,u.name,u.avatar,u.username,u.role,u.disabled,s.expires_at
        FROM auth_sessions s JOIN users u ON u.id=s.user_id
        WHERE s.session_hash=$1 AND s.revoked_at IS NULL AND s.auth_epoch=u.auth_epoch`, [hash])
      const user = rows[0]
      const now = Math.floor(Date.now() / 1000)
      if (!user || !currentSessionRecord(record,user.id,user.disabled,user.expires_at)) throw invalid()
      // Identity and role are read now, never authorized from the Redis copy.
      data = { user: { id: user.id, name: user.name, avatar: user.avatar, username: user.username, role: user.role, disabled: user.disabled } } as UserSession
      const csrfCookie=getCookie(event,'csrf-token')
      if(['POST','PUT','PATCH'].includes(event.req.method) && csrfCookie && event.req.headers.get('X-CSRF-Token')===csrfCookie){
        // CAS on an existing key only: a delayed request cannot recreate a
        // logged-out session. Heartbeats, GETs and reconnects do not touch idle.
        const idle=limits().idle
        const touched=await redis.eval(`local raw=redis.call('GET',KEYS[1]);if not raw then return 0 end;local r=cjson.decode(raw);if r.userId~=ARGV[1] or r.expiresAt<=tonumber(ARGV[2]) or r.idleUntil<=tonumber(ARGV[2]) then return 0 end;r.idleUntil=math.min(r.expiresAt,tonumber(ARGV[2])+tonumber(ARGV[3]));redis.call('SET',KEYS[1],cjson.encode(r),'EX',r.idleUntil-tonumber(ARGV[2]));return 1`,{keys:[key(hash)],arguments:[user.id,String(now),String(idle)]})
        if(touched!==1)throw invalid()
      }
    } catch (error) {
      if (error instanceof HTTPError && error.statusCode === 401) {
        data={} as UserSession
        deleteCookie(event as Parameters<typeof deleteCookie>[0],COOKIE,{path:'/'})
      } else throw unavailable()
    }
  }
  return {
    get id() { return data.user ? hash : undefined },
    get data() { return data },
    async update(next: Partial<UserSession>) {
      if (!next.user?.id) throw invalid()
      const { idle, absolute } = limits()
      const now = Math.floor(Date.now() / 1000)
      const nextToken = randomBytes(32).toString('hex')
      const nextHash = digest(nextToken)
      try {
        const { rows } = await db.query('SELECT id,auth_epoch FROM users WHERE id=$1 AND disabled=false', [next.user.id])
        if (!rows[0]) throw invalid()
        if (hash) {
          await db.query('UPDATE auth_sessions SET revoked_at=$2 WHERE session_hash=$1', [hash, now])
          await redis.del(key(hash))
        }
        await db.query('INSERT INTO auth_sessions(session_hash,user_id,auth_epoch,expires_at) VALUES($1,$2,$3,$4)', [nextHash, rows[0].id, rows[0].auth_epoch, now + absolute])
        await redis.set(key(nextHash), JSON.stringify({ userId: next.user.id, expiresAt: now + absolute, idleUntil: now + idle }), { EX: idle })
        hash = nextHash; token = nextToken; data = next as UserSession
        setCookie(event as Parameters<typeof setCookie>[0], COOKIE, token, { httpOnly: true, secure, sameSite: 'lax', path: '/', maxAge: absolute })
      } catch (error) {
        if (error instanceof HTTPError && error.statusCode === 401) throw error
        throw unavailable()
      }
      return data
    },
    async clear() {
      try {
        if (hash) {
          await db.query('UPDATE auth_sessions SET revoked_at=$2 WHERE session_hash=$1', [hash, Math.floor(Date.now() / 1000)])
          await redis.del(key(hash))
        }
        data = {} as UserSession
        deleteCookie(event as Parameters<typeof deleteCookie>[0], COOKIE, { path: '/' })
      } catch { throw unavailable() }
    },
  }
}

/** One fresh local authorization read per event batch/heartbeat. This joins
 * session revocation, enabled identity and resource membership; it is not a
 * cached grant. Research still performs its separate native source gate.
 */
export async function readRuntimeSession(event:HTTPEvent,runId:string) {
  assertSessionTransport(event)
  const token=getCookie(event,COOKIE)
  if(!token || !/^[a-f0-9]{64}$/.test(token))throw invalid()
  try{
    const hash=digest(token)
    const redis=await runtimeRedis('session')
    const encoded=await redis.get(`${runtimeNamespace()}:session:${hash}`)
    if(!encoded)throw invalid()
    const {rows}=await runtimePool().query(`SELECT
      u.id AS identity_id,u.disabled AS identity_disabled,s.expires_at AS session_expires,
      r.id,r.kind,r.actor_id,r.chat_id,r.state,r.last_seq,r.result_json,r.error_code,
      c.id AS current_chat_id,c.user_id AS chat_owner,c.topic_id,c.parent_chat_id,m.role AS topic_role
      FROM auth_sessions s JOIN users u ON u.id=s.user_id
      LEFT JOIN runtime_runs r ON r.id=$2 AND r.actor_id=u.id
      LEFT JOIN chats c ON c.id=r.chat_id
      LEFT JOIN topic_members m ON m.topic_id=c.topic_id AND m.user_id=u.id
      WHERE s.session_hash=$1 AND s.revoked_at IS NULL AND s.auth_epoch=u.auth_epoch`,[hash,runId])
    const row=rows[0]
    if(!row || !currentSessionRecord(JSON.parse(encoded),row.identity_id,row.identity_disabled,row.session_expires))throw invalid()
    if(!row.id)throw new HTTPError({statusCode:404})
    if(row.kind==='chat'){
      if(!row.current_chat_id || (!row.topic_id && row.chat_owner!==row.identity_id))throw new HTTPError({statusCode:404})
      if(row.topic_id && !['owner','editor','viewer'].includes(row.topic_role))throw new HTTPError({statusCode:403,statusMessage:'topic_forbidden'})
    }
    return row
  }catch(error){if(error instanceof HTTPError)throw error;throw unavailable()}
}
