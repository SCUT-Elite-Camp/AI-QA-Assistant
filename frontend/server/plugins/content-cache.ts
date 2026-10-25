import { definePlugin } from 'nitro'
import { cacheFlag,cacheConfiguration,closeContentCache } from '../utils/contentCache'

export default definePlugin(app=>{
  if(cacheFlag('MEMORY_CACHE_ENABLED'))cacheConfiguration()
  app.hooks.hook('close',closeContentCache)
})
