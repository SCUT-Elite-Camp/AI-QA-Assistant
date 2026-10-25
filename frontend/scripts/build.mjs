import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

// Shared migrations require a deployment identity and an explicit command.
// A replica build must never silently migrate a local SQLite database.
if (process.env.MULTI_INSTANCE_ENABLED === 'true' && !process.env.DATABASE_URL) {
  throw new Error('DATABASE_URL is required for a shared build')
}
const run = (script, args) => {
  const result = spawnSync(process.execPath, [fileURLToPath(new URL(script, import.meta.url)), ...args], { stdio: 'inherit' })
  if (result.error) throw result.error
  if (result.status !== 0) process.exit(result.status || 1)
}
if (!process.env.DATABASE_URL) run('../node_modules/drizzle-kit/bin.cjs', ['migrate'])
run('../node_modules/vite/bin/vite.js', ['build'])
