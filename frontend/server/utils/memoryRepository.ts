import { and, asc, desc, eq, gt, inArray, lt, sql } from 'drizzle-orm'
import type {
  MemorySnapshotStatus
} from '../database/schema'
import { tables, useDrizzle } from './drizzle'
import type { EvidenceProvenance } from './sourceAccess'
import { cacheFlag,readContentCache,writeContentCache } from './contentCache'

type Database = Pick<ReturnType<typeof useDrizzle>, 'select'|'insert'|'update'|'delete'|'query'|'transaction'>
type MemorySnapshotRecord = typeof tables.memorySnapshots.$inferSelect
type MessageRecord = typeof tables.messages.$inferSelect

export interface MemorySnapshotDto {
  evidenceProvenance?: EvidenceProvenance | null
  archivedAt: Date | null
  chatId: string
  coveredFromMessageId: string
  coveredFromSequence: number
  coveredToMessageId: string
  coveredToSequence: number
  createdAt: Date
  historyRevision: number
  id: string
  status: MemorySnapshotStatus
  summary: string
  version: number
}

export interface TailMessageDto {
  createdAt: Date
  historyRevision: number
  id: string
  parts: MessageRecord['parts']
  role: MessageRecord['role']
  sequence: number
}

export class MemoryRepositoryError extends Error {
  constructor(
    readonly code: 'chat_not_found',
    message: string
  ) {
    super(message)
    this.name = 'MemoryRepositoryError'
  }
}

export interface ReadMemoryInput {
  actorUserId: string
  chatId: string
  historyRevision: number
}

export interface ReadTailInput extends ReadMemoryInput {
  afterSequence: number
  beforeSequence?: number
  newestFirst?: boolean
  limit: number
}

export interface WriteSnapshotInput extends ReadMemoryInput {
  evidenceProvenance?: EvidenceProvenance | null
  coveredFromMessageId: string
  coveredFromSequence: number
  coveredToMessageId: string
  coveredToSequence: number
  summary: string
  version: number
}

export interface ArchiveSnapshotInput extends ReadMemoryInput {
  now?: Date
  version: number
}

export interface ApplyCompactionPlanInput extends ReadMemoryInput {
  expectedActiveSnapshot: {
    id: string
    version: number
  } | null
  newSnapshot: Omit<WriteSnapshotInput, 'actorUserId' | 'chatId' | 'historyRevision' | 'version'>
  now?: Date
}

export type ApplyCompactionPlanResult =
  | { outcome: 'applied', snapshot: MemorySnapshotDto }
  | { outcome: 'conflict' }

export interface DeleteMemoryByChatInput {
  actorUserId: string
  chatId: string
}

export interface TruncateHistoryAndInvalidateMemoryInput {
  actorUserId: string
  chatId: string
  messageId: string
  now?: Date
  type: 'edit' | 'regenerate'
}

export interface TruncateHistoryAndInvalidateMemoryResult {
  deletedMessageIds: string[]
  historyRevision: number
}

/** A client-facing mutation error with the route's established HTTP semantics. */
export class HistoryMutationError extends Error {
  constructor(
    readonly statusCode: 400 | 404 | 409,
    message: string
  ) {
    super(message)
    this.name = 'HistoryMutationError'
  }
}

function toMemorySnapshotDto(snapshot: MemorySnapshotRecord): MemorySnapshotDto {
  return {
    evidenceProvenance: snapshot.evidenceProvenance,
    archivedAt: snapshot.archivedAt,
    chatId: snapshot.chatId,
    coveredFromMessageId: snapshot.coveredFromMessageId,
    coveredFromSequence: snapshot.coveredFromSequence,
    coveredToMessageId: snapshot.coveredToMessageId,
    coveredToSequence: snapshot.coveredToSequence,
    createdAt: snapshot.createdAt,
    historyRevision: snapshot.historyRevision,
    id: snapshot.id,
    status: snapshot.status,
    summary: snapshot.summary,
    version: snapshot.version
  }
}

function toTailMessageDto(message: MessageRecord): TailMessageDto {
  return {
    createdAt: message.createdAt,
    historyRevision: message.historyRevision,
    id: message.id,
    parts: message.parts,
    role: message.role,
    sequence: message.sequence
  }
}

function validateTailWindow(input: ReadTailInput): void {
  if (!Number.isSafeInteger(input.afterSequence) || input.afterSequence < 0) {
    throw new RangeError('afterSequence must be a non-negative safe integer')
  }
  if (input.beforeSequence !== undefined && (!Number.isSafeInteger(input.beforeSequence) || input.beforeSequence <= input.afterSequence)) {
    throw new RangeError('beforeSequence must be an integer greater than afterSequence')
  }
  if (!Number.isSafeInteger(input.limit) || input.limit <= 0) {
    throw new RangeError('limit must be a positive safe integer')
  }
}

async function requireOwnedChat(db: Database, actorUserId: string, chatId: string) {
  const chat = await db.select({ id: tables.chats.id })
    .from(tables.chats)
    .where(and(
      eq(tables.chats.id, chatId),
      eq(tables.chats.userId, actorUserId)
    ))
    .limit(1)

  if (!chat[0]) {
    throw new MemoryRepositoryError('chat_not_found', 'Chat not found')
  }
}

export async function getActiveSnapshot(
  db: Database,
  input: ReadMemoryInput
): Promise<MemorySnapshotDto | undefined> {
  await requireOwnedChat(db, input.actorUserId, input.chatId)

  if(cacheFlag('MEMORY_CACHE_ENABLED')){
    const [head]=await db.select({id:tables.memorySnapshots.id,version:tables.memorySnapshots.version})
      .from(tables.memorySnapshots).where(and(eq(tables.memorySnapshots.userId,input.actorUserId),eq(tables.memorySnapshots.chatId,input.chatId),eq(tables.memorySnapshots.historyRevision,input.historyRevision),eq(tables.memorySnapshots.status,'ACTIVE')))
      .orderBy(desc(tables.memorySnapshots.version)).limit(1)
    if(!head)return undefined
    const identity=memoryCacheIdentity(input,{snapshotId:head.id,version:head.version})
    const [cached]=await readContentCache<MemorySnapshotDto>('memory',[identity])
    if(cached && cached.id===head.id && cached.chatId===input.chatId && cached.historyRevision===input.historyRevision && cached.version===head.version && cached.status==='ACTIVE')return {...cached,createdAt:new Date(cached.createdAt),archivedAt:cached.archivedAt?new Date(cached.archivedAt):null}
    const [record]=await db.select().from(tables.memorySnapshots).where(and(eq(tables.memorySnapshots.id,head.id),eq(tables.memorySnapshots.status,'ACTIVE'))).limit(1)
    if(!record)return undefined
    const dto=toMemorySnapshotDto(record)
    await writeContentCache('memory',[{identity,value:dto}],memoryCacheTtl())
    return dto
  }

  const snapshots = await db.select()
    .from(tables.memorySnapshots)
    .where(and(
      eq(tables.memorySnapshots.userId, input.actorUserId),
      eq(tables.memorySnapshots.chatId, input.chatId),
      eq(tables.memorySnapshots.historyRevision, input.historyRevision),
      eq(tables.memorySnapshots.status, 'ACTIVE')
    ))
    .orderBy(desc(tables.memorySnapshots.version))
    .limit(1)

  return snapshots[0] ? toMemorySnapshotDto(snapshots[0]) : undefined
}

export async function readTailMessages(
  db: Database,
  input: ReadTailInput
): Promise<TailMessageDto[]> {
  validateTailWindow(input)
  await requireOwnedChat(db, input.actorUserId, input.chatId)

  const scope = and(
    eq(tables.messages.chatId, input.chatId),
    eq(tables.messages.historyRevision, input.historyRevision),
    gt(tables.messages.sequence, input.afterSequence),
    input.beforeSequence === undefined ? undefined : lt(tables.messages.sequence, input.beforeSequence)
  )
  const order = input.newestFirst ? desc(tables.messages.sequence) : asc(tables.messages.sequence)
  if(cacheFlag('MEMORY_CACHE_ENABLED')){
    // Read current IDs/order, not cached ownership or a cached history list.
    // Immutable records survive new turns; only new/missing bodies hit SQL.
    const heads=await db.select({id:tables.messages.id,sequence:tables.messages.sequence,role:tables.messages.role})
      .from(tables.messages).where(scope)
      .orderBy(order).limit(input.limit)
    const identities=heads.map(head=>memoryCacheIdentity(input,{messageId:head.id,sequence:head.sequence}))
    const cached=await readContentCache<TailMessageDto>('memory',identities)
    const valid=(value:TailMessageDto|undefined,index:number)=>value && value.id===heads[index]!.id && value.sequence===heads[index]!.sequence && value.role===heads[index]!.role && value.historyRevision===input.historyRevision
    const missing=heads.filter((_,index)=>!valid(cached[index],index)).map(head=>head.id)
    const loaded=missing.length?await db.select().from(tables.messages).where(and(eq(tables.messages.chatId,input.chatId),eq(tables.messages.historyRevision,input.historyRevision),inArray(tables.messages.id,missing))):[]
    const byId=new Map(loaded.map(record=>[record.id,toTailMessageDto(record)]))
    const writes:{identity:unknown,value:TailMessageDto}[]=[]
    const result=heads.flatMap((head,index)=>{
      if(valid(cached[index],index))return [{...cached[index]!,createdAt:new Date(cached[index]!.createdAt)}]
      const value=byId.get(head.id)
      if(!value)return []
      writes.push({identity:identities[index],value});return [value]
    })
    await writeContentCache('memory',writes,memoryCacheTtl())
    return result
  }

  const messages = await db.select()
    .from(tables.messages)
    .where(scope)
    .orderBy(order)
    .limit(input.limit)

  return messages.map(toTailMessageDto)
}

function memoryCacheIdentity(input:ReadMemoryInput,record:unknown){
  return {store:process.env.DATABASE_URL || process.env.TURSO_DATABASE_URL || process.cwd(),actor:input.actorUserId,chat:input.chatId,revision:input.historyRevision,record}
}
function memoryCacheTtl(){return Number(process.env.MEMORY_CACHE_TTL_SECONDS || 300)}

/** Read all current-revision messages for an internal compaction plan. */
export async function readRevisionMessages(
  db: Database,
  input: ReadMemoryInput
): Promise<TailMessageDto[]> {
  await requireOwnedChat(db, input.actorUserId, input.chatId)

  const messages = await db.select()
    .from(tables.messages)
    .where(and(
      eq(tables.messages.chatId, input.chatId),
      eq(tables.messages.historyRevision, input.historyRevision)
    ))
    .orderBy(asc(tables.messages.sequence))

  return messages.map(toTailMessageDto)
}

export async function archiveSnapshot(
  db: Database,
  input: ArchiveSnapshotInput
): Promise<MemorySnapshotDto | undefined> {
  return db.transaction(async (tx) => {
    await requireOwnedChat(tx, input.actorUserId, input.chatId)

    const archived = await tx.update(tables.memorySnapshots)
      .set({
        archivedAt: input.now ?? new Date(),
        status: 'ARCHIVED'
      })
      .where(and(
        eq(tables.memorySnapshots.userId, input.actorUserId),
        eq(tables.memorySnapshots.chatId, input.chatId),
        eq(tables.memorySnapshots.historyRevision, input.historyRevision),
        eq(tables.memorySnapshots.version, input.version),
        eq(tables.memorySnapshots.status, 'ACTIVE')
      ))
      .returning()

    return archived[0] ? toMemorySnapshotDto(archived[0]) : undefined
  })
}

export async function writeSnapshot(
  db: Database,
  input: WriteSnapshotInput
): Promise<MemorySnapshotDto> {
  return db.transaction(async (tx) => {
    await requireOwnedChat(tx, input.actorUserId, input.chatId)

    const inserted = await tx.insert(tables.memorySnapshots)
      .values({
        chatId: input.chatId,
        coveredFromMessageId: input.coveredFromMessageId,
        coveredFromSequence: input.coveredFromSequence,
        coveredToMessageId: input.coveredToMessageId,
        coveredToSequence: input.coveredToSequence,
        historyRevision: input.historyRevision,
        status: 'ACTIVE',
        summary: input.summary,
        evidenceProvenance: input.evidenceProvenance ?? null,
        userId: input.actorUserId,
        version: input.version
      })
      .returning()

    const snapshot = inserted[0]
    if (!snapshot) {
      throw new Error('Snapshot insert did not return a row')
    }

    return toMemorySnapshotDto(snapshot)
  })
}

class CompactionConflictError extends Error {
  constructor () {
    super('The active Snapshot changed before the compaction plan could be applied')
  }
}

function isDatabaseBusyError (error: unknown): boolean {
  return typeof error === 'object'
    && error !== null
    && 'code' in error
    && (error as { code?: unknown }).code === 'SQLITE_BUSY'
}

/**
 * Atomically archive the expected ACTIVE Snapshot and create its successor.
 * A stale plan never changes the database and can be retried from a fresh read.
 */
export async function applyCompactionPlan(
  db: Database,
  input: ApplyCompactionPlanInput
): Promise<ApplyCompactionPlanResult> {
  try {
    return await db.transaction(async (tx) => {
      await requireOwnedChat(tx, input.actorUserId, input.chatId)
      const archivedAt = input.now ?? new Date()
      const nextVersion = input.expectedActiveSnapshot
        ? input.expectedActiveSnapshot.version + 1
        : 1

      if (input.expectedActiveSnapshot) {
        const archived = await tx.update(tables.memorySnapshots)
          .set({ archivedAt, status: 'ARCHIVED' })
          .where(and(
            eq(tables.memorySnapshots.id, input.expectedActiveSnapshot.id),
            eq(tables.memorySnapshots.userId, input.actorUserId),
            eq(tables.memorySnapshots.chatId, input.chatId),
            eq(tables.memorySnapshots.historyRevision, input.historyRevision),
            eq(tables.memorySnapshots.version, input.expectedActiveSnapshot.version),
            eq(tables.memorySnapshots.status, 'ACTIVE')
          ))
          .returning({ id: tables.memorySnapshots.id })
        if (!archived[0]) throw new CompactionConflictError()
      } else {
        const active = await tx.select({ id: tables.memorySnapshots.id })
          .from(tables.memorySnapshots)
          .where(and(
            eq(tables.memorySnapshots.userId, input.actorUserId),
            eq(tables.memorySnapshots.chatId, input.chatId),
            eq(tables.memorySnapshots.historyRevision, input.historyRevision),
            eq(tables.memorySnapshots.status, 'ACTIVE')
          ))
          .limit(1)
        if (active[0]) throw new CompactionConflictError()
      }

      const inserted = await tx.insert(tables.memorySnapshots)
        .values({
          chatId: input.chatId,
          coveredFromMessageId: input.newSnapshot.coveredFromMessageId,
          coveredFromSequence: input.newSnapshot.coveredFromSequence,
          coveredToMessageId: input.newSnapshot.coveredToMessageId,
          coveredToSequence: input.newSnapshot.coveredToSequence,
          historyRevision: input.historyRevision,
          status: 'ACTIVE',
          summary: input.newSnapshot.summary,
          evidenceProvenance: input.newSnapshot.evidenceProvenance ?? null,
          userId: input.actorUserId,
          version: nextVersion
        })
        .onConflictDoNothing()
        .returning()
      if (!inserted[0]) throw new CompactionConflictError()

      return { outcome: 'applied', snapshot: toMemorySnapshotDto(inserted[0]) }
    })
  } catch (error) {
    if (error instanceof CompactionConflictError || isDatabaseBusyError(error)) {
      return { outcome: 'conflict' }
    }
    throw error
  }
}

/**
 * Deletes the mutable suffix and invalidates all Memory derived from the old
 * revision in one transaction. Snapshot rows deliberately remain as historical
 * records; every resolver is scoped to the chat's newly advanced revision.
 */
export async function truncateHistoryAndInvalidateMemory(
  db: Database,
  input: TruncateHistoryAndInvalidateMemoryInput
): Promise<TruncateHistoryAndInvalidateMemoryResult> {
  return db.transaction(async (tx) => {
    const chatRows = await tx.select({
      historyRevision: tables.chats.historyRevision,
      nextMessageSequence: tables.chats.nextMessageSequence
    })
      .from(tables.chats)
      .where(and(
        eq(tables.chats.id, input.chatId),
        eq(tables.chats.userId, input.actorUserId)
      ))
      .limit(1)
    const chat = chatRows[0]
    if (!chat) {
      throw new HistoryMutationError(404, 'Chat not found')
    }

    const messages = await tx.select({
      id: tables.messages.id,
      role: tables.messages.role,
      sequence: tables.messages.sequence
    })
      .from(tables.messages)
      .where(eq(tables.messages.chatId, input.chatId))
      .orderBy(asc(tables.messages.sequence))

    const targetIndex = messages.findIndex(message => message.id === input.messageId)
    if (targetIndex === -1) {
      throw new HistoryMutationError(404, 'Message not found')
    }

    const target = messages[targetIndex]!
    if (input.type === 'edit' && target.role !== 'user') {
      throw new HistoryMutationError(400, 'Can only edit user messages')
    }
    if (input.type === 'regenerate' && target.role !== 'assistant') {
      throw new HistoryMutationError(400, 'Can only regenerate assistant messages')
    }

    const startIndex = input.type === 'edit' ? targetIndex + 1 : targetIndex
    const deletedMessageIds = messages.slice(startIndex).map(message => message.id)
    if (deletedMessageIds.length > 0) {
      await tx.delete(tables.messages)
        .where(and(
          eq(tables.messages.chatId, input.chatId),
          inArray(tables.messages.id, deletedMessageIds)
        ))
    }

    const updated = await tx.update(tables.chats)
      .set({ historyRevision: sql`${tables.chats.historyRevision} + 1` })
      .where(and(
        eq(tables.chats.id, input.chatId),
        eq(tables.chats.userId, input.actorUserId),
        eq(tables.chats.historyRevision, chat.historyRevision),
        // An append allocates a sequence in the same chat. If it raced this
        // mutation, roll back the deletion rather than leave
        // a newly appended old-revision message outside the new lineage.
        eq(tables.chats.nextMessageSequence, chat.nextMessageSequence)
      ))
      .returning({ historyRevision: tables.chats.historyRevision })
    const nextChat = updated[0]
    if (!nextChat) {
      throw new HistoryMutationError(409, 'Chat history changed; retry the mutation')
    }

    return {
      deletedMessageIds,
      historyRevision: nextChat.historyRevision
    }
  })
}

export async function deleteMemoryByChat(
  db: Database,
  input: DeleteMemoryByChatInput
): Promise<{ deletedSnapshotCount: number }> {
  return db.transaction(async (tx) => {
    await requireOwnedChat(tx, input.actorUserId, input.chatId)

    const deletedSnapshots = await tx.delete(tables.memorySnapshots)
      .where(and(
        eq(tables.memorySnapshots.userId, input.actorUserId),
        eq(tables.memorySnapshots.chatId, input.chatId)
      ))
      .returning({ id: tables.memorySnapshots.id })

    return {
      deletedSnapshotCount: deletedSnapshots.length
    }
  })
}
