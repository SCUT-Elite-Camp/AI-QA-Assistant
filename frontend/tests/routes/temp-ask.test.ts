import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  agentFetch: vi.fn(),
  appendMessage: vi.fn(),
  assertDerivedSources: vi.fn(),
  assertMessageSources: vi.fn(),
  buildPersistentMemoryContext: vi.fn(),
  createCurrentMessageHandoff: vi.fn(),
  createUIMessageStream: vi.fn(),
  createUIMessageStreamResponse: vi.fn(),
  multiInstanceEnabled: vi.fn(),
  persistCurrentUserMessage: vi.fn(),
  readValidatedBody: vi.fn(),
  requireCsrf: vi.fn(),
  requireOwnedChat: vi.fn(),
  requirePrincipal: vi.fn(),
  requireTopicRole: vi.fn(),
  useDrizzle: vi.fn(),
}))

vi.mock('ai', () => ({
  createUIMessageStream: mocks.createUIMessageStream,
  createUIMessageStreamResponse: mocks.createUIMessageStreamResponse,
}))

vi.mock('nitro', () => ({
  defineHandler: <T>(handler: T) => handler,
  HTTPError: class HTTPError extends Error {
    constructor (readonly options: { statusCode: number, statusMessage: string, message?: string }) {
      super(options.message || options.statusMessage)
    }
  },
}))

vi.mock('nitro/h3', () => ({
  H3Event: class {},
  getRequestIP: vi.fn(),
  readValidatedBody: mocks.readValidatedBody,
}))

vi.mock('../../server/utils/attachmentAuth', () => ({
  requireCsrf: mocks.requireCsrf,
  requirePrincipal: mocks.requirePrincipal,
  requireTopicRole: mocks.requireTopicRole,
}))

vi.mock('../../server/utils/agent-client', () => ({
  agentFetch: mocks.agentFetch,
}))

vi.mock('../../server/utils/sourceAccess', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../server/utils/sourceAccess')>(),
  assertDerivedSources: mocks.assertDerivedSources,
  assertMessageSources: mocks.assertMessageSources,
}))

vi.mock('../../server/utils/chatAccess', () => ({
  requireOwnedChat: mocks.requireOwnedChat,
}))

vi.mock('../../server/utils/drizzle', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../server/utils/drizzle')>(),
  useDrizzle: mocks.useDrizzle,
}))

vi.mock('../../server/utils/messageLifecycle', () => ({
  appendMessage: mocks.appendMessage,
  createCurrentMessageHandoff: mocks.createCurrentMessageHandoff,
  persistCurrentUserMessage: mocks.persistCurrentUserMessage,
}))

vi.mock('../../server/utils/persistentMemoryContext', () => ({
  buildPersistentMemoryContext: mocks.buildPersistentMemoryContext,
}))

vi.mock('../../server/utils/sharedRuntime', () => ({
  multiInstanceEnabled: mocks.multiInstanceEnabled,
}))

async function loadHandler () {
  const mod = await import('../../server/routes/api/chats/temp-ask.post')
  return mod.default as (event: unknown) => Promise<any>
}

describe('[Language/Unicode capability regression test — Issue #73] temp-ask route', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.requirePrincipal.mockResolvedValue('user-1')
    mocks.multiInstanceEnabled.mockReturnValue(false)
    mocks.persistCurrentUserMessage.mockResolvedValue({ id: 'msg-1', chatId: 'temp-1', role: 'user', sequence: 1 })
    mocks.createCurrentMessageHandoff.mockReturnValue({ actorUserId: 'user-1', chatId: 'temp-1', currentMessageId: 'msg-1' })
    mocks.buildPersistentMemoryContext.mockResolvedValue({})
    mocks.requireOwnedChat.mockResolvedValue({ chat: { id: 'temp-1', isBranch: true, parentChatId: null, topicId: null } })
    mocks.useDrizzle.mockReturnValue({
      insert: () => ({
        values: () => ({
          onConflictDoNothing: () => ({
            returning: vi.fn().mockResolvedValue([{ id: 'temp-1' }]),
          }),
        }),
      }),
      query: {
        messages: { findFirst: vi.fn().mockResolvedValue(undefined) },
      },
    })
    mocks.createUIMessageStream.mockImplementation((options) => options)
    mocks.createUIMessageStreamResponse.mockImplementation(({ stream }) => stream)
  })

  it('rejects whitespace-only text and selection before concatenation', async () => {
    mocks.readValidatedBody.mockResolvedValue({
      messages: [{ id: 'm1', role: 'user', parts: [{ type: 'text', text: '   ' }] }],
      selectedText: '  \n\u0085\t  ',
    })
    const handler = await loadHandler()
    await expect(handler({})).rejects.toMatchObject({
      options: { statusCode: 422, statusMessage: 'invalid_query' },
    })
    expect(mocks.persistCurrentUserMessage).not.toHaveBeenCalled()
  })

  it('omits selection marker when selectedText is whitespace-only', async () => {
    mocks.readValidatedBody.mockResolvedValue({
      messages: [{ id: 'm1', role: 'user', parts: [{ type: 'text', text: '第一季度营收是多少？' }] }],
      selectedText: '   ',
    })
    mocks.agentFetch.mockResolvedValue({
      ok: true,
      json: async () => ({
        response: {
          status: 'success',
          answer: '第一季度营收为 100 万元。',
          citations: [],
          evidence_provenance: { schema_version: 'evidence.provenance.v1', complete: true, dependencies: [] },
        },
      }),
    })
    mocks.appendMessage.mockResolvedValue({
      id: 'ans-1',
      parts: [{ type: 'text', text: '第一季度营收为 100 万元。' }],
    })

    const handler = await loadHandler()
    await handler({})
    const sentBody = JSON.parse(mocks.agentFetch.mock.calls[0]![1].body)
    expect(sentBody.query).toBe('第一季度营收是多少？')
    expect(sentBody.query).not.toContain('User-selected phrase')
  })

  it('localizes single-instance !response.ok while preserving status code and ASCII statusMessage', async () => {
    mocks.readValidatedBody.mockResolvedValue({
      messages: [{ id: 'm1', role: 'user', parts: [{ type: 'text', text: '这个指标怎么计算？' }] }],
      selectedText: 'EBITDA',
    })
    mocks.agentFetch.mockResolvedValue({ ok: false, status: 503 })

    const handler = await loadHandler()
    await expect(handler({})).rejects.toMatchObject({
      options: {
        statusCode: 503,
        statusMessage: 'agent_unavailable',
        message: expect.stringContaining('不可用'),
      },
    })
  })

  it('handles single-instance no_relevant_context without persisting and localizes in Chinese', async () => {
    mocks.readValidatedBody.mockResolvedValue({
      messages: [{ id: 'm1', role: 'user', parts: [{ type: 'text', text: '这个配置项的作用是什么？' }] }],
      selectedText: 'max_retries',
    })
    mocks.agentFetch.mockResolvedValue({
      ok: true,
      json: async () => ({
        response: {
          status: 'no_relevant_context',
          answer: '',
          citations: [],
          evidence_provenance: { schema_version: 'evidence.provenance.v1', complete: true, dependencies: [] },
        },
      }),
    })

    const handler = await loadHandler()
    const stream = await handler({})
    const write = vi.fn()
    await stream.execute({ writer: { write } })

    expect(mocks.requireOwnedChat).toHaveBeenCalled()
    expect(mocks.assertDerivedSources).toHaveBeenCalled()
    expect(mocks.appendMessage).not.toHaveBeenCalled()
    expect(write).toHaveBeenCalledWith({
      type: 'data-answer-status',
      data: { status: 'no_relevant_context', persisted: false },
    })
    expect(write).toHaveBeenCalledWith(expect.objectContaining({
      type: 'text-delta',
      delta: expect.stringContaining('没有足够证据'),
    }))
  })

  it('localizes single-instance unverified failures with ASCII statusMessage and localized message', async () => {
    mocks.readValidatedBody.mockResolvedValue({
      messages: [{ id: 'm1', role: 'user', parts: [{ type: 'text', text: '为什么报错？' }] }],
      selectedText: 'vector_score',
    })
    mocks.agentFetch.mockResolvedValue({
      ok: true,
      json: async () => ({
        response: {
          status: 'quality_validation_failed',
          answer: '',
          citations: [],
          evidence_provenance: { schema_version: 'evidence.provenance.v1', complete: true, dependencies: [] },
        },
      }),
    })

    const handler = await loadHandler()
    await expect(handler({})).rejects.toMatchObject({
      options: {
        statusCode: 409,
        statusMessage: 'unverified_answer',
        message: expect.stringContaining('核验'),
      },
    })
  })
})
