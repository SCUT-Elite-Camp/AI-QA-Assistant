// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { createResumableChatFetch } from '../src/utils/resumableChat'
import activeChatRun from '../server/routes/api/chats/[id]/runs/active.get'

const activeRunMocks = vi.hoisted(() => ({
  query: vi.fn(),
  requireOwnedChat: vi.fn(),
}))

vi.mock('nitro', () => ({ defineHandler: (handler: unknown) => handler }))
vi.mock('nitro/h3', () => ({ getRouterParam: () => 'chat-resume-zh' }))
vi.mock('../server/utils/chatAccess', () => ({ requireOwnedChat: activeRunMocks.requireOwnedChat }))
vi.mock('../server/utils/sharedRuntime', () => ({
  multiInstanceEnabled: () => true,
  runtimePool: () => ({ query: activeRunMocks.query }),
}))

function sseResponse(frames: string[]): Response {
  return new Response(new ReadableStream({
    start(controller) {
      for (const frame of frames) controller.enqueue(new TextEncoder().encode(frame))
      controller.close()
    },
  }))
}

function runEventFrame(runId: string, seq: number, type: string, status: string): string {
  return `id: v1:chat_run:${runId}:1:${seq}\nevent: ${type}\ndata: ${JSON.stringify({
    resource_id: runId,
    seq,
    type,
    payload: { status },
  })}\n\n`
}

function parseStreamFrames(raw: string): any[] {
  return raw
    .split('\n\n')
    .map(block => block.trim())
    .filter(Boolean)
    .flatMap(block => block.split('\n').filter(line => line.startsWith('data:')).map(line => line.slice(5).trim()))
    .filter(data => data && data !== '[DONE]')
    .map(data => JSON.parse(data))
}

describe('[Language/Unicode capability regression test — Issue #73] createResumableChatFetch', () => {
  it('restores language from the authorized active run after a reload with no request body', async () => {
    const route = '/api/chats/chat-resume-zh/runs/active'
    const runId = 'run-resume-zh'
    const query = '第一季度现金流是多少？'
    activeRunMocks.requireOwnedChat.mockResolvedValue({
      actor: { userId: 'owner-1' }, chat: { id: 'chat-resume-zh' },
    })
    activeRunMocks.query.mockResolvedValue({
      rows: [{
        id: runId,
        request_json: JSON.stringify({ messages: [{ parts: [{ type: 'text', text: query }] }] }),
      }],
    })
    const event = {} as Parameters<typeof activeChatRun>[0]
    const fetcher: typeof fetch = async (input) => {
      const url = String(input)
      if (url === route) {
        const accepted = await activeChatRun(event)
        expect(accepted).toEqual({ run_id: runId, response_language: 'zh' })
        return Response.json(accepted)
      }
      if (url.endsWith('/events')) return sseResponse([runEventFrame(runId, 1, 'run.completed', 'completed')])
      if (url.endsWith('/result')) return Response.json({ status: 'no_relevant_context', message: null })
      throw new Error('unexpected URL: ' + url)
    }

    const response = await createResumableChatFetch(true, fetcher)(route, { method: 'GET' })
    const frames = parseStreamFrames(await response.text())
    expect(activeRunMocks.requireOwnedChat).toHaveBeenCalledWith(event, 'chat-resume-zh', 'viewer')
    expect(activeRunMocks.query).toHaveBeenCalledWith(expect.stringContaining('actor_id=$2'), ['chat-resume-zh', 'owner-1'])
    expect(frames).toContainEqual({ type: 'data-answer-status', data: { status: 'no_relevant_context', persisted: false } })
    expect(frames).toContainEqual(expect.objectContaining({ type: 'text-delta', delta: expect.stringContaining('没有足够证据') }))
  })

  it('emits localized Chinese text-delta and persisted=false for ordinary multi-instance no_relevant_context', async () => {
    const fetcher = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/api/chats/chat-zh')) {
        return Response.json({ run_id: 'run-zh-1', actor_scope: 'actor-1' }, { status: 202 })
      }
      if (url.endsWith('/api/chat-runs/run-zh-1/events')) {
        return sseResponse([runEventFrame('run-zh-1', 1, 'run.completed', 'completed')])
      }
      if (url.endsWith('/api/chat-runs/run-zh-1/result')) {
        return Response.json({ status: 'no_relevant_context', message: null })
      }
      throw new Error(`unexpected URL: ${url}`)
    }) as unknown as typeof fetch

    const resumableFetch = createResumableChatFetch(true, fetcher)
    const response = await resumableFetch('/api/chats/chat-zh', {
      method: 'POST',
      body: JSON.stringify({
        messages: [{ id: 'u1', role: 'user', parts: [{ type: 'text', text: '第一季度现金流是多少？' }] }],
      }),
    })
    const frames = parseStreamFrames(await response.text())

    expect(frames).toContainEqual({
      type: 'data-answer-status',
      data: { status: 'no_relevant_context', persisted: false },
    })
    expect(frames).toContainEqual(expect.objectContaining({
      type: 'text-delta',
      delta: expect.stringContaining('没有足够证据'),
    }))
  })

  it('emits localized Chinese text-delta and data-temp-chat for multi-instance selection Q&A no_relevant_context', async () => {
    const fetcher = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/api/chats/temp-ask')) {
        return Response.json({
          run_id: 'run-sel-1',
          actor_scope: 'actor-1',
          chat_id: 'selection-abc',
          temporary: true,
          current_message_id: 'm1',
        }, { status: 202 })
      }
      if (url.endsWith('/api/chat-runs/run-sel-1/events')) {
        return sseResponse([runEventFrame('run-sel-1', 1, 'run.completed', 'completed')])
      }
      if (url.endsWith('/api/chat-runs/run-sel-1/result')) {
        return Response.json({ status: 'no_relevant_context', message: null })
      }
      throw new Error(`unexpected URL: ${url}`)
    }) as unknown as typeof fetch

    const resumableFetch = createResumableChatFetch(true, fetcher)
    const response = await resumableFetch('/api/chats/temp-ask', {
      method: 'POST',
      body: JSON.stringify({
        selectedText: 'vector_score',
        messages: [{ id: 'm1', role: 'user', parts: [{ type: 'text', text: '这个字段是什么意思？' }] }],
      }),
    })
    const frames = parseStreamFrames(await response.text())

    expect(frames).toContainEqual({
      type: 'data-temp-chat',
      data: { chatId: 'selection-abc', messageIds: ['m1'] },
    })
    expect(frames).toContainEqual({
      type: 'data-answer-status',
      data: { status: 'no_relevant_context', persisted: false },
    })
    expect(frames).toContainEqual(expect.objectContaining({
      type: 'text-delta',
      delta: expect.stringContaining('没有足够证据'),
    }))
  })

  it('emits English text-delta for English multi-instance no_relevant_context', async () => {
    const fetcher = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/api/chats/chat-en')) {
        return Response.json({ run_id: 'run-en-1', actor_scope: 'actor-1' }, { status: 202 })
      }
      if (url.endsWith('/api/chat-runs/run-en-1/events')) {
        return sseResponse([runEventFrame('run-en-1', 1, 'run.completed', 'completed')])
      }
      if (url.endsWith('/api/chat-runs/run-en-1/result')) {
        return Response.json({ status: 'no_relevant_context', message: null })
      }
      throw new Error(`unexpected URL: ${url}`)
    }) as unknown as typeof fetch

    const resumableFetch = createResumableChatFetch(true, fetcher)
    const response = await resumableFetch('/api/chats/chat-en', {
      method: 'POST',
      body: JSON.stringify({
        messages: [{ id: 'u1', role: 'user', parts: [{ type: 'text', text: 'What is Q1 cash flow?' }] }],
      }),
    })
    const frames = parseStreamFrames(await response.text())

    expect(frames).toContainEqual({
      type: 'data-answer-status',
      data: { status: 'no_relevant_context', persisted: false },
    })
    expect(frames).toContainEqual(expect.objectContaining({
      type: 'text-delta',
      delta: expect.stringContaining('does not contain enough evidence'),
    }))
  })

  it('localizes multi-instance failed runs and 403/409 result errors without reconnect loops', async () => {
    const failedFetcher = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/api/chats/chat-fail-zh')) {
        return Response.json({ run_id: 'run-fail-zh', actor_scope: 'actor-1' }, { status: 202 })
      }
      if (url.endsWith('/api/chat-runs/run-fail-zh/events')) {
        return sseResponse([runEventFrame('run-fail-zh', 1, 'run.failed', 'failed')])
      }
      throw new Error(`unexpected URL: ${url}`)
    }) as unknown as typeof fetch

    const failedRes = await createResumableChatFetch(true, failedFetcher)('/api/chats/chat-fail-zh', {
      method: 'POST',
      body: JSON.stringify({
        messages: [{ id: 'u1', role: 'user', parts: [{ type: 'text', text: '为什么检索失败？' }] }],
      }),
    })
    const failedFrames = parseStreamFrames(await failedRes.text())
    expect(failedFetcher).toHaveBeenCalledTimes(2)
    expect(failedFrames).toContainEqual({
      type: 'data-answer-status',
      data: { status: 'failed', persisted: false },
    })
    expect(failedFrames).toContainEqual({
      type: 'error',
      errorText: expect.stringContaining('未能完成处理'),
    })

    const forbiddenResultFetcher = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/api/chats/chat-403-zh')) {
        return Response.json({ run_id: 'run-403-zh', actor_scope: 'actor-1' }, { status: 202 })
      }
      if (url.endsWith('/api/chat-runs/run-403-zh/events')) {
        return sseResponse([runEventFrame('run-403-zh', 1, 'run.completed', 'completed')])
      }
      if (url.endsWith('/api/chat-runs/run-403-zh/result')) {
        return new Response(null, { status: 403 })
      }
      throw new Error(`unexpected URL: ${url}`)
    }) as unknown as typeof fetch

    const forbiddenRes = await createResumableChatFetch(true, forbiddenResultFetcher)('/api/chats/chat-403-zh', {
      method: 'POST',
      body: JSON.stringify({
        messages: [{ id: 'u1', role: 'user', parts: [{ type: 'text', text: '这个结果还在吗？' }] }],
      }),
    })
    const forbiddenFrames = parseStreamFrames(await forbiddenRes.text())
    expect(forbiddenResultFetcher).toHaveBeenCalledTimes(3)
    expect(forbiddenFrames).toContainEqual({
      type: 'error',
      errorText: expect.stringContaining('回答结果不可用'),
    })
  })
})
