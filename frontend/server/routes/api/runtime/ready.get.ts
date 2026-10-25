import { defineHandler } from 'nitro'
import { multiInstanceEnabled,runtimePool,runtimeRedis } from '../../../utils/sharedRuntime'
export default defineHandler(async()=>{
  if(!multiInstanceEnabled())return {enabled:false}
  const checks:Record<string,boolean>={database:false,session:false,quota:false,events:false}
  try{checks.database=!!(await runtimePool().query('SELECT version FROM runtime_schema_versions WHERE version=1')).rowCount}catch{}
  for(const kind of ['session','quota','events'] as const){try{await (await runtimeRedis(kind)).ping();checks[kind]=true}catch{}}
  return Response.json({enabled:true,ready:Object.values(checks).every(Boolean),checks},{status:Object.values(checks).every(Boolean)?200:503})
})
