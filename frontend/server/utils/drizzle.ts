import { drizzle } from 'drizzle-orm/libsql'
import { createClient } from '@libsql/client'
import { drizzle as postgresDrizzle } from 'drizzle-orm/node-postgres'
import { Pool } from 'pg'
import * as postgresSchema from '../database/schema.pg'

import * as schema from '../database/schema'
import { recordDbQuery } from './metrics'
import { logger } from './logger'

export { sql, eq, and, or, asc, desc, inArray } from 'drizzle-orm'

export const tables = (process.env.DATABASE_URL ? postgresSchema : schema) as typeof schema
let _pgPool: Pool | undefined

/** Native PostgreSQL raw queries, isolated from the legacy SQLite type surface. */
export async function executeSharedSql(db: unknown, query: import('drizzle-orm').SQL) {
  if (!process.env.DATABASE_URL) throw new Error('shared_sql_requires_postgresql')
  return (db as { execute(query: import('drizzle-orm').SQL): Promise<{ rows: Record<string, unknown>[] }> }).execute(query)
}

let _db: (ReturnType<typeof drizzle<typeof schema>> & { $client: ReturnType<typeof createClient> }) | undefined
let _schemaReady: Promise<void> | undefined
let _client: ReturnType<typeof createClient> | undefined

import fs from 'fs'
import path from 'path'

export function resolveRuntimeDatabaseUrl(
  environment: Record<string, string | undefined> = process.env,
  cwd = process.cwd()
): string {
  const configuredUrl = environment.TURSO_DATABASE_URL?.trim()
  if (environment.DATABASE_URL?.trim()) {
    if (!/^postgres(?:ql)?:\/\//.test(environment.DATABASE_URL)) throw new Error('DATABASE_URL_requires_postgresql')
    return environment.DATABASE_URL.trim()
  }
  if (configuredUrl) return configuredUrl

  if (environment.NODE_ENV !== 'development') {
    throw new Error('TURSO_DATABASE_URL must be configured outside development')
  }

  return `file:${path.resolve(cwd, '.data', 'sqlite.db')}`
}

export function useDrizzle() {
  if (!_db) {
    const databaseUrl = resolveRuntimeDatabaseUrl()
    if (/^postgres(?:ql)?:\/\//.test(databaseUrl)) {
      _pgPool = new Pool({ connectionString: databaseUrl, max: 20, connectionTimeoutMillis: 5000, idleTimeoutMillis: 30000 })
      // The two native schemas expose the same application data contract.
      // Keep the existing repository surface typed while using native Pg SQL.
      _db = postgresDrizzle(_pgPool, { schema: postgresSchema }) as unknown as NonNullable<typeof _db>
      _schemaReady = Promise.resolve()
      return _db
    }
    if (!process.env.TURSO_DATABASE_URL?.trim()) {
      fs.mkdirSync(path.resolve(process.cwd(), '.data'), { recursive: true })
    }

    const client = createClient({
      url: databaseUrl,
      authToken: process.env.TURSO_AUTH_TOKEN,
    })
    _client = client


    const originalExecute = client.execute.bind(client)
    // 包装 execute 方法以记录耗时
    client.execute = async (...args: Parameters<typeof originalExecute>) => {
      const start = Date.now()
      try {
        const result = await originalExecute(...args)
        const duration = Date.now() - start
        recordDbQuery(duration)
        if (duration > 100) {
          const statement = args[0] as unknown
          const sql = typeof statement === 'string'
            ? statement
            : statement && typeof statement === 'object' && 'sql' in statement
              ? String(statement.sql)
              : 'unknown'
          logger.warn({ sql: sql.slice(0, 200), duration }, 'slow db query')
        }
        return result
      } catch (err) {
        const duration = Date.now() - start
        recordDbQuery(duration)
        logger.error({ duration, err }, 'db query error')
        throw err
      }
    }

    _db = drizzle(client, { schema }) as any

    _schemaReady = Promise.resolve()
  }
  return _db!
}

export function resetDrizzleForTests(): void {
  if (process.env.NODE_ENV !== 'test') {
    throw new Error('resetDrizzleForTests is only available in tests')
  }

  if (_pgPool) { void _pgPool.end(); _pgPool = undefined }
  else _db?.$client.close()
  _db = undefined
  _client = undefined
  _schemaReady = undefined
}

async function ensureLocalSchema(client: ReturnType<typeof createClient>) {
  if (resolveRuntimeDatabaseUrl().startsWith('file:')) {
    await client.execute('PRAGMA journal_mode=WAL')
  }
  await client.execute('PRAGMA busy_timeout=5000')
  await client.execute("CREATE TABLE IF NOT EXISTS application_resources (name TEXT PRIMARY KEY NOT NULL,kind TEXT NOT NULL,version INTEGER NOT NULL CHECK(version>0),content_hash TEXT NOT NULL,payload_json TEXT NOT NULL,updated_at INTEGER NOT NULL)")
  await ensureColumns(client, 'users', [
    ['role', "ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user'"],
    ['disabled', 'ALTER TABLE users ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0'],
  ])
  // ACL tables were previously present only in manually initialized databases.
  // Empty new tables grant no access; permissions remain owned by administrators.
  await client.execute("CREATE TABLE IF NOT EXISTS files (id TEXT PRIMARY KEY NOT NULL,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,name TEXT NOT NULL,original_name TEXT NOT NULL,mime_type TEXT NOT NULL,size INTEGER NOT NULL,storage_path TEXT NOT NULL,visibility TEXT NOT NULL DEFAULT 'private',doc_id TEXT,created_at INTEGER NOT NULL)")
  await client.execute("CREATE TABLE IF NOT EXISTS departments (id TEXT PRIMARY KEY NOT NULL,name TEXT NOT NULL UNIQUE,parent_id TEXT,created_at INTEGER NOT NULL)")
  await client.execute("CREATE TABLE IF NOT EXISTS user_departments (user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,department_id TEXT NOT NULL REFERENCES departments(id) ON DELETE CASCADE,PRIMARY KEY(user_id,department_id))")
  await client.execute("CREATE TABLE IF NOT EXISTS file_permissions (id TEXT PRIMARY KEY NOT NULL,file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,grant_type TEXT NOT NULL,grant_id TEXT,created_at INTEGER NOT NULL)")
  await client.execute('CREATE UNIQUE INDEX IF NOT EXISTS files_doc_id_idx ON files(doc_id)')
  await client.execute('CREATE INDEX IF NOT EXISTS file_permissions_file_idx ON file_permissions(file_id)')
  await client.execute("CREATE TABLE IF NOT EXISTS topics (id TEXT PRIMARY KEY, title TEXT NOT NULL, main_chat_id TEXT NOT NULL, soul_content TEXT NOT NULL DEFAULT '', description TEXT, tags TEXT, status TEXT NOT NULL DEFAULT 'ready', consecutive_no_new_docs_count INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL)")

  await ensureColumns(client, 'topics', [
    ['evidence_provenance', 'ALTER TABLE topics ADD COLUMN evidence_provenance TEXT'],
    ['soul_content', "ALTER TABLE topics ADD COLUMN soul_content TEXT NOT NULL DEFAULT ''"],
    ['description', 'ALTER TABLE topics ADD COLUMN description TEXT'],
    ['tags', 'ALTER TABLE topics ADD COLUMN tags TEXT'],
    ['status', "ALTER TABLE topics ADD COLUMN status TEXT NOT NULL DEFAULT 'ready'"],
    ['consecutive_no_new_docs_count', 'ALTER TABLE topics ADD COLUMN consecutive_no_new_docs_count INTEGER NOT NULL DEFAULT 0'],
  ])

  await client.execute('CREATE TABLE IF NOT EXISTS topic_documents (id TEXT PRIMARY KEY, topic_id TEXT NOT NULL, doc_id TEXT NOT NULL, title TEXT NOT NULL, source_url TEXT, snippet TEXT, recall_count INTEGER NOT NULL DEFAULT 1, last_recalled_at INTEGER NOT NULL, score REAL, is_removed INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL)')
  await ensureColumns(client, 'topic_documents', [
    ['is_user_uploaded', 'ALTER TABLE topic_documents ADD COLUMN is_user_uploaded INTEGER NOT NULL DEFAULT 0'],
  ])
  await client.execute('CREATE TABLE IF NOT EXISTS message_feedbacks (id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, message_id TEXT NOT NULL, is_favorite INTEGER NOT NULL DEFAULT 0, suggestion_text TEXT, created_at INTEGER NOT NULL)')
  await client.execute("CREATE TABLE IF NOT EXISTS topic_members (topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE, user_id TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('owner','editor','viewer')), created_at INTEGER NOT NULL, PRIMARY KEY(topic_id,user_id))")
  await client.execute('CREATE TABLE IF NOT EXISTS attachment_batches (id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, scope TEXT NOT NULL, chat_id TEXT REFERENCES chats(id) ON DELETE CASCADE, topic_id TEXT REFERENCES topics(id) ON DELETE CASCADE, file_count INTEGER NOT NULL DEFAULT 0, total_bytes INTEGER NOT NULL DEFAULT 0, expires_at INTEGER, created_at INTEGER NOT NULL)')
  await client.execute("CREATE TABLE IF NOT EXISTS attachments (id TEXT PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES attachment_batches(id) ON DELETE CASCADE, owner_id TEXT NOT NULL, scope TEXT NOT NULL, chat_id TEXT REFERENCES chats(id) ON DELETE SET NULL, topic_id TEXT REFERENCES topics(id) ON DELETE CASCADE, filename TEXT NOT NULL, mime_type TEXT NOT NULL, size_bytes INTEGER NOT NULL, sha256 TEXT NOT NULL, status TEXT NOT NULL, vision_status TEXT NOT NULL DEFAULT 'not_requested', evidence_version INTEGER NOT NULL DEFAULT 1, error_code TEXT NOT NULL DEFAULT '', expires_at INTEGER, deleted_at INTEGER, created_at INTEGER NOT NULL)")
  await client.execute('CREATE TABLE IF NOT EXISTS message_attachments (message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE, attachment_id TEXT NOT NULL REFERENCES attachments(id) ON DELETE CASCADE, evidence_version INTEGER NOT NULL, created_at INTEGER NOT NULL, PRIMARY KEY(message_id,attachment_id))')
  await client.execute("CREATE TABLE IF NOT EXISTS knowledge_bases (id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT 'My Library', scope_type TEXT NOT NULL, owner_user_id TEXT, workspace_id TEXT, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, deleted_at INTEGER, CHECK ((scope_type='personal' AND owner_user_id IS NOT NULL AND workspace_id IS NULL) OR (scope_type='enterprise' AND workspace_id IS NOT NULL)))")
  await client.execute("CREATE TABLE IF NOT EXISTS library_documents (id TEXT PRIMARY KEY, knowledge_base_id TEXT NOT NULL REFERENCES knowledge_bases(id), owner_user_id TEXT NOT NULL, workspace_id TEXT, source_scope TEXT NOT NULL, source_type TEXT NOT NULL DEFAULT 'upload', filename TEXT NOT NULL, display_name TEXT NOT NULL, mime_type TEXT NOT NULL, doc_type TEXT NOT NULL, active_version_id TEXT, desired_version_id TEXT, latest_version_number INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, deleted_at INTEGER)")
  await client.execute("CREATE TABLE IF NOT EXISTS document_versions (id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES library_documents(id), content_hash TEXT NOT NULL, storage_ref TEXT NOT NULL, file_size INTEGER NOT NULL, version_number INTEGER NOT NULL, status TEXT NOT NULL, error_code TEXT NOT NULL DEFAULT '', error_message TEXT NOT NULL DEFAULT '', evidence_count INTEGER NOT NULL DEFAULT 0, section_count INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, indexed_at INTEGER)")
  await ensureColumns(client, 'document_versions', [
    ['evidence_count', 'ALTER TABLE document_versions ADD COLUMN evidence_count INTEGER NOT NULL DEFAULT 0'],
    ['section_count', 'ALTER TABLE document_versions ADD COLUMN section_count INTEGER NOT NULL DEFAULT 0'],
  ])
  await client.execute("CREATE TABLE IF NOT EXISTS library_cleanup_jobs (id TEXT PRIMARY KEY, action TEXT NOT NULL, document_id TEXT NOT NULL, version_id TEXT, remote_object_id TEXT NOT NULL, owner_user_id TEXT NOT NULL, knowledge_base_id TEXT NOT NULL, idempotency_key TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', attempt_count INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 10, next_attempt_at INTEGER NOT NULL, claim_token TEXT, claimed_at INTEGER, lease_expires_at INTEGER, last_error_code TEXT NOT NULL DEFAULT '', last_error_message TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, completed_at INTEGER)")
  await client.execute("INSERT OR IGNORE INTO topic_members(topic_id,user_id,role,created_at) SELECT topics.id,chats.user_id,'owner',unixepoch() FROM topics JOIN chats ON chats.id=topics.main_chat_id")

  await client.execute('CREATE TABLE IF NOT EXISTS departments (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, parent_id TEXT, created_at INTEGER NOT NULL)')
  await client.execute('CREATE INDEX IF NOT EXISTS departments_parent_id_idx ON departments(parent_id)')
  await client.execute('CREATE TABLE IF NOT EXISTS user_departments (user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, department_id TEXT NOT NULL REFERENCES departments(id) ON DELETE CASCADE, PRIMARY KEY(user_id, department_id))')
  await client.execute('CREATE INDEX IF NOT EXISTS user_departments_user_idx ON user_departments(user_id)')
  await client.execute('CREATE INDEX IF NOT EXISTS user_departments_dept_idx ON user_departments(department_id)')
  await client.execute('CREATE TABLE IF NOT EXISTS files (id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, name TEXT NOT NULL, original_name TEXT NOT NULL, mime_type TEXT NOT NULL, size INTEGER NOT NULL, storage_path TEXT NOT NULL, visibility TEXT NOT NULL DEFAULT \'private\', doc_id TEXT, created_at INTEGER NOT NULL)')
  await client.execute('CREATE INDEX IF NOT EXISTS files_user_id_idx ON files(user_id)')
  await client.execute('CREATE INDEX IF NOT EXISTS files_visibility_idx ON files(visibility)')
  await client.execute('CREATE UNIQUE INDEX IF NOT EXISTS files_doc_id_idx ON files(doc_id)')
  await client.execute('CREATE TABLE IF NOT EXISTS file_permissions (id TEXT PRIMARY KEY, file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE, grant_type TEXT NOT NULL, grant_id TEXT, created_at INTEGER NOT NULL)')
  await client.execute('CREATE INDEX IF NOT EXISTS file_permissions_file_idx ON file_permissions(file_id)')
  await client.execute('CREATE INDEX IF NOT EXISTS file_permissions_grant_idx ON file_permissions(grant_type, grant_id)')
  await client.execute('CREATE TABLE IF NOT EXISTS audit_logs (id TEXT PRIMARY KEY, user_id TEXT, action TEXT NOT NULL, resource_type TEXT NOT NULL, resource_id TEXT, detail TEXT, ip TEXT, user_agent TEXT, created_at INTEGER NOT NULL)')
  await client.execute('CREATE INDEX IF NOT EXISTS audit_logs_user_id_idx ON audit_logs(user_id)')
  await client.execute('CREATE INDEX IF NOT EXISTS audit_logs_action_idx ON audit_logs(action)')
  await client.execute('CREATE INDEX IF NOT EXISTS audit_logs_created_at_idx ON audit_logs(created_at)')
  await client.execute('CREATE TABLE IF NOT EXISTS user_settings (id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, theme TEXT NOT NULL DEFAULT \'system\', primary_color TEXT NOT NULL DEFAULT \'blue\', neutral_color TEXT NOT NULL DEFAULT \'zinc\', language TEXT NOT NULL DEFAULT \'zh-CN\', notifications_enabled INTEGER NOT NULL DEFAULT 1, auto_save_chats INTEGER NOT NULL DEFAULT 1, font_size TEXT NOT NULL DEFAULT \'medium\', updated_at INTEGER NOT NULL, created_at INTEGER NOT NULL)')
  await client.execute('CREATE UNIQUE INDEX IF NOT EXISTS user_settings_user_id_idx ON user_settings(user_id)')

  // Older local databases predate Topic/Branch and feedback support. Drizzle's
  // TypeScript schema does not migrate those existing SQLite tables by itself,
  // so add the nullable/defaulted columns before any route can insert a row.
  await ensureColumns(client, 'chats', [
    ['evidence_provenance', 'ALTER TABLE chats ADD COLUMN evidence_provenance TEXT'],
    ['topic_id', 'ALTER TABLE chats ADD COLUMN topic_id TEXT REFERENCES topics(id) ON DELETE SET NULL'],
    ['weight_mode', "ALTER TABLE chats ADD COLUMN weight_mode TEXT NOT NULL DEFAULT 'fast'"],
    ['is_branch', 'ALTER TABLE chats ADD COLUMN is_branch INTEGER NOT NULL DEFAULT 0'],
    ['parent_chat_id', 'ALTER TABLE chats ADD COLUMN parent_chat_id TEXT'],
    ['parent_message_id', 'ALTER TABLE chats ADD COLUMN parent_message_id TEXT'],
  ])
  const topicColumns = await client.execute('PRAGMA table_info(topics)')
  if (topicColumns.rows.some(row => String(row.name) === 'weight_mode')) {
    await client.execute(`UPDATE chats SET weight_mode = COALESCE((
      SELECT CASE topics.weight_mode
        WHEN 'wider' THEN 'fast'
        WHEN 'deeper' THEN 'thinking'
        WHEN 'auto' THEN 'auto'
        WHEN 'thinking' THEN 'thinking'
        WHEN 'fast' THEN 'fast'
        ELSE 'fast'
      END
      FROM topics WHERE topics.id = chats.topic_id
    ), weight_mode) WHERE topic_id IS NOT NULL`)
    await client.execute('ALTER TABLE topics DROP COLUMN weight_mode')
  }
  await ensureColumns(client, 'messages', [
    ['is_favorite', 'ALTER TABLE messages ADD COLUMN is_favorite INTEGER NOT NULL DEFAULT 0'],
    ['suggestion_text', 'ALTER TABLE messages ADD COLUMN suggestion_text TEXT'],
  ])
  for (const table of ['memory_snapshots']) {
    await ensureColumns(client, table, [['evidence_provenance', `ALTER TABLE ${table} ADD COLUMN evidence_provenance TEXT`]])
  }
  await ensureColumns(client, 'library_documents', [
    ['desired_version_id', 'ALTER TABLE library_documents ADD COLUMN desired_version_id TEXT'],
    ['latest_version_number', 'ALTER TABLE library_documents ADD COLUMN latest_version_number INTEGER NOT NULL DEFAULT 0'],
  ])
  await ensureColumns(client, 'document_versions', [
    ['version_number', 'ALTER TABLE document_versions ADD COLUMN version_number INTEGER NOT NULL DEFAULT 0'],
  ])
  await client.execute(`WITH ranked AS (
    SELECT id, ROW_NUMBER() OVER (PARTITION BY document_id ORDER BY created_at,id) AS number
    FROM document_versions
  ) UPDATE document_versions SET version_number=(
    SELECT number FROM ranked WHERE ranked.id=document_versions.id
  ) WHERE version_number=0`)
  await client.execute(`UPDATE library_documents SET latest_version_number=COALESCE((
    SELECT MAX(version_number) FROM document_versions WHERE document_id=library_documents.id
  ),0) WHERE latest_version_number=0`)
  await client.execute(`UPDATE library_documents SET
    deleted_at=unixepoch(),active_version_id=NULL,desired_version_id=NULL,updated_at=unixepoch()
    WHERE source_scope='personal' AND deleted_at IS NULL AND NOT EXISTS (
      SELECT 1 FROM document_versions WHERE document_versions.document_id=library_documents.id
    )`)

  await client.execute('CREATE INDEX IF NOT EXISTS chats_topic_id_idx ON chats(topic_id)')
  await client.execute('CREATE INDEX IF NOT EXISTS topic_docs_topic_id_idx ON topic_documents(topic_id)')
  await client.execute('CREATE UNIQUE INDEX IF NOT EXISTS topic_doc_idx ON topic_documents(topic_id, doc_id)')
  await client.execute('CREATE INDEX IF NOT EXISTS msg_feedbacks_chat_id_idx ON message_feedbacks(chat_id)')
  await client.execute('CREATE INDEX IF NOT EXISTS msg_feedbacks_msg_id_idx ON message_feedbacks(message_id)')
  await client.execute('CREATE INDEX IF NOT EXISTS topic_members_user_idx ON topic_members(user_id)')
  await client.execute('CREATE INDEX IF NOT EXISTS attachments_owner_idx ON attachments(owner_id)')
  await client.execute('CREATE INDEX IF NOT EXISTS attachments_topic_idx ON attachments(topic_id)')
  await client.execute('CREATE INDEX IF NOT EXISTS attachments_expiry_idx ON attachments(expires_at)')
  await client.execute('CREATE INDEX IF NOT EXISTS message_attachments_attachment_idx ON message_attachments(attachment_id)')
  await client.execute('CREATE INDEX IF NOT EXISTS knowledge_bases_owner_idx ON knowledge_bases(owner_user_id,scope_type)')
  await client.execute('CREATE INDEX IF NOT EXISTS library_documents_owner_idx ON library_documents(owner_user_id,deleted_at)')
  await client.execute('CREATE INDEX IF NOT EXISTS library_documents_kb_idx ON library_documents(knowledge_base_id,deleted_at)')
  await client.execute('CREATE INDEX IF NOT EXISTS document_versions_document_idx ON document_versions(document_id,created_at)')
  await client.execute('CREATE UNIQUE INDEX IF NOT EXISTS document_versions_identity_idx ON document_versions(document_id,content_hash)')
  await client.execute('CREATE UNIQUE INDEX IF NOT EXISTS document_versions_number_idx ON document_versions(document_id,version_number)')
  await client.execute('CREATE UNIQUE INDEX IF NOT EXISTS library_cleanup_jobs_idempotency_idx ON library_cleanup_jobs(idempotency_key)')
  await client.execute('CREATE INDEX IF NOT EXISTS library_cleanup_jobs_claim_idx ON library_cleanup_jobs(status,next_attempt_at,lease_expires_at)')
  await client.execute('CREATE INDEX IF NOT EXISTS library_cleanup_jobs_document_idx ON library_cleanup_jobs(document_id)')
}

async function ensureColumns(
  client: ReturnType<typeof createClient>,
  table: string,
  columns: readonly (readonly [string, string])[],
) {
  const tableInfo = await client.execute(`PRAGMA table_info(${table})`)
  if (tableInfo.rows.length === 0) {
    return
  }
  const existingColumns = new Set(
    tableInfo.rows.map(row => String(row.name))
  )
  for (const [column, statement] of columns) {
    if (!existingColumns.has(column)) {
      await client.execute(statement)
      existingColumns.add(column)
    }
  }
}

export async function ensureDrizzleReady() {
  useDrizzle()
  if (_pgPool) { await _pgPool.query('SELECT 1 FROM users LIMIT 1'); return }
  if (!_client) {
    throw new Error('Database client is not initialized')
  }
  _schemaReady = ensureLocalSchema(_client)
  await _schemaReady
}

export async function reconcileDrizzleSchema() {
  useDrizzle()
  if (_pgPool) { await _pgPool.query('SELECT 1 FROM users LIMIT 1'); return }
  await _schemaReady
  if (!_client) {
    throw new Error('Database client is not initialized')
  }
  _schemaReady = ensureLocalSchema(_client)
  await _schemaReady
}


export type Chat = typeof schema.chats.$inferSelect
export type Message = typeof schema.messages.$inferSelect
export type Vote = typeof schema.votes.$inferSelect
