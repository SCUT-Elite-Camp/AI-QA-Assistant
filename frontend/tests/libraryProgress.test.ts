import { describe, expect, it } from 'vitest'
import {
  LIBRARY_INGESTION_STAGES,
  libraryIngestionActive,
  libraryIngestionLabel,
  libraryIngestionProgress,
  libraryStageIndex,
} from '../shared/utils/libraryProgress'

describe('library ingestion progress', () => {
  it('increases monotonically along the published stage order', () => {
    const values = LIBRARY_INGESTION_STAGES.map(libraryIngestionProgress)
    expect(values).toEqual([...values].sort((left, right) => left - right))
    expect(values[0]).toBeGreaterThan(0)
    expect(values.at(-1)).toBe(100)
  })

  it('maps processing statuses to their stage position', () => {
    expect(libraryStageIndex('UPLOADED')).toBe(0)
    expect(libraryStageIndex('PARSING')).toBe(1)
    expect(libraryStageIndex('EMBEDDING')).toBe(3)
    expect(libraryStageIndex('READY')).toBe(5)
    expect(libraryStageIndex('FAILED')).toBe(-1)
    expect(libraryStageIndex('REINDEXING')).toBe(-1)
  })

  it('treats only READY and FAILED as final outcomes', () => {
    expect(libraryIngestionActive('READY')).toBe(false)
    expect(libraryIngestionActive('FAILED')).toBe(false)
    expect(libraryIngestionActive('REINDEXING')).toBe(true)
    expect(libraryIngestionActive('INDEXING')).toBe(true)
  })

  it('keeps a failed upload at full width and restarts a rebuild from the first stage', () => {
    expect(libraryIngestionProgress('FAILED')).toBe(100)
    expect(libraryIngestionProgress('REINDEXING')).toBe(libraryIngestionProgress('UPLOADED'))
  })

  it('never shows a raw status enum to the uploader', () => {
    for (const status of [...LIBRARY_INGESTION_STAGES, 'FAILED', 'REINDEXING']) {
      expect(libraryIngestionLabel(status)).not.toBe(status)
      expect(libraryIngestionLabel(status).length).toBeGreaterThan(3)
    }
    expect(libraryIngestionLabel('SOMETHING_ELSE')).toBe('Processing')
  })
})
