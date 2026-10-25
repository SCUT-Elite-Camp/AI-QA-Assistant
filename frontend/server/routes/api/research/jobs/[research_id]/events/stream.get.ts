import { defineHandler } from 'nitro'
import { getRouterParam } from 'nitro/h3'
import { runtimeEventResponse } from '../../../../../../utils/runtimeEvents'
export default defineHandler(event=>runtimeEventResponse(event,getRouterParam(event,'research_id') || ''))
