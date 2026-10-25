import { useSession, type HTTPEvent, type Session } from 'nitro/h3'
import { multiInstanceEnabled } from './sharedRuntime'
import { useRedisSession } from './redisSession'
import { runtimeExecution } from './runtimeExecution'
import { getSessionCookieSecure,assertSessionTransport } from './sessionTransport'
export { getSessionCookieSecure } from './sessionTransport'

export interface UserSession extends Session {
  user?: {
    id: string
    name: string
    avatar: string
    username: string
    role?: 'admin' | 'user'
    disabled?: boolean
    /** 用户所属部门 ID 列表（SSO/LDAP 同步时写入，可参与 Agent 层部门级授权） */
    departmentIds?: string[]
  }
}
export function getSessionSecret (environment: Record<string, string | undefined> = process.env): string {
  const configuredSecret = environment.SESSION_SECRET?.trim()
  if (configuredSecret) return configuredSecret

  if (environment.NODE_ENV === 'development') {
    return 'development_only_session_secret_key_qa_assistant_2026'
  }

  throw new Error('SESSION_SECRET must be configured outside development')
}

export function useUserSession (event: HTTPEvent) {
  const execution = runtimeExecution.getStore()
  if (execution) {
    return Promise.resolve({ id: execution.runId, data: { user: { id: execution.actorId, name: '', username: '', avatar: '' } } as UserSession,
      update: async () => { throw new Error('execution_cannot_update_session') }, clear: async () => { throw new Error('execution_cannot_clear_session') } })
  }
  if (multiInstanceEnabled() || process.env.SESSION_STORE === 'redis') {
    const secure=getSessionCookieSecure()
    assertSessionTransport(event,secure)
    return useRedisSession(event, secure)
  }
  return useSession<UserSession>(event, {
    name: 'qa_session',
    password: getSessionSecret(),
    cookie: {
      sameSite: 'lax',
      secure: getSessionCookieSecure(),
      httpOnly: true,
      path: '/'
    }
  })
}
