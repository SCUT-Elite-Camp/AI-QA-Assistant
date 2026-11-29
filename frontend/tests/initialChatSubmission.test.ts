import { beforeEach, describe, expect, it, vi } from 'vitest'

beforeEach(() => vi.resetModules())

describe('initial chat submission intent', () => {
  it('does not start a saved unanswered chat when opened directly', async () => {
    const intent = await import('../src/utils/initialChatSubmission')
    expect(intent.consumeInitialChatSubmission('saved-chat')).toBe(false)
  })

  it('starts a newly submitted chat once, including after a failed attempt', async () => {
    const intent = await import('../src/utils/initialChatSubmission')
    intent.markInitialChatSubmission('new-chat')
    expect(intent.consumeInitialChatSubmission('other-chat')).toBe(false)
    expect(intent.consumeInitialChatSubmission('new-chat')).toBe(true)
    expect(intent.consumeInitialChatSubmission('new-chat')).toBe(false)
  })

  it('does not carry a pending submission across a full page reload', async () => {
    const beforeReload = await import('../src/utils/initialChatSubmission')
    beforeReload.markInitialChatSubmission('new-chat')
    vi.resetModules()
    const afterReload = await import('../src/utils/initialChatSubmission')
    expect(afterReload.consumeInitialChatSubmission('new-chat')).toBe(false)
  })
})
