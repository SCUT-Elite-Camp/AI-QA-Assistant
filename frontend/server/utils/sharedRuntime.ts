import { Pool } from 'pg'
import { createClient } from 'redis'
import { HTTPError } from 'nitro'
import path from 'node:path'

let pool: Pool | undefined
const connections = new Map<string, Promise<ReturnType<typeof createClient>>>()

export function multiInstanceEnabled() {
  const flag = process.env.MULTI_INSTANCE_ENABLED ?? 'false'
  if (!['true', 'false'].includes(flag)) throw new Error('invalid_MULTI_INSTANCE_ENABLED')
  return flag === 'true'
}

function configureSharedLayout(){
  if(process.env.SESSION_STORE && !['cookie','redis'].includes(process.env.SESSION_STORE))throw new Error('invalid_SESSION_STORE')
  if(!multiInstanceEnabled())return
  const root=process.env.SHARED_STORAGE_ROOT
  if(!root || !path.isAbsolute(root))throw new Error('absolute_SHARED_STORAGE_ROOT_required')
  const defaults:Record<string,string>={AI_QA_DATA_DIR:'data',RESEARCH_DOCUMENTS_DIR:'data/documents',BM25_INDEX_PATH:'indexes/bm25.pkl',TOPICS_DATA_DIR:'topics',ATTACHMENT_DATA_DIR:'private'}
  for(const [name,suffix] of Object.entries(defaults)){
    const resolved=path.resolve(process.env[name] || path.join(root,suffix))
    const relative=path.relative(path.resolve(root),resolved)
    if(relative.startsWith('..') || path.isAbsolute(relative))throw new Error(`${name}_must_be_within_SHARED_STORAGE_ROOT`)
    process.env[name]=resolved
  }
}
configureSharedLayout()

export function runtimeNamespace() {
  const namespace = process.env.RUNTIME_NAMESPACE || 'aiqa-development'
  if (!/^[a-zA-Z0-9_-]{1,80}$/.test(namespace)) throw new Error('invalid_RUNTIME_NAMESPACE')
  if (multiInstanceEnabled() && process.env.NODE_ENV === 'production' && !process.env.RUNTIME_NAMESPACE) throw new Error('RUNTIME_NAMESPACE_required')
  return namespace
}

export function runtimePool() {
  if (!/^postgres(?:ql)?:\/\//.test(process.env.DATABASE_URL || '')) throw new HTTPError({ statusCode: 503, statusMessage: 'shared_database_not_configured' })
  pool ??= new Pool({ connectionString: process.env.DATABASE_URL, max: 10, connectionTimeoutMillis: 5000, idleTimeoutMillis: 30000 })
  return pool
}

export async function runtimeRedis(kind: 'session' | 'quota' | 'events') {
  const setting = `REDIS_${kind.toUpperCase()}_URL`
  const url = process.env[setting]
  if (!url) throw new HTTPError({ statusCode: 503, statusMessage: 'shared_redis_not_configured' })
  let connection = connections.get(kind)
  if (!connection) {
    connection = (async () => {
      const client = createClient({ url, disableOfflineQueue: true, socket: { connectTimeout: 5000, reconnectStrategy: false } })
      client.on('error', () => { /* Caller returns a sanitized dependency error. */ })
      client.on('end', () => connections.delete(kind))
      await client.connect()
      return client
    })()
    connections.set(kind, connection)
  }
  try {
    const client=await connection
    if(!client.isReady){connections.delete(kind);try{client.destroy()}catch{};return runtimeRedis(kind)}
    return client
  } catch {
    connections.delete(kind)
    throw new HTTPError({ statusCode: 503, statusMessage: 'shared_redis_unavailable' })
  }
}

export async function closeSharedRuntime() {
  const current = [...connections.values()]
  connections.clear()
  for (const connection of current) {
    try { (await connection).destroy() } catch { /* Failed connection is already closed. */ }
  }
  await pool?.end()
  pool = undefined
}
