import { defineHandler } from 'nitro'
import { desc, eq, tables, useDrizzle } from '../../../../utils/drizzle'
import { requirePrincipal } from '../../../../utils/attachmentAuth'
import { getOrCreateDefaultLibrary, personalLibraryDocumentPredicate } from '../../../../utils/library'

export default defineHandler(async (event) => {
  const userId = await requirePrincipal(event)
  const db = useDrizzle()
  const library = await getOrCreateDefaultLibrary(userId, db)
  const documents = await db.select().from(tables.libraryDocuments)
    .where(personalLibraryDocumentPredicate(userId, library.id))
    .orderBy(desc(tables.libraryDocuments.updatedAt))
  const files = await Promise.all(documents.map(async document => {
    const versions = await db.select().from(tables.documentVersions)
      .where(eq(tables.documentVersions.documentId, document.id))
      .orderBy(desc(tables.documentVersions.createdAt))
    // The row answers "what happened to the content I uploaded last", while
    // searchability still depends on the activated version.
    const latest = versions.find(item => item.versionNumber === document.latestVersionNumber) || versions[0]
    const active = versions.find(item => item.id === document.activeVersionId)
    return {
      ...document,
      status: latest?.status || 'UPLOADED',
      error_code: latest?.errorCode || '',
      evidence_count: latest?.evidenceCount || 0,
      section_count: latest?.sectionCount || 0,
      searchable: Boolean(active && active.status === 'READY' && active.id === latest?.id),
      active_version_id: document.activeVersionId || null,
      latest_version_id: latest?.id,
      versions,
    }
  }))
  return { files }
})
