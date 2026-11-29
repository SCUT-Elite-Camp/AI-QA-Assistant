import { createClient } from '@libsql/client'
import { readMigrationFiles } from 'drizzle-orm/migrator'

// The former development initializer added this one column before migration 0017.
// Reconcile that known case only, with the complete expected column definition.
const duplicateColumnSql = 'ALTER TABLE `topic_documents` ADD COLUMN `is_user_uploaded` integer NOT NULL DEFAULT 0;'
const client = createClient({ url: process.env.TURSO_DATABASE_URL || 'file:.data/sqlite.db' })
try {
  const tx = await client.transaction('write')
  try {
    await tx.execute('CREATE TABLE IF NOT EXISTS __drizzle_migrations (id SERIAL PRIMARY KEY, hash text NOT NULL, created_at numeric)')
    const latest = await tx.execute('SELECT created_at FROM __drizzle_migrations ORDER BY created_at DESC LIMIT 1')
    const lastTime = Number(latest.rows[0]?.created_at || 0)
    for (const migration of readMigrationFiles({ migrationsFolder: 'server/database/migrations' })) {
      if (migration.folderMillis <= lastTime) continue
      for (const statement of migration.sql) {
        if (!statement.trim()) continue
        if (statement.trim() === duplicateColumnSql) {
          const columns = await tx.execute('PRAGMA table_info(topic_documents)')
          const column = columns.rows.find(row => row.name === 'is_user_uploaded')
          if (column) {
            if (String(column.type).toUpperCase() !== 'INTEGER' || Number(column.notnull) !== 1 || String(column.dflt_value) !== '0') {
              throw new Error('Existing topic_documents.is_user_uploaded has an incompatible definition')
            }
            console.log('Preserved existing is_user_uploaded column with matching definition')
            continue
          }
        }
        await tx.execute(statement)
      }
      await tx.execute({ sql: 'INSERT INTO __drizzle_migrations (hash, created_at) VALUES (?, ?)', args: [migration.hash, migration.folderMillis] })
    }
    await tx.commit()
    console.log('SQLite migrations complete')
  } catch (error) {
    await tx.rollback()
    throw error
  } finally {
    tx.close()
  }
} finally {
  client.close()
}
