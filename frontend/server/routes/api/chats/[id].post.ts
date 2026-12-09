import { createUIMessageStream, createUIMessageStreamResponse } from 'ai'
import { createHmac } from 'node:crypto'
import { z } from 'zod'
import { useDrizzle, tables, eq, and, inArray } from '../../../utils/drizzle'
import { defineHandler, HTTPError } from 'nitro'
import { getValidatedRouterParams, readValidatedBody, type HTTPEvent } from 'nitro/h3'
import { multiInstanceEnabled } from '../../../utils/sharedRuntime'
import { assertRuntimeWrite,emitRuntimeStage } from '../../../utils/runtimeExecution'
import { logMemoryEvent } from '../../../utils/logger'
import { agentFetch } from '../../../utils/agent-client'
import { ChatAnswerFailure, classifyAgentFailure, classifyModelFailure, prefersChineseFailureMessage, publicChatFailure, publicNoRelevantContextMessage } from '../../../utils/chatFailure'
import {
  recordAiCall,
  recordMemoryCompaction,
  recordMemoryDuration,
} from '../../../utils/metrics'
import { requireOwnedChat } from '../../../utils/chatAccess'
import { compactAfterSuccessfulAssistantPersistence } from '../../../utils/postTurnCompaction'
import { requireAttachmentAccess } from '../../../utils/attachmentAccess'
import { getOrCreateDefaultLibrary } from '../../../utils/library'
import {
  extractAttachmentSelection,
  mergeSafeAttachmentParts,
} from '../../../../shared/utils/attachmentParts'
import { canSelectAttachmentForChat } from '../../../../shared/utils/attachmentScope'
import { knowledgeBaseRetrievalEnabled, retrievalSourceSelection } from '../../../../shared/utils/chatRetrieval'
import { chatExplorationMode } from '../../../../shared/utils/chatExploration'
import { buildPersistentMemoryContext } from '../../../utils/persistentMemoryContext'
import { requireCsrf, requireTopicRole } from '../../../utils/attachmentAuth'
import { assertDerivedSources, assertSourceDependencies, evidenceProvenanceSchema, provenancePart, citationsCovered, type EvidenceProvenance } from '../../../utils/sourceAccess'
import { parseAnswerClaims, type AnswerClaim } from '../../../../shared/answerClaims'
import {
  appendMessage,
  createAssistantStreamState,
  createCurrentMessageHandoff,
  persistCurrentUserMessage,
  shouldPersistAssistantMessage
} from '../../../utils/messageLifecycle'

const uiMessageSchema = z.object({
  id: z.string().min(1),
  parts: z.array(z.unknown()),
  role: z.enum(['user', 'assistant', 'system'])
}).passthrough()

export async function prepareChatTurn(event: HTTPEvent) {
  requireCsrf(event)
  const { id } = await getValidatedRouterParams(event, z.object({ id: z.string().min(1) }).parse)
  const { actor, chat } = await requireOwnedChat(event, id, 'editor')
  const body = await readValidatedBody(event, z.object({
    model: z.string().optional(),
    messages: z.array(uiMessageSchema).min(1).max(100),
    weightMode: z.enum(['thinking', 'auto', 'fast']).optional(),
  }).parse)
  const last = body.messages.at(-1)!
  if (last.role !== 'user') throw new HTTPError({ statusCode: 400, statusMessage: 'last_message_must_be_user' })
  const query = last.parts.filter((part: any) => part?.type === 'text').map((part: any) => part.text || '').join('')
  if (!query.trim() || query.length > 16000) throw new HTTPError({ statusCode: 422, statusMessage: 'invalid_query' })
  const metadata = (last as any).metadata || {}
  const selection = extractAttachmentSelection(last.parts, metadata)
  const db = useDrizzle()
  const attachments = []
  for (const attachmentId of selection.attachmentIds) {
    const { attachment } = await requireAttachmentAccess(event, attachmentId)
    if (!canSelectAttachmentForChat(attachment, chat.id, chat.topicId)
      || (attachment.status !== 'ready' && !(attachment.status === 'needs_review' && selection.acceptedNeedsReviewIds.includes(attachment.id)))) {
      throw new HTTPError({ statusCode: 409, statusMessage: 'attachments_not_ready_or_scope_mismatch' })
    }
    attachments.push(attachment)
  }
  const safeParts = mergeSafeAttachmentParts([
    { type: 'text', text: query },
    { type: 'data-chat-preferences', data: {
      knowledge_base_retrieval_enabled: knowledgeBaseRetrievalEnabled(metadata, last.parts),
      exploration_mode: chatExplorationMode(metadata, last.parts),
    } },
  ], attachments, new Set(selection.acceptedNeedsReviewIds))
  return { actor, chat, body, last, query, metadata, selection, db, attachments, safeParts }
}

export async function executeChatTurn(event: HTTPEvent) {
  const { actor, chat, last, query, metadata, selection, db, attachments, safeParts } = await prepareChatTurn(event)
  await emitRuntimeStage('preparing')
  const current = await persistCurrentUserMessage(db, { chatId: chat.id, id: last.id, parts: safeParts })
  const handoff = createCurrentMessageHandoff(actor.userId, current)
  const existing = await db.query.messages.findFirst({ where: and(eq(tables.messages.chatId, chat.id), eq(tables.messages.requestId, current.id), eq(tables.messages.role, 'assistant')) })
  const assistantId = existing?.id || `${current.id}:assistant`
  const controller = new AbortController()
  let timedOut = false
  const timeout = setTimeout(() => { timedOut = true; controller.abort() }, 180000)
  const nodeResponse=(event as HTTPEvent & { runtime?: { node?: { res?: import('node:http').ServerResponse } } }).runtime?.node?.res
  nodeResponse?.on('close', () => {
    if (!nodeResponse.writableEnded) controller.abort()
    clearTimeout(timeout)
  })
  const state = createAssistantStreamState()
  let provenance: EvidenceProvenance | undefined
  let citations: any[] = []
  let answerClaims: AnswerClaim[] = []
  let pendingClaims: unknown = []
  let savedAssistant: typeof tables.messages.$inferSelect | undefined
  let chatTitle: string | undefined
  let reasoning = ''
  let responseStarted = false
  let liveReasoning = false
  let liveProvenance: EvidenceProvenance | undefined
  const startResponse = (writer: { write: (part: any) => void }) => {
    if (!responseStarted) {
      writer.write({ type: 'start', messageId: assistantId })
      writer.write({ type: 'text-start', id: assistantId })
      responseStarted = true
    }
  }
  let agentStatus: string | undefined
  let agentTraceId: string | undefined
  let agentErrorCode: string | undefined
  const startedAt = Date.now()
  let guardPhase = 'context'
  const stream = createUIMessageStream({
    onError: () => prefersChineseFailureMessage(query)
      ? '无法核验来源权限或证据版本，请重新登录或重试。'
      : 'The source access or evidence version could not be verified. Please sign in or retry.',
    execute: async ({ writer }) => {
      const progress = (stage: string) => writer.write({ type: 'data-run-progress', transient: true, data: { stage } } as any)
      try {
        progress('preparing')
        if (existing) {
          const { assertMessageSources, messageProvenance } = await import('../../../utils/sourceAccess')
          await assertMessageSources(actor.userId, existing)
          provenance = messageProvenance(existing.parts)
          const parts = Array.isArray(existing.parts) ? existing.parts : []
          state.assistantContent = parts.filter((part: any) => part.type === 'text').map((part: any) => part.text || '').join('')
          citations = parts.flatMap((part: any) => part.type === 'tool-rag_search' ? part.output || [] : [])
          pendingClaims = parts.find((part: any) => part.type === 'data-answer-claims')?.data || []
        } else {
          let memoryContext = await buildPersistentMemoryContext(db, handoff)
          let topicSoul: string | undefined
          let topicTitles: string[] | undefined
          if (chat.topicId) {
            await requireTopicRole(event, chat.topicId, 'viewer')
            const topic = await db.query.topics.findFirst({ where: eq(tables.topics.id, chat.topicId) })
            if (topic) {
              try {
                const proof = await assertDerivedSources(actor.userId, topic.evidenceProvenance)
                topicSoul = topic.soulContent || undefined
                topicTitles = [topic.title]
                memoryContext = {
                  ...memoryContext,
                  provenance_complete: true,
                  source_dependencies: proof.dependencies,
                }
              } catch (error) {
                if ((error as any)?.statusCode === 503) throw error
                // Stale or unproven topic cognition is excluded from model context.
              }
            }
          }
          const topicAttachments = chat.topicId ? await db.query.attachments.findMany({ where: and(
            eq(tables.attachments.topicId, chat.topicId), eq(tables.attachments.scope, 'topic'),
          ) }) : []
          const allowedIds = [...new Set([...selection.attachmentIds, ...topicAttachments.filter(item => item.status === 'ready' && !item.deletedAt).map(item => item.id)])]
          const secret = process.env.ATTACHMENT_INTERNAL_SECRET || ''
          const personalContext = process.env.PERSONAL_LIBRARY_ENABLED === 'true' && secret
            ? await getOrCreateDefaultLibrary(actor.userId).then(library => ({
              owner_user_id: actor.userId, knowledge_base_id: library.id,
              access_token: createHmac('sha256', secret).update(`${actor.userId}:${library.id}`).digest('hex'),
            })) : undefined
          progress('retrieving')
          const response = await agentFetch('/api/internal/chat/retrieval/stream', {
            method: 'POST', headers: { 'X-User-ID': actor.userId, 'X-Agent-Internal-Token': process.env.AGENT_INTERNAL_TOKEN || '' },
            body: JSON.stringify({
              query, user_id: actor.userId, session_id: chat.id, top_k: 5, stream: true, retrieval_mode: 'hybrid',
              exploration_mode: chatExplorationMode(metadata, last.parts),
              weight_mode: (chat as any).weightMode || 'thinking', topic_id: chat.topicId || undefined,
              is_first_message: handoff.currentSequence === 1,
              knowledge_base_retrieval_enabled: knowledgeBaseRetrievalEnabled(metadata, last.parts),
              retrieval_sources: retrievalSourceSelection(metadata, last.parts),
              soul_content: topicSoul, topic_titles: topicTitles,
              memory_context: memoryContext, personal_library_context: personalContext,
              attachment_context: { selected_attachment_ids: selection.attachmentIds, allowed_attachment_ids: allowedIds },
            }), signal: controller.signal,
          })
          if (!response.ok || !response.body) throw new Error('agent_unavailable')
          guardPhase = 'agent_stream'
          await emitRuntimeStage('generating')
          const reader = response.body.getReader()
          const decoder = new TextDecoder()
          let buffer = ''
          let completed = false
          const processFrame = async (frame: string) => {
            const lines = frame.split('\n')
            const eventType = lines.find(line => line.startsWith('event:'))?.slice(6).trim() || 'message'
            const value = lines.filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n')
            if (!value) return
            const data = JSON.parse(value)
            if (eventType === 'source') {
              const proof = evidenceProvenanceSchema.parse(data.evidence_provenance)
              if (!proof.complete) throw new Error('source_provenance_incomplete')
              await assertSourceDependencies(actor.userId, proof.dependencies)
              await requireOwnedChat(event, chat.id, 'editor')
              if (controller.signal.aborted) throw new Error('request_aborted')
              liveProvenance = proof
            } else if (eventType === 'answer-start') {
              state.assistantContent = ''
              writer.write({ type: 'data-answer-preview', transient: true, data: { messageId: assistantId, reset: true, phase: 'start' } } as any)
            } else if (eventType === 'answer') {
              // Quality repair may replace the streamed draft. Only this final
              // answer is persisted and released as a completed message.
              state.assistantContent = String(data.content || '')
            } else if (eventType === 'answer-claims') {
              pendingClaims = data
            } else if (eventType === 'citations') {
              if (!Array.isArray(data)) throw new Error('invalid_citations')
              citations = data.map((citation: any, index: number) => {
                if (!citation.doc_id || !citation.chunk_id || !citation.evidence_ref || !citation.content_hash) throw new Error('incomplete_citation')
                return { ...citation, index: index + 1, chunk_text: citation.snippet || '' }
              })
            } else if (eventType === 'token') {
              const delta = String(data.content || '')
              state.assistantContent += delta
              if (state.assistantContent.length > 100000) throw new Error('answer_limit')
              if (liveProvenance && delta) {
                startResponse(writer)
                writer.write({ type: 'data-answer-preview', transient: true, data: { messageId: assistantId, delta } } as any)
              }
            } else if (eventType === 'done') {
              if (typeof data.trace_id === 'string' && /^trace-[\w-]{1,80}$/.test(data.trace_id)) agentTraceId = data.trace_id
              const diagnosticCode = data.diagnostics?.error_code
              if (typeof diagnosticCode === 'string' && /^(thinking_[a-z_]{1,64}|repeated_tool_call)$/.test(diagnosticCode)) agentErrorCode = diagnosticCode
              const mode = data.diagnostics?.effective_mode ?? chat.weightMode
              const failure = classifyAgentFailure(data.status,
                mode === 'fast' && knowledgeBaseRetrievalEnabled(metadata, last.parts))
              if (failure) throw failure
              provenance = evidenceProvenanceSchema.parse(data.evidence_provenance)
              agentStatus = data.status
              chatTitle = data.chat_title
              state.agentSucceeded = data.status === 'success' || data.status === 'clarification_required'
              completed = true
            } else if (eventType === 'reasoning') {
              const delta = String(data.content || '')
              reasoning += delta
              if (liveProvenance && delta) {
                startResponse(writer)
                if (!liveReasoning) writer.write({ type: 'reasoning-start', id: assistantId })
                liveReasoning = true
                writer.write({ type: 'reasoning-delta', id: assistantId, delta })
              }
            }
            else if (eventType === 'error') throw classifyModelFailure(data.message) || new Error('agent_failed')
          }
          while (true) {
            const chunk = await reader.read()
            buffer += decoder.decode(chunk.value, { stream: !chunk.done }).replace(/\r\n/g, '\n')
            let boundary
            while ((boundary = buffer.indexOf('\n\n')) >= 0) {
              await processFrame(buffer.slice(0, boundary)); buffer = buffer.slice(boundary + 2)
            }
            if (chunk.done) { if (buffer.trim()) await processFrame(buffer); break }
          }
          if (!completed) throw new Error('incomplete_stream')
          if (!state.agentSucceeded && agentStatus !== 'no_relevant_context') throw new Error('agent_failed')
        }
        if (!provenance?.complete || !citationsCovered(provenance, citations)) throw new Error('source_provenance_incomplete')
        progress('verifying')
        guardPhase = 'current_source_check'
        state.assistantContent = state.assistantContent.replace(/^\s*\[TITLE:[^\]]*\]\s*/i, '')
        answerClaims = parseAnswerClaims(pendingClaims, state.assistantContent, citations)
        await assertSourceDependencies(actor.userId, provenance.dependencies)
        await requireOwnedChat(event, chat.id, 'editor')
        if (controller.signal.aborted) throw new Error('request_aborted')
        if (agentStatus === 'no_relevant_context') {
          writer.write({ type: 'data-answer-preview', transient: true, data: { messageId: assistantId, reset: true } } as any)
          // An abstention is a transient UI status, not a durable, sourced answer.
          // Do not expose model tokens/citations or create Memory side effects.
          const statusId = `no-context:${assistantId}`
          writer.write({ type: 'start', messageId: statusId })
          writer.write({ type: 'data-answer-status', data: { status: 'no_relevant_context', persisted: false,
            trace_id: agentTraceId, error_code: agentErrorCode } } as any)
          writer.write({ type: 'text-start', id: statusId })
          writer.write({ type: 'text-delta', id: statusId, delta: publicNoRelevantContextMessage(query) })
          writer.write({ type: 'text-end', id: statusId })
          state.assistantContent = ''
          state.streamCompleted = true
          return
        }
        if (!existing) {
          progress('persisting')
          guardPhase = 'durable_write'
          await emitRuntimeStage('persisting')
          savedAssistant = await appendMessage(db, { id: assistantId, chatId: chat.id, role: 'assistant',
            requestId: current.id, parts: [
              { type: 'text', text: state.assistantContent },
              ...(answerClaims.length ? [{ type: 'data-answer-claims', data: answerClaims }] : []),
              { type: 'tool-rag_search', state: 'output-available', toolCallId: assistantId, input: { query }, output: citations },
              provenancePart(provenance),
            ] })
        }
        // Release only a durable response whose sources still pass after the write.
        progress('verifying')
        guardPhase = 'release_check'
        await emitRuntimeStage('verifying')
        await assertSourceDependencies(actor.userId, provenance.dependencies)
        await requireOwnedChat(event, chat.id, 'editor')
        if (!responseStarted) writer.write({ type: 'start', messageId: existing?.id || savedAssistant?.id || assistantId })
        if (liveReasoning) writer.write({ type: 'reasoning-end', id: assistantId })
        else if (reasoning) {
          writer.write({ type: 'reasoning-start', id: assistantId })
          writer.write({ type: 'reasoning-delta', id: assistantId, delta: reasoning })
          writer.write({ type: 'reasoning-end', id: assistantId })
        }
        if (citations.length) {
          writer.write({ type: 'tool-input-available', toolCallId: assistantId, toolName: 'rag_search', input: { query } })
          writer.write({ type: 'tool-output-available', toolCallId: assistantId, output: citations })
        }
        writer.write({ type: 'data-evidence-provenance', data: provenance } as any)
        if (answerClaims.length) writer.write({ type: 'data-answer-claims', data: answerClaims } as any)
        writer.write({ type: 'data-answer-preview', transient: true, data: { messageId: assistantId, phase: 'complete', text: state.assistantContent } } as any)
        if (!responseStarted) writer.write({ type: 'text-start', id: assistantId })
        writer.write({ type: 'text-delta', id: assistantId, delta: state.assistantContent })
        writer.write({ type: 'text-end', id: assistantId })
        if (existing) state.agentSucceeded = true
        state.streamCompleted = true
        recordAiCall(Date.now() - startedAt, Date.now() - startedAt, Math.round(state.assistantContent.length * 0.75))
      } catch (error) {
        // Never log source bodies, request payloads, Zod input or credentials.
        console.warn('[chat_access_guard]', { phase: guardPhase,
          errorClass: error instanceof Error ? error.name : 'unknown',
          code: error instanceof Error && /^(agent_unavailable|source_provenance_incomplete|request_aborted|invalid_citations|incomplete_citation|answer_limit|agent_failed|incomplete_stream)$/.test(error.message) ? error.message : undefined,
          status: error instanceof HTTPError ? error.status : undefined })
        state.streamFailed = true
        state.assistantContent = ''
        writer.write({ type: 'data-answer-preview', transient: true, data: { messageId: assistantId, reset: true } } as any)
        if (liveReasoning) writer.write({ type: 'reasoning-end', id: assistantId })
        if (!responseStarted) writer.write({ type: 'start', messageId: assistantId })
        const failure = publicChatFailure(timedOut ? new ChatAnswerFailure('answer_timeout') : error, query)
        writer.write({ type: 'data-answer-status', data: { status: failure.status, persisted: false,
          trace_id: agentTraceId, error_code: agentErrorCode } } as any)
        writer.write({ type: 'text-start', id: 'access-error' })
        writer.write({ type: 'text-delta', id: 'access-error', delta: failure.message })
        writer.write({ type: 'text-end', id: 'access-error' })
      } finally { clearTimeout(timeout) }
    },
    onFinish: async ({ isAborted }) => {
      if (isAborted || controller.signal.aborted) state.clientAborted = true
      if (existing || !provenance?.complete || !shouldPersistAssistantMessage(state)) return
      await requireOwnedChat(event, chat.id, 'editor')
      await assertSourceDependencies(actor.userId, provenance.dependencies)
      const assistant = savedAssistant
      if (!assistant) return
      await assertRuntimeWrite(db)
      if (chatTitle && handoff.currentSequence === 1) await db.update(tables.chats).set({ title: chatTitle, evidenceProvenance: provenance }).where(eq(tables.chats.id, chat.id))
      // Topic source pools are a view of successfully saved evidence, never
      // side effects of unverified intermediate retrieval frames.
      if (chat.topicId) {
        await assertSourceDependencies(actor.userId, provenance.dependencies)
        for (const citation of citations.filter(item => item.source_type === 'knowledge')) {
          await db.insert(tables.topicDocuments).values({ topicId: chat.topicId, docId: citation.doc_id,
            title: citation.title, sourceUrl: citation.source_url || null, snippet: citation.snippet || '',
          }).onConflictDoNothing()
        }
      }
      const compact = async () => {
        const started = Date.now()
        try {
          const outcome = await compactAfterSuccessfulAssistantPersistence(db, handoff)
          recordMemoryCompaction(outcome === 'applied' ? 'success' : 'skipped')
        } catch {
          recordMemoryCompaction('failed')
        } finally {
          recordMemoryDuration('compaction', Date.now() - started)
        }
      }
      if (typeof event.waitUntil === 'function') event.waitUntil(compact())
      else await compact()
    },
  })
  return createUIMessageStreamResponse({ stream })
}

export default defineHandler(async event => {
  if (multiInstanceEnabled()) {
    const { submitChatRun } = await import('../../../utils/runtimeChat')
    return Response.json(await submitChatRun(event), { status: 202 })
  }
  return executeChatTurn(event)
})
