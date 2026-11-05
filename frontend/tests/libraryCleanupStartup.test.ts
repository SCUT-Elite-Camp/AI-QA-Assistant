import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ ready: vi.fn(), drain: vi.fn(), sync: vi.fn() }))
vi.mock('nitro', () => ({ definePlugin: (plugin: unknown) => plugin }))
vi.mock('../server/utils/databaseInitialization', () => ({ initializeDatabase: mocks.ready }))
vi.mock('../server/utils/libraryCleanup', () => ({ drainLibraryCleanupJobs: mocks.drain }))
vi.mock('../server/utils/library', () => ({ syncPendingLibraryVersions: mocks.sync }))
import cleanupPlugin from '../server/plugins/libraryCleanup'

afterEach(() => vi.useRealTimers())

describe('library cleanup startup', () => {
  it('waits for database initialization before claiming cleanup jobs', async () => {
    vi.useFakeTimers()
    let release!: () => void
    mocks.ready.mockReturnValue(new Promise<void>(resolve => { release = resolve }))
    mocks.drain.mockResolvedValue(undefined)
    const hook = vi.fn()
    cleanupPlugin({ hooks: { hook } } as never)
    expect(mocks.ready).toHaveBeenCalledOnce()
    expect(mocks.drain).not.toHaveBeenCalled()
    release()
    await vi.advanceTimersByTimeAsync(0)
    expect(mocks.drain).toHaveBeenCalledOnce()
    hook.mock.calls.find(([name]) => name === 'close')![1]()
  })
})
