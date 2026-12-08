import { beforeEach, describe, expect, it, vi } from 'vitest'

const remote = vi.hoisted(() => ({ json: vi.fn(), fetch: vi.fn() }))
vi.mock('nitro', async original => ({ ...await original<object>(), defineHandler: (handler: unknown) => handler }))
vi.mock('nitro/h3', async original => ({ ...await original<object>(), getRouterParam: () => 'doc_visible' }))
vi.mock('../server/utils/attachmentAuth', () => ({
  requireCsrf: vi.fn(), requirePrincipal: async () => 'alice', requireTopicRole: vi.fn(),
}))
vi.mock('../server/utils/attachmentService', () => ({
  attachmentServiceJson: remote.json, attachmentServiceFetch: remote.fetch,
}))

import statusRoute from '../server/routes/api/library/files/[document_id]/status.get'
import listRoute from '../server/routes/api/library/files/index.get'
import { eq, tables, useDrizzle } from '../server/utils/drizzle'
import { getOrCreateDefaultLibrary } from '../server/utils/library'
import { attachmentErrorMessage } from '../src/utils/attachmentError'

async function seedDocument(versions: Array<{ id: string; status: string; versionNumber: number }>, activeIndex?: number) {
  const db = useDrizzle()
  const library = await getOrCreateDefaultLibrary('alice', db)
  const latest = versions[versions.length - 1]
  await db.insert(tables.libraryDocuments).values({
    id: 'doc_visible', knowledgeBaseId: library.id, ownerUserId: 'alice',
    sourceScope: 'personal', sourceType: 'upload', filename: 'notes.pdf',
    displayName: 'notes.pdf', mimeType: 'application/pdf', docType: 'pdf',
    activeVersionId: activeIndex === undefined ? null : versions[activeIndex].id,
    desiredVersionId: latest.id, latestVersionNumber: latest.versionNumber,
    createdAt: new Date(), updatedAt: new Date(),
  })
  for (const version of versions) {
    await db.insert(tables.documentVersions).values({
      id: version.id, documentId: 'doc_visible', contentHash: `hash-${version.id}`,
      storageRef: version.id, fileSize: 2048, versionNumber: version.versionNumber,
      status: version.status as never, createdAt: new Date(), updatedAt: new Date(),
    })
  }
}

beforeEach(async () => {
  vi.clearAllMocks()
  const db = useDrizzle()
  await db.$client.execute('DROP TRIGGER IF EXISTS reject_library_document')
  await db.delete(tables.documentVersions)
  await db.delete(tables.libraryDocuments)
  await db.delete(tables.knowledgeBases)
  remote.fetch.mockResolvedValue(new Response(null, { status: 204 }))
})

describe('personal library ingestion visibility', () => {
  it('reports an in-progress phase without claiming searchability', async () => {
    await seedDocument([{ id: 'ver_visible', status: 'PARSING', versionNumber: 1 }])
    remote.json.mockResolvedValue({ status: 'embedding', error_code: '', evidence_count: 0, section_count: 0 })

    const payload = await (statusRoute as any)({})

    expect(payload).toMatchObject({
      status: 'EMBEDDING', evidence_count: 0, section_count: 0, searchable: false, error_code: '',
    })
    const versions = await useDrizzle().select().from(tables.documentVersions)
    expect(versions[0].status).toBe('EMBEDDING')
  })

  it('persists completion counts and reports the activated version as searchable', async () => {
    await seedDocument([{ id: 'ver_visible', status: 'PARSING', versionNumber: 1 }])
    remote.json.mockImplementation(async (path: string) => path.endsWith('/library/activate')
      ? { activated: true, active_id: 'ver_visible' }
      : { status: 'ready', error_code: '', evidence_count: 7, section_count: 3 })

    const payload = await (statusRoute as any)({})

    expect(payload).toMatchObject({
      status: 'READY', evidence_count: 7, section_count: 3, searchable: true, active_version_id: 'ver_visible',
    })
    expect(payload.indexed_at).toBeInstanceOf(Date)
    const versions = await useDrizzle().select().from(tables.documentVersions)
    expect(versions[0]).toMatchObject({ evidenceCount: 7, sectionCount: 3, status: 'READY' })
    const documents = await useDrizzle().select().from(tables.libraryDocuments)
    expect(documents[0].activeVersionId).toBe('ver_visible')
  })

  it('keeps the failure code the uploader needs and never falls back to a generic reason', async () => {
    await seedDocument([{ id: 'ver_visible', status: 'PARSING', versionNumber: 1 }])
    remote.json.mockResolvedValue({ status: 'failed', error_code: 'parse_timeout', evidence_count: 0, section_count: 0 })

    const payload = await (statusRoute as any)({})

    expect(payload).toMatchObject({ status: 'FAILED', error_code: 'parse_timeout', searchable: false })
    expect(attachmentErrorMessage(payload.error_code)).toContain('timed out')
  })

  it('lists the version being processed, not the previously activated one', async () => {
    await seedDocument([
      { id: 'ver_old', status: 'READY', versionNumber: 1 },
      { id: 'ver_new', status: 'PARSING', versionNumber: 2 },
    ], 0)

    const result = await (listRoute as any)({})

    expect(result.files[0]).toMatchObject({
      id: 'doc_visible', status: 'PARSING', searchable: false,
      active_version_id: 'ver_old', latest_version_id: 'ver_new',
    })
  })

  it('marks a fully activated document as searchable with its chunk count', async () => {
    await seedDocument([{ id: 'ver_visible', status: 'READY', versionNumber: 1 }], 0)
    await useDrizzle().update(tables.documentVersions)
      .set({ evidenceCount: 12, sectionCount: 4 })
      .where(eq(tables.documentVersions.id, 'ver_visible'))

    const result = await (listRoute as any)({})

    expect(result.files[0]).toMatchObject({
      status: 'READY', searchable: true, evidence_count: 12, section_count: 4,
    })
  })
})
