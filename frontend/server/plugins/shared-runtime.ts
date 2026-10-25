import { definePlugin } from 'nitro'
import { multiInstanceEnabled,runtimePool,runtimeRedis,runtimeNamespace,closeSharedRuntime } from '../utils/sharedRuntime'

export default definePlugin(async app=>{
  if(!multiInstanceEnabled())return
  runtimeNamespace()
  const schema=await runtimePool().query('SELECT version FROM runtime_schema_versions WHERE version=1')
  if(!schema.rowCount)throw new Error('Shared runtime migration is required')
  for(const kind of ['session','quota','events'] as const)await (await runtimeRedis(kind)).ping()
  app.hooks.hook('close',closeSharedRuntime)
})
