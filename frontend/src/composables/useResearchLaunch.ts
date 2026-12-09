import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { $fetch } from 'ofetch'
import { useResearchApi } from './useResearchApi'
import { formatResearchError } from '../utils/research'
import { useChats } from './useChats'
import { useCsrf } from './useCsrf'
import { useUserSession } from './useUserSession'

export function useResearchLaunch() {
  const router = useRouter()
  const api = useResearchApi()
  const { fetchChats } = useChats()
  const { csrf, headerName } = useCsrf()
  const { user, fetchSession } = useUserSession()
  const launchingResearch = ref(false)
  const researchLaunchError = ref('')
  let pendingJob: { key: string, id: string } | null = null

  async function launchResearch(query: string) {
    const normalizedQuery = query.trim()
    if (!normalizedQuery || launchingResearch.value) return false

    launchingResearch.value = true
    researchLaunchError.value = ''
    try {
      if (!user.value) await fetchSession()
      if (!user.value) throw new Error('Sign in before starting Deep Research.')
      const requestKey = normalizedQuery
      if (pendingJob?.key !== requestKey) {
        const wordLimit = normalizedQuery.match(/\b(?:at most|no more than|within|up to)\s+(\d+)\s+words?\b/i)
          ?? normalizedQuery.match(/(?:最多|不超过|控制在)\s*(\d+)\s*(?:字|词)/)
        const maxWords = wordLimit ? Number(wordLimit[1]) : undefined
        const job = await api.createJob({
          schema_version: 'research.v2',
          query: normalizedQuery,
          source_scope: {
            knowledge_base_ids: [],
            document_ids: [],
            topic: '',
            all_documents: true,
          },
          report_spec: {
            format: 'markdown',
            language: /[\u3400-\u9fff]/.test(normalizedQuery) ? 'zh-CN' : 'en-US',
            title: '',
            sections: [],
            include_citations: true,
            include_limitations: true,
            ...(maxWords && Number.isSafeInteger(maxWords) && maxWords <= 100_000 ? { max_words: maxWords } : {}),
          },
          profile: 'standard',
          user_notes: 'Prefer official and primary sources, cross-check key facts, and state anything that cannot be verified.',
        })
        pendingJob = { key: requestKey, id: job.research_id }
      }
      const researchId = pendingJob.id
      await $fetch('/api/research/chats', {
        method: 'POST',
        headers: { [headerName]: csrf() },
        body: { researchId, query: normalizedQuery },
      })
      await fetchChats()
      await router.push(`/research/${researchId}`)
      pendingJob = null
      return true
    } catch (reason) {
      researchLaunchError.value = formatResearchError(reason)
      return false
    } finally {
      launchingResearch.value = false
    }
  }

  return { launchResearch, launchingResearch, researchLaunchError }
}
