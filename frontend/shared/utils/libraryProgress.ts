/**
 * User-visible ingestion stages for Personal Library versions.
 *
 * Percentages are phase-based: the attachment worker reports the phase it is in,
 * not how many bytes or chunks it has finished, so a single progress bar never
 * claims per-chunk precision it does not have.
 */
export const LIBRARY_INGESTION_STAGES = ['UPLOADED', 'PARSING', 'CHUNKING', 'EMBEDDING', 'INDEXING', 'READY'] as const

export type LibraryIngestionStage = (typeof LIBRARY_INGESTION_STAGES)[number]

const STAGE_PERCENT: Record<LibraryIngestionStage, number> = {
  UPLOADED: 5,
  PARSING: 25,
  CHUNKING: 45,
  EMBEDDING: 70,
  INDEXING: 92,
  READY: 100,
}

const STAGE_LABEL: Record<string, string> = {
  UPLOADED: 'Queued for processing',
  PARSING: 'Parsing document',
  CHUNKING: 'Splitting into chunks',
  EMBEDDING: 'Embedding chunks',
  INDEXING: 'Publishing search index',
  READY: 'Ready to search',
  REINDEXING: 'Rebuilding the search index',
  FAILED: 'Processing failed',
}

export function libraryStageIndex(status: string): number {
  return (LIBRARY_INGESTION_STAGES as readonly string[]).indexOf(status)
}

export function libraryIngestionProgress(status: string): number {
  if (status === 'FAILED') return 100
  const stage = status === 'REINDEXING' ? 'UPLOADED' : status
  return STAGE_PERCENT[stage as LibraryIngestionStage] ?? 0
}

export function libraryIngestionLabel(status: string): string {
  return STAGE_LABEL[status] || 'Processing'
}

/** Anything that is not a final outcome keeps polling and shows live progress. */
export function libraryIngestionActive(status: string): boolean {
  return status !== 'READY' && status !== 'FAILED'
}
