import { defineHandler } from 'nitro'
import { submitChatRun } from '../../../../utils/runtimeChat'
export default defineHandler(async event=>Response.json(await submitChatRun(event),{status:202}))
