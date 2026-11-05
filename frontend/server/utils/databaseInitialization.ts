import { mkdir } from 'node:fs/promises'
import { migrate } from 'drizzle-orm/libsql/migrator'
import { ensureDrizzleReady, reconcileDrizzleSchema, useDrizzle } from './drizzle'

let initialization: Promise<void> | undefined

// Nitro invokes plugins without awaiting their returned promises. Requests and
// background workers must share this barrier before using the database.
export function initializeDatabase(): Promise<void> {
  return initialization ??= initialize()
}

async function initialize() {
  if (process.env.DATABASE_URL || !import.meta.dev) {
    await ensureDrizzleReady()
    return
  }
  await mkdir('.data', { recursive: true })
  try {
    await migrate(useDrizzle(), { migrationsFolder: 'server/database/migrations' })
  } catch {
    // Existing local databases may already contain the legacy core tables.
  }
  await reconcileDrizzleSchema()
}
