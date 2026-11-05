import { beforeEach, describe, expect, it, vi } from 'vitest'

const checks = vi.hoisted(() => ({ enabled: vi.fn(), administrator: vi.fn(), csrf: vi.fn() }))
vi.mock('nitro', () => ({ defineHandler: (handler: unknown) => handler }))
vi.mock('../server/utils/sourceAccess', () => ({ requireEnabledActor: checks.enabled, requireAdministrator: checks.administrator }))
vi.mock('../server/utils/attachmentAuth', () => ({ requireCsrf: checks.csrf }))
vi.mock('../server/utils/runtimeInternalAuth', () => ({ requireRuntimeInternal: vi.fn() }))
import handler from '../server/middleware/trustedAccess'

beforeEach(() => vi.clearAllMocks())
describe('shared model configuration access', () => {
  it.each([['GET', '/api/settings/llm'], ['POST', '/api/settings/llm/test'], ['POST', '/api/settings/llm/save']])('requires an administrator for %s %s', async (method, path) => {
    await (handler as any)({ req: new Request('https://test.invalid'+path, { method }) })
    expect(checks.enabled).toHaveBeenCalledOnce()
    expect(checks.administrator).toHaveBeenCalledOnce()
    expect(checks.csrf).toHaveBeenCalledTimes(method === 'GET' ? 0 : 1)
  })
  it('rejects a nonadministrator before reaching configuration routes', async () => {
    checks.administrator.mockRejectedValueOnce(new Error('administrator_required'))
    await expect((handler as any)({ req: new Request('https://test.invalid/api/settings/llm') })).rejects.toThrow('administrator_required')
  })
})
