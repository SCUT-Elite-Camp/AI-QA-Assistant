import { getActiveSnapshot, readTailMessages, type MemorySnapshotDto, type TailMessageDto } from './memoryRepository'
import { memoryContextInputSchema, type MemoryContextInput } from './memoryContract'
import type { CurrentMessageHandoff } from './messageLifecycle'
import type { useDrizzle } from './drizzle'
import { assertMessageSources, assertSourceDependencies, messageProvenance } from './sourceAccess'

type Database = NonNullable<ReturnType<typeof useDrizzle>>

function partsToText (parts: unknown): string {
  if (typeof parts === 'string') return parts
  if (!Array.isArray(parts)) return ''

  return parts
    .map((part) => {
      if (typeof part === 'string') return part
      if (part && typeof part === 'object' && typeof (part as { text?: unknown }).text === 'string') {
        return (part as { text: string }).text
      }
      return ''
    })
    .join('')
}

export function createPersistentMemoryContext (
  handoff: CurrentMessageHandoff,
  snapshot: MemorySnapshotDto | undefined,
  tail: TailMessageDto[]
): MemoryContextInput {
  return memoryContextInputSchema.parse({
    actor: {
      user_id: handoff.actorUserId,
      authenticated: true
    },
    chat_id: handoff.chatId,
    revision: handoff.historyRevision,
    current_message_id: handoff.currentMessageId,
    current_sequence: handoff.currentSequence,
    snapshot: snapshot
      ? {
          id: snapshot.id,
          version: snapshot.version,
          revision: snapshot.historyRevision,
          covered_to_sequence: snapshot.coveredToSequence,
          summary: snapshot.summary,
          source_dependencies: snapshot.evidenceProvenance?.dependencies ?? [],
          provenance_complete: snapshot.evidenceProvenance?.complete ?? false,
        }
      : null,
    tail: tail
      .filter(message => message.id !== handoff.currentMessageId)
      .map(message => ({
        id: message.id,
        sequence: message.sequence,
        revision: message.historyRevision,
        role: message.role,
        content: partsToText(message.parts),
        source_dependencies: messageProvenance(message.parts)?.dependencies ?? [],
        provenance_complete: messageProvenance(message.parts)?.complete ?? false,
      }))
  })
}

/** The BFF is the only component that reads persistent Memory records. */
export async function buildPersistentMemoryContext (
  db: Database,
  handoff: CurrentMessageHandoff
): Promise<MemoryContextInput> {
  const memoryInput = {
    actorUserId: handoff.actorUserId,
    chatId: handoff.chatId,
    historyRevision: handoff.historyRevision
  }
  // Legacy snapshots have no dependency provenance. Do not promote
  // them to trusted context merely because they were previously saved.
  const candidateSnapshot = await getActiveSnapshot(db, memoryInput)
  let snapshot: MemorySnapshotDto | undefined
  if (candidateSnapshot?.evidenceProvenance?.complete &&
      candidateSnapshot.coveredToSequence < handoff.currentSequence) {
    try {
      await assertSourceDependencies(handoff.actorUserId, candidateSnapshot.evidenceProvenance.dependencies)
      snapshot = candidateSnapshot
    } catch { /* quarantine */ }
  }

  const trustedTail: TailMessageDto[] = []
  const afterSequence = snapshot?.coveredToSequence ?? 0
  let beforeSequence = handoff.currentSequence
  const pageSize = 24
  const maxPages = 3
  for (let page = 0; page < maxPages && beforeSequence > afterSequence && trustedTail.length < pageSize; page++) {
    const candidates = await readTailMessages(db, {
      ...memoryInput, afterSequence, beforeSequence, newestFirst: true, limit: pageSize,
    })
    for (const message of candidates) {
      if (message.id === handoff.currentMessageId ||
          (message.role !== 'user' && message.role !== 'assistant') ||
          !partsToText(message.parts).trim()) continue
      try {
        await assertMessageSources(handoff.actorUserId, message)
        trustedTail.push(message)
      } catch { /* never replay denied or unknown content */ }
      if (trustedTail.length === pageSize) break
    }
    if (candidates.length < pageSize) break
    beforeSequence = candidates[candidates.length - 1]!.sequence
  }
  return createPersistentMemoryContext(handoff, snapshot, trustedTail.reverse())
}
