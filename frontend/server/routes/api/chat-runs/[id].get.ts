import { defineHandler } from 'nitro'
import { getRouterParam } from 'nitro/h3'
import { authorizeRun,publicRun } from '../../../utils/runtimeEvents'
export default defineHandler(async event=>publicRun(await authorizeRun(event,getRouterParam(event,'id') || '')))
