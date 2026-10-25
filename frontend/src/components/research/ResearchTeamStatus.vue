<script setup lang="ts">
import type { ResearchTeamSummary } from '../../types/research'
defineProps<{ team: ResearchTeamSummary }>()
</script>

<template>
  <section class="my-5 space-y-4 rounded-xl border border-default p-4" aria-label="Research team and review">
    <h3 class="font-semibold text-highlighted">Exploration and review</h3>
    <p class="text-xs text-muted">Execution completion tokens committed: {{ team.completion_tokens_used.toLocaleString() }} (includes unknown reservations)</p>
    <ol v-if="team.exploration_decisions?.length" class="space-y-2 text-sm">
      <li v-for="decision in team.exploration_decisions" :key="decision.round_index">Research round {{ decision.round_index + 1 }} · {{ decision.action }} · {{ decision.reason }}</li>
    </ol>
    <details v-if="team.agent_meters?.length" class="text-xs text-muted">
      <summary>Runtime resource accounting by agent</summary>
      <ul><li v-for="meter in team.agent_meters" :key="meter.agent_id">{{ meter.role }} · {{ meter.model_calls }} model calls · {{ meter.reported_completion_tokens }} reported completion tokens · {{ meter.unknown_completion_reservations }} unknown reserved · {{ meter.tool_calls }} tools ({{ meter.tool_failures }} failed)</li></ul>
    </details>
    <ul v-if="team.agents.length" class="space-y-2 text-sm text-muted">
      <li v-for="agent in team.agents" :key="agent.agent_id">
        {{ agent.role === 'repair' ? 'Revision agent' : agent.role === 'synthesis' ? 'Synthesis agent' : 'Research/writing agent' }} · {{ agent.task_id }} · {{ agent.status }}
        <span v-if="agent.missing.length"> · {{ agent.missing.length }} unresolved items</span>
      </li>
    </ul>
    <p v-if="!team.drafts.length" class="text-sm text-muted">The coordinator will assemble the explorers’ results before independent review.</p>
    <div v-for="draft in team.drafts" :key="draft.draft_id" class="text-sm">
      <p class="font-medium text-highlighted">Report revision {{ draft.revision }} · {{ draft.review_status === 'passed' ? 'Review passed' : draft.review_status === 'not_passed' ? 'Not passed — revision required' : 'Awaiting independent review' }}</p>
      <ul v-for="review in team.reviews.filter(r => r.revision === draft.revision)" :key="review.review_id" class="mt-2 space-y-2 text-muted">
        <li v-for="issue in review.issues" :key="issue.issue_id">
          <p>{{ issue.description }}</p>
          <p class="mt-1">Suggested correction: {{ issue.suggestion }}</p>
        </li>
      </ul>
    </div>
    <p class="text-xs text-muted">A report is released only after its exact revision passes independent review and the coordinator’s final check.</p>
  </section>
</template>
