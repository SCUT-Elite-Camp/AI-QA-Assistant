<script setup lang="ts">
import { useToast } from '@nuxt/ui/composables'
import { onMounted, onUnmounted, ref } from 'vue'
import { $fetch } from 'ofetch'
import { useRouter } from 'vue-router'
import Navbar from '../../components/Navbar.vue'
import { useCsrf } from '../../composables/useCsrf'
import { attachmentErrorCode, attachmentErrorMessage } from '../../utils/attachmentError'
import {
  libraryIngestionLabel,
  libraryIngestionProgress,
} from '../../../shared/utils/libraryProgress'

type LibraryVersion = {
  id: string
  versionNumber?: number
  fileSize?: number
  status?: string
  indexedAt?: string | null
}

type LibraryFile = {
  id: string
  displayName: string
  filename: string
  docType?: string
  status: string
  error_code?: string
  evidence_count?: number
  section_count?: number
  searchable?: boolean
  latest_version_id?: string
  active_version_id?: string | null
  versions?: LibraryVersion[]
  status_error?: boolean
}

const MAX_DOCUMENT_BYTES = 50 * 1024 * 1024
const MAX_IMAGE_BYTES = 20 * 1024 * 1024
const ACCEPT_ATTRIBUTE = '.pdf,.doc,.docx,.ppt,.pptx,.xls,.xlsx,.csv,.txt,.md,.html,.htm,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff'
const ACCEPTED_EXTENSIONS = new Set(ACCEPT_ATTRIBUTE.split(','))
const IMAGE_EXTENSIONS = new Set(['.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff'])
const LIMITS_HINT = 'PDF, Word, PowerPoint, Excel, CSV, text, Markdown, HTML and images · up to 50 MB per file (images 20 MB, PDFs up to 200 pages)'
// A READY version normally activates on the next status sync; stop asking long
// before an older explicitly activated version would keep the page polling forever.
const READY_ACTIVATION_POLL_LIMIT = 15

const files = ref<LibraryFile[]>([])
const loading = ref(false)
const uploading = ref(false)
const picker = ref<HTMLInputElement | null>(null)
const updatingDocumentId = ref<string | null>(null)
const { csrf, headerName } = useCsrf()
const toast = useToast()
const router = useRouter()
let pollTimer: ReturnType<typeof setInterval> | undefined
const notifiedOutcomes = new Map<string, string>()
const readyPollAttempts = new Map<string, number>()

function latestVersion(item: LibraryFile): LibraryVersion | undefined {
  const versions = item.versions || []
  return versions.find(version => version.id === item.latest_version_id) || versions[0]
}

function isSearchable(item: LibraryFile): boolean {
  return item.status === 'READY' && Boolean(item.searchable)
}

function showProgress(item: LibraryFile): boolean {
  return item.status !== 'FAILED' && !isSearchable(item)
}

function failureReason(item: LibraryFile): string {
  return attachmentErrorMessage(item.error_code || 'parse_failed')
}

function formatBytes(bytes?: number): string {
  if (!bytes || !Number.isFinite(bytes) || bytes <= 0) return 'Unknown size'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function formatTime(value?: string | null): string {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString()
}

function chunkSummary(item: LibraryFile): string {
  const chunks = item.evidence_count || 0
  const sections = item.section_count || 0
  if (!chunks) return 'No searchable content indexed'
  const chunkText = `${chunks} chunk${chunks === 1 ? '' : 's'}`
  return sections ? `${chunkText} across ${sections} section${sections === 1 ? '' : 's'}` : chunkText
}

function fileMeta(item: LibraryFile): string {
  const version = latestVersion(item)
  const parts = [formatBytes(version?.fileSize)]
  if (item.docType) parts.push(item.docType.toUpperCase())
  if (version?.versionNumber) parts.push(`v${version.versionNumber}`)
  return parts.join(' · ')
}

function outcomeSignature(item: LibraryFile): string {
  if (item.status === 'FAILED') return `failed:${item.error_code || ''}`
  return isSearchable(item) ? 'ready' : ''
}

function seedOutcomes() {
  for (const item of files.value) {
    const signature = outcomeSignature(item)
    if (signature) notifiedOutcomes.set(item.id, signature)
    else notifiedOutcomes.delete(item.id)
  }
}

/** Surface the transition once, so background polling can run without toast spam. */
function notifyOutcome(item: LibraryFile) {
  const signature = outcomeSignature(item)
  if (!signature || notifiedOutcomes.get(item.id) === signature) return
  notifiedOutcomes.set(item.id, signature)
  const name = item.displayName || item.filename
  if (signature === 'ready') {
    toast.add({
      title: 'Ready to search',
      description: `${name} — ${chunkSummary(item)}. Ask about it in chat with My Library enabled.`,
      color: 'success',
    })
    return
  }
  toast.add({ title: 'Processing failed', description: `${name} — ${failureReason(item)}`, color: 'error' })
}

async function loadFiles() {
  loading.value = true
  try {
    const result = await $fetch<{ files: LibraryFile[] }>('/api/library/files')
    files.value = result.files.map(item => ({
      ...item,
      searchable: item.searchable ?? item.status === 'READY',
      evidence_count: item.evidence_count ?? 0,
      section_count: item.section_count ?? 0,
    }))
    seedOutcomes()
  } finally {
    loading.value = false
  }
}

function applyStatus(item: LibraryFile, payload: any) {
  item.status = String(payload?.status || item.status)
  item.error_code = String(payload?.error_code || '')
  item.evidence_count = Number(payload?.evidence_count || 0)
  item.section_count = Number(payload?.section_count || 0)
  item.searchable = Boolean(payload?.searchable)
  item.active_version_id = payload?.active_version_id || null
  const version = item.versions?.find(candidate => candidate.id === payload?.version_id)
  if (version) {
    version.status = item.status
    version.indexedAt = payload?.indexed_at || version.indexedAt
  }
  notifyOutcome(item)
}

function shouldPoll(item: LibraryFile): boolean {
  if (item.status === 'FAILED' || isSearchable(item)) {
    readyPollAttempts.delete(item.id)
    return false
  }
  if (item.status !== 'READY') return true
  const attempts = (readyPollAttempts.get(item.id) || 0) + 1
  readyPollAttempts.set(item.id, attempts)
  return attempts <= READY_ACTIVATION_POLL_LIMIT
}

async function refreshProcessing() {
  const pending = files.value.filter(shouldPoll)
  if (!pending.length) return
  await Promise.all(pending.map(async item => {
    try {
      applyStatus(item, await $fetch<any>(`/api/library/files/${item.id}/status`))
      item.status_error = false
    } catch {
      item.status_error = true
    }
  }))
}

function validateLocally(file: File): string | undefined {
  const dot = file.name.lastIndexOf('.')
  const extension = dot === -1 ? '' : file.name.slice(dot).toLowerCase()
  if (!extension || !ACCEPTED_EXTENSIONS.has(extension)) {
    return 'This file type is not supported. Upload a PDF, Office document, spreadsheet, text, Markdown, HTML or image file.'
  }
  if (file.size <= 0) return 'This file is empty, so there is nothing to index.'
  const limit = IMAGE_EXTENSIONS.has(extension) ? MAX_IMAGE_BYTES : MAX_DOCUMENT_BYTES
  if (file.size > limit) return `This file is ${formatBytes(file.size)}; the limit for this format is ${formatBytes(limit)}.`
  return undefined
}

async function upload(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file || uploading.value) return
  const rejection = validateLocally(file)
  if (rejection) {
    toast.add({ title: 'Upload rejected', description: rejection, color: 'error' })
    input.value = ''
    return
  }
  uploading.value = true
  try {
    const result = await $fetch<any>('/api/library/files', {
      method: 'POST',
      headers: {
        [headerName]: csrf(),
        'content-type': file.type || 'application/octet-stream',
        'content-length': String(file.size),
        'x-file-name-b64': btoa(unescape(encodeURIComponent(file.name))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''),
        ...(updatingDocumentId.value ? { 'x-document-id': updatingDocumentId.value } : {})
      },
      body: file
    })
    await loadFiles()
    if (result?.document_id) {
      notifiedOutcomes.delete(result.document_id)
      readyPollAttempts.delete(result.document_id)
    }
    toast.add({
      description: result?.unchanged
        ? `${file.name} is already in your library with identical content.`
        : `${file.name} uploaded. Parsing and indexing started; this page updates automatically.`,
    })
  } catch (error) {
    const payload = (error as any)?.data ?? error
    toast.add({
      title: 'Upload failed',
      description: attachmentErrorMessage(attachmentErrorCode(payload, 'upload_failed')),
      color: 'error',
    })
  } finally {
    uploading.value = false
    input.value = ''
    updatingDocumentId.value = null
  }
}

function chooseNewFile() {
  updatingDocumentId.value = null
  picker.value?.click()
}

function chooseUpdate(item: LibraryFile) {
  updatingDocumentId.value = item.id
  picker.value?.click()
}

async function remove(item: LibraryFile) {
  await $fetch(`/api/library/files/${item.id}`, { method: 'DELETE', headers: { [headerName]: csrf() } })
  files.value = files.value.filter(file => file.id !== item.id)
  notifiedOutcomes.delete(item.id)
  readyPollAttempts.delete(item.id)
}

async function reindex(item: LibraryFile) {
  try {
    await $fetch(`/api/library/files/${item.id}/reindex`, { method: 'POST', headers: { [headerName]: csrf() } })
    item.status = 'REINDEXING'
    item.searchable = false
    item.error_code = ''
    item.status_error = false
    notifiedOutcomes.delete(item.id)
    readyPollAttempts.delete(item.id)
    toast.add({ description: `Rebuilding the search index for ${item.displayName || item.filename}.` })
  } catch (error) {
    const payload = (error as any)?.data ?? error
    toast.add({
      title: 'Could not rebuild the index',
      description: attachmentErrorMessage(attachmentErrorCode(payload, 'attachment_service_error')),
      color: 'error',
    })
  }
}

function startChat() {
  router.push('/')
}

onMounted(async () => {
  await loadFiles()
  pollTimer = setInterval(refreshProcessing, 2000)
})
onUnmounted(() => { if (pollTimer) clearInterval(pollTimer) })
</script>

<template>
  <UDashboardPanel id="library">
    <template #header>
      <Navbar>
        <template #title>
          <span class="font-semibold">My Library</span>
        </template>
      </Navbar>
    </template>
    <template #body>
      <UContainer class="py-16 max-w-4xl">
        <div class="flex items-start justify-between gap-4 mb-6">
          <div>
            <h1 class="text-2xl font-bold">
              Personal Knowledge Library
            </h1>
            <p class="text-sm text-muted mt-1">
              Store personal documents for long term, and retrieve them in chat through "My Library".
            </p>
            <p class="text-xs text-muted mt-1">
              {{ LIMITS_HINT }}
            </p>
          </div>
          <input
            ref="picker"
            type="file"
            class="hidden"
            :accept="ACCEPT_ATTRIBUTE"
            @change="upload"
          >
          <UButton
            class="shrink-0 whitespace-nowrap"
            icon="i-lucide-upload"
            :loading="uploading"
            @click="chooseNewFile"
          >
            Upload File
          </UButton>
        </div>
        <div
          v-if="loading"
          class="py-10 text-center text-muted"
        >
          Loading…
        </div>
        <div
          v-else-if="!files.length"
          class="border border-dashed rounded-xl py-16 text-center text-muted"
        >
          <p>No documents yet</p>
          <p class="text-xs mt-1">
            Uploaded files are parsed and indexed here; you can ask about them in chat once they show
            <span class="font-medium">Searchable</span>.
          </p>
        </div>
        <div
          v-else
          class="space-y-2"
        >
          <div
            v-for="item in files"
            :key="item.id"
            class="border rounded-xl p-4 flex items-start gap-4"
          >
            <UIcon
              name="i-lucide-file-text"
              class="size-6 shrink-0 mt-0.5"
            />
            <div class="min-w-0 flex-1 space-y-2">
              <div class="flex items-center gap-2 min-w-0">
                <span class="font-medium truncate">{{ item.displayName || item.filename }}</span>
                <UBadge
                  v-if="isSearchable(item)"
                  color="success"
                  variant="subtle"
                  size="xs"
                >
                  Searchable
                </UBadge>
                <UBadge
                  v-else-if="item.status === 'FAILED'"
                  color="error"
                  variant="subtle"
                  size="xs"
                >
                  Failed
                </UBadge>
                <UBadge
                  v-else
                  color="neutral"
                  variant="subtle"
                  size="xs"
                >
                  Processing
                </UBadge>
              </div>
              <div
                class="text-xs text-muted flex flex-wrap items-center gap-x-2 gap-y-1"
                role="status"
                aria-live="polite"
              >
                <span>{{ fileMeta(item) }}</span>
                <template v-if="isSearchable(item)">
                  <span>·</span>
                  <span>{{ chunkSummary(item) }}</span>
                  <template v-if="latestVersion(item)?.indexedAt">
                    <span>·</span>
                    <span>Indexed {{ formatTime(latestVersion(item)?.indexedAt) }}</span>
                  </template>
                </template>
              </div>
              <div
                v-if="showProgress(item)"
                class="space-y-1"
              >
                <div class="h-1.5 w-full rounded-full bg-elevated overflow-hidden">
                  <div
                    class="h-full rounded-full bg-primary transition-all"
                    :style="{ width: `${libraryIngestionProgress(item.status)}%` }"
                  />
                </div>
                <p class="text-xs text-muted">
                  {{ libraryIngestionLabel(item.status) }} — {{ libraryIngestionProgress(item.status) }}%
                </p>
              </div>
              <p
                v-if="item.status === 'FAILED'"
                class="text-xs text-error"
              >
                {{ failureReason(item) }} You can rebuild the index or upload a different copy.
              </p>
              <p
                v-else-if="item.status_error"
                class="text-xs text-warning"
              >
                Processing status is temporarily unavailable. Retrying…
              </p>
              <p
                v-else-if="isSearchable(item)"
                class="text-xs text-muted"
              >
                Searchable in chat through "My Library". No further action needed.
              </p>
            </div>
            <div class="flex items-center gap-1">
              <UButton
                v-if="isSearchable(item)"
                color="neutral"
                variant="ghost"
                icon="i-lucide-message-square"
                aria-label="Ask about this library in chat"
                @click="startChat"
              />
              <UButton
                color="neutral"
                variant="ghost"
                icon="i-lucide-upload-cloud"
                aria-label="Upload new version"
                @click="chooseUpdate(item)"
              />
              <UButton
                v-if="item.status === 'FAILED'"
                color="neutral"
                variant="ghost"
                icon="i-lucide-refresh-cw"
                aria-label="Rebuild the search index"
                @click="reindex(item)"
              />
              <UButton
                color="error"
                variant="ghost"
                icon="i-lucide-trash-2"
                aria-label="Delete document"
                @click="remove(item)"
              />
            </div>
          </div>
        </div>
      </UContainer>
    </template>
  </UDashboardPanel>
</template>
