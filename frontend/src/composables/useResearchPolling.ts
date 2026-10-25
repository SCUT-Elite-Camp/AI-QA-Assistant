import { onBeforeUnmount, onMounted, ref } from 'vue'
import type { ResearchEvent, ResearchJob, ResearchProgress, ResearchSnapshot, ResearchTeamSummary } from '../types/research'
import { isResearchTerminal } from '../utils/research'
import { consumeRuntimeEvents } from '../utils/runtimeStream'

export function useResearchPolling(
  fetchSnapshot: (afterEventId: number) => Promise<ResearchSnapshot>,
  intervalMs = 5000,
  eventsUrl?:()=>string|undefined,
) {
  const job = ref<ResearchJob | null>(null)
  const progress = ref<ResearchProgress | null>(null)
  const events = ref<ResearchEvent[]>([])
  const team = ref<ResearchTeamSummary | null>(null)
  const loading = ref(true)
  const error = ref<unknown>(null)
  let timer: ReturnType<typeof setTimeout> | null = null
  let stopped = false
  let generation = 0
  let eventCursor = 0
  let subscription:AbortController|undefined

  function stop() {
    stopped = true
    generation += 1
    if (timer) clearTimeout(timer)
    timer = null
    subscription?.abort()
  }

  async function refresh() {
    if (stopped) return
    const activeGeneration = generation
    try {
      const { job: nextJob, progress: nextProgress, events: nextEvents, team: nextTeam } = await fetchSnapshot(eventCursor)
      if (stopped || activeGeneration !== generation) return
      job.value = nextJob
      progress.value = nextProgress
      team.value = nextTeam ?? null
      if (nextEvents.events.length) {
        const known = new Set(events.value.map(item => item.event_id))
        events.value = [...events.value, ...nextEvents.events.filter(item => !known.has(item.event_id))].slice(-50)
      }
      eventCursor = nextEvents.next_after_event_id
      error.value = null
      if (isResearchTerminal(job.value)) {
        loading.value = false
        return stop()
      }
    } catch (reason) {
      if (!stopped && activeGeneration === generation) error.value = reason
    } finally {
      if (activeGeneration === generation) loading.value = false
    }
    if (!stopped && activeGeneration === generation && !eventsUrl?.()) timer = setTimeout(refresh, document.hidden ? intervalMs * 3 : intervalMs)
  }

  function subscribe(){
    const url=eventsUrl?.()
    const researchId=url?.match(/\/jobs\/([^/]+)\//)?.[1]
    if(!url || !researchId)return
    subscription?.abort()
    subscription=new AbortController()
    const current=subscription
    void consumeRuntimeEvents({runId:researchId,url,signal:current.signal,
      onEvent:async()=>{if(!current.signal.aborted)await refresh()},
      onReset:async()=>{if(!current.signal.aborted)await refresh()},
      onReconnect:reason=>{if(!current.signal.aborted)error.value=reason},
    }).catch(reason=>{if(!current.signal.aborted)error.value=reason})
  }

  function restart() {
    stop()
    stopped = false
    void refresh()
    subscribe()
  }

  onMounted(()=>{void refresh();subscribe()})
  onBeforeUnmount(stop)

  return { job, progress, events, team, loading, error, refresh, restart, stop }
}
