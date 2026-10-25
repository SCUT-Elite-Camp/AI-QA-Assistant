import { defineConfig } from 'drizzle-kit'

export default defineConfig({
  dialect: 'postgresql',
  schema: './server/database/schema.pg.ts',
  out: './server/database/migrations-pg',
  dbCredentials: { url: process.env.DATABASE_URL || 'postgresql://localhost/aiqa' },
})
