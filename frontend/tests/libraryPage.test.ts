// @vitest-environment jsdom
import { mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import LibraryPage from '../src/pages/library/index.vue'

const { fetchMock, toastAdd, pushMock } = vi.hoisted(() => ({
  fetchMock: vi.fn(),
  toastAdd: vi.fn(),
  pushMock: vi.fn(),
}))

vi.mock('ofetch', () => ({ $fetch: fetchMock }))
vi.mock('@nuxt/ui/composables', () => ({ useToast: () => ({ add: toastAdd }) }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: pushMock }) }))

const stubs = {
  Navbar: true,
  UDashboardPanel: { template: '<div><slot name="header" /><slot name="body" /></div>' },
  UContainer: { template: '<div><slot /></div>' },
  UBadge: { template: '<span class="badge"><slot /></span>' },
  UButton: { template: '<button><slot /></button>' },
  UIcon: true,
}

function libraryFile(overrides: Record<string, unknown> = {}) {
  return {
    id: 'doc_one',
    displayName: 'policy.pdf',
    filename: 'policy.pdf',
    docType: 'pdf',
    status: 'READY',
    error_code: '',
    evidence_count: 7,
    section_count: 3,
    searchable: true,
    latest_version_id: 'ver_one',
    active_version_id: 'ver_one',
    versions: [{ id: 'ver_one', versionNumber: 1, fileSize: 2048, status: 'READY', indexedAt: '2026-12-07T10:00:00.000Z' }],
    ...overrides,
  }
}

async function mountWith(files: unknown[], statusPayload?: () => unknown) {
  fetchMock.mockImplementation((request: unknown) => {
    const url = String(request)
    if (url === '/api/library/files') return Promise.resolve({ files })
    if (url.endsWith('/status')) {
      if (!statusPayload) return Promise.reject(new Error('unavailable'))
      return Promise.resolve(statusPayload())
    }
    return Promise.resolve({})
  })
  const wrapper = mount(LibraryPage, { global: { stubs } })
  await vi.advanceTimersByTimeAsync(0)
  return wrapper
}

function bodyText(wrapper: VueWrapper) {
  return wrapper.text().replace(/\s+/g, ' ')
}

beforeEach(() => {
  vi.useFakeTimers()
  fetchMock.mockReset()
  toastAdd.mockReset()
  pushMock.mockReset()
  document.cookie = 'csrf-token=test-csrf'
})

afterEach(() => {
  vi.useRealTimers()
})

describe('My Library visibility', () => {
  it('states the real upload limits and what a searchable file means', async () => {
    const wrapper = await mountWith([])

    const text = bodyText(wrapper)
    expect(text).toContain('up to 50 MB per file (images 20 MB, PDFs up to 200 pages)')
    expect(text).toContain('No documents yet')
    expect(text).toContain('Searchable')
  })

  it('shows a phase label and progress width while a version is processing', async () => {
    const wrapper = await mountWith([libraryFile({ status: 'PARSING', searchable: false, evidence_count: 0, section_count: 0 })], () => ({
      status: 'PARSING', error_code: '', evidence_count: 0, section_count: 0, searchable: false,
    }))

    const text = bodyText(wrapper)
    expect(text).toContain('Processing')
    expect(text).toContain('Parsing document — 25%')
    expect(wrapper.get('.bg-primary').attributes('style')).toContain('width: 25%')
    expect(text).not.toContain('chunks')
  })

  it('reports completion with chunk counts, index time and how to query it', async () => {
    const wrapper = await mountWith([libraryFile()])

    const text = bodyText(wrapper)
    expect(text).toContain('Searchable')
    expect(text).toContain('7 chunks across 3 sections')
    expect(text).toContain('Indexed')
    expect(text).toContain('Searchable in chat through "My Library"')
    expect(wrapper.find('.bg-primary').exists()).toBe(false)
    expect(wrapper.find('[aria-label="Ask about this library in chat"]').exists()).toBe(true)
  })

  it('turns a failure code into a readable reason and offers a rebuild', async () => {
    const wrapper = await mountWith([libraryFile({
      status: 'FAILED', searchable: false, error_code: 'parse_timeout', evidence_count: 0, section_count: 0,
    })])

    const text = bodyText(wrapper)
    expect(text).toContain('Failed')
    expect(text).toContain('File parsing timed out')
    expect(wrapper.find('.bg-primary').exists()).toBe(false)
    expect(wrapper.find('[aria-label="Rebuild the search index"]').exists()).toBe(true)
    expect(wrapper.find('[aria-label="Ask about this library in chat"]').exists()).toBe(false)
  })

  it('says the status is unavailable instead of silently freezing', async () => {
    const wrapper = await mountWith([libraryFile({ status: 'PARSING', searchable: false })], undefined)
    await vi.advanceTimersByTimeAsync(2000)
    await wrapper.vm.$nextTick()

    expect(bodyText(wrapper)).toContain('Processing status is temporarily unavailable')
  })

  it('announces completion once, not on every poll', async () => {
    const wrapper = await mountWith([libraryFile({ status: 'EMBEDDING', searchable: false, evidence_count: 0 })], () => ({
      status: 'READY', error_code: '', evidence_count: 5, section_count: 2, searchable: true, indexed_at: '2026-12-07T10:00:00.000Z',
    }))

    await vi.advanceTimersByTimeAsync(2000)
    await wrapper.vm.$nextTick()
    await vi.advanceTimersByTimeAsync(4000)
    await wrapper.vm.$nextTick()

    const readyToasts = toastAdd.mock.calls.filter(([payload]) => payload?.title === 'Ready to search')
    expect(readyToasts).toHaveLength(1)
    expect(readyToasts[0][0].description).toContain('5 chunks across 2 sections')
    expect(bodyText(wrapper)).toContain('Searchable')
  })

  it('rejects an oversized file before uploading it', async () => {
    const wrapper = await mountWith([])
    const input = wrapper.get('input[type="file"]')
    const file = new File(['%PDF-1.4'], 'huge.pdf', { type: 'application/pdf' })
    Object.defineProperty(file, 'size', { value: 60 * 1024 * 1024 })
    Object.defineProperty(input.element, 'files', { configurable: true, value: [file] })

    await input.trigger('change')
    await vi.advanceTimersByTimeAsync(0)

    expect(toastAdd).toHaveBeenCalledWith(expect.objectContaining({ title: 'Upload rejected', color: 'error' }))
    expect(toastAdd.mock.calls.some(([payload]) => String(payload?.description).includes('60.0 MB'))).toBe(true)
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(0)
  })

  it('rejects an unsupported format before uploading it', async () => {
    const wrapper = await mountWith([])
    const input = wrapper.get('input[type="file"]')
    Object.defineProperty(input.element, 'files', {
      configurable: true, value: [new File(['MZ'], 'installer.exe')],
    })

    await input.trigger('change')
    await vi.advanceTimersByTimeAsync(0)

    expect(toastAdd).toHaveBeenCalledWith(expect.objectContaining({ title: 'Upload rejected' }))
    expect(toastAdd.mock.calls[0][0].description).toContain('not supported')
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(0)
  })

  it('uploads an accepted file with the library headers and reports processing started', async () => {
    const wrapper = await mountWith([])
    fetchMock.mockImplementation((request: unknown, init?: any) => {
      const url = String(request)
      if (url === '/api/library/files' && init?.method === 'POST') {
        return Promise.resolve({ document_id: 'doc_new', version_id: 'ver_new', status: 'parsing' })
      }
      if (url === '/api/library/files') return Promise.resolve({ files: [] })
      return Promise.resolve({})
    })
    const input = wrapper.get('input[type="file"]')
    Object.defineProperty(input.element, 'files', {
      configurable: true, value: [new File(['%PDF-1.4 body'], 'policy.pdf', { type: 'application/pdf' })],
    })

    await input.trigger('change')
    await vi.advanceTimersByTimeAsync(0)

    const post = fetchMock.mock.calls.find(([url, init]) => url === '/api/library/files' && init?.method === 'POST')
    expect(post).toBeTruthy()
    expect(post![1].headers['x-csrf-token']).toBe('test-csrf')
    expect(post![1].headers['x-file-name-b64']).toBe(Buffer.from('policy.pdf').toString('base64url'))
    expect(toastAdd.mock.calls.some(([payload]) => String(payload?.description).includes('Parsing and indexing started'))).toBe(true)
  })
})
