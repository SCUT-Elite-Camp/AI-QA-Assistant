import { timingSafeEqual } from 'node:crypto'
import { HTTPError } from 'nitro'
import type { HTTPEvent } from 'nitro/h3'
import { multiInstanceEnabled } from './sharedRuntime'

export function requireRuntimeInternal(event:HTTPEvent) {
  const expected=process.env.AGENT_INTERNAL_TOKEN || ''
  const actual=event.req.headers.get('X-Agent-Internal-Token') || ''
  const left=Buffer.from(actual),right=Buffer.from(expected)
  if(!multiInstanceEnabled() || !expected || left.length!==right.length || !timingSafeEqual(left,right))throw new HTTPError({statusCode:401})
}
