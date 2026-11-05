import { definePlugin } from 'nitro'
import { initializeDatabase } from '../utils/databaseInitialization'

export default definePlugin((app) => {
  const ready = initializeDatabase()
  void ready.catch(error => app.captureError(error, { tags: ['database-initialization'] }))
  app.hooks.hook('request', () => ready)
})
