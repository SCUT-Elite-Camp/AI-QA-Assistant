import { defineHandler } from 'nitro'
import { requireCsrf } from '../utils/attachmentAuth'
import { requireAdministrator, requireEnabledActor } from '../utils/sourceAccess'
import { requireRuntimeInternal } from '../utils/runtimeInternalAuth'

export default defineHandler(async (event) => {
  const path = new URL(event.req.url).pathname
  if(event.req.method==='GET' && (path==='/api/runtime/ready' || path==='/api/runtime/config'))return
  if(path==='/api/internal/runtime/chat-execute'){
    requireRuntimeInternal(event)
    return
  }
  if(event.req.method==='GET' && (/^\/api\/chat-runs\/[^/]+\/events$/.test(path) || /^\/api\/research\/jobs\/[^/]+\/events\/stream$/.test(path)))return
  if (!path.startsWith('/api/') || /^\/api\/(?:auth|session)(?:\/|$)/.test(path)
    || path === '/api/attachments/status') return
  await requireEnabledActor(event)
  if (!['GET', 'HEAD', 'OPTIONS'].includes(event.req.method)) requireCsrf(event)
  if (path === '/api/metrics' || /^\/api\/settings\/llm(?:\/|$)/.test(path) || /^\/api\/documents\/(?:upload|delete|reindex)$/.test(path)) {
    await requireAdministrator(event)
  }
})
