<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ResearchBudget, ResearchPlan, ResearchPlanRevisionRequest, ResearchTask } from '../../types/research'

const props = defineProps<{ plan: ResearchPlan, approving?: boolean, revising?: boolean }>()
const emit = defineEmits<{ approve: [], cancel: [], revise: [revision: ResearchPlanRevisionRequest] }>()

const editing = ref(false)
const objective = ref('')
const tasks = ref<ResearchTask[]>([])
const budget = ref<ResearchBudget>({ ...props.plan.budget })
const budgetFields: { key: keyof ResearchBudget, label: string, min: number, max: number }[] = [
  { key: 'max_tokens', label: 'Shared completion tokens (includes reasoning)', min: 1000, max: 100000 },
  { key: 'max_stage_tokens', label: 'Tokens per exploration stage', min: 1000, max: 100000 },
  { key: 'max_runtime_seconds', label: 'Maximum runtime in seconds', min: 10, max: 1800 },
  { key: 'max_tasks', label: 'Total research branches', min: 1, max: 20 },
  { key: 'max_parallel_agents', label: 'Concurrent explorers', min: 1, max: 5 },
  { key: 'max_coordination_rounds', label: 'Coordination rounds', min: 1, max: 10 },
  { key: 'max_stagnant_rounds', label: 'Rounds without new evidence', min: 1, max: 5 },
  { key: 'max_actions', label: 'Shared tool actions', min: 1, max: 100 },
  { key: 'max_tool_calls', label: 'Maximum tool calls', min: 1, max: 100 },
  { key: 'max_agent_iterations', label: 'Decisions per exploration or repair stage', min: 2, max: 16 },
  { key: 'max_review_rounds', label: 'Maximum repair rounds', min: 0, max: 3 },
  { key: 'max_review_batch_claims', label: 'Atomic claims per review batch', min: 1, max: 100 },
]
const revisionNote = ref('')
const validationError = ref('')
const totalActions = computed(() => tasks.value.reduce((sum, task) => sum + Number(task.max_actions || 0), 0))

function clonePlainValue<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

function resetDraft() {
  objective.value = props.plan.objective
  tasks.value = clonePlainValue(props.plan.tasks)
  budget.value = { max_stage_tokens: 16000, max_coordination_rounds: 3, max_stagnant_rounds: 2,
    max_review_batch_claims: 24, max_parallel_agents: 3, max_review_rounds: 2,
    max_agent_iterations: 8, ...clonePlainValue(props.plan.budget) }
  revisionNote.value = ''
  validationError.value = ''
}

watch(() => props.plan.version, () => {
  resetDraft()
  editing.value = false
}, { immediate: true })

function startEditing() {
  resetDraft()
  editing.value = true
}

function cancelEditing() {
  editing.value = false
  resetDraft()
}

function normalizeDependencies() {
  const ids = new Set(tasks.value.map(task => task.task_id))
  tasks.value = tasks.value.map(task => ({ ...task, dependencies: task.dependencies.filter(id => ids.has(id) && id !== task.task_id), status: 'pending' }))
}

function moveTask(index: number, offset: number) {
  const target = index + offset
  if (target < 0 || target >= tasks.value.length) return
  const reordered = [...tasks.value]
  const [task] = reordered.splice(index, 1)
  if (!task) return
  reordered.splice(target, 0, task)
  tasks.value = reordered
  normalizeDependencies()
}

function removeTask(index: number) {
  if (tasks.value.length <= 1) return
  tasks.value.splice(index, 1)
  normalizeDependencies()
}

function addTask() {
  const existingNumbers = tasks.value.map(task => Number(task.task_id.match(/\d+$/)?.[0] ?? 0))
  const nextNumber = Math.max(0, ...existingNumbers) + 1
  const taskId = `task-${nextNumber}`
  const sourceIds = [...new Set(props.plan.tasks.flatMap(task => task.source_ids))]
  tasks.value.push({
    task_id: taskId,
    question: '',
    purpose: '',
    dependencies: [],
    allowed_tools: ['keyword_search', 'read_document_range'],
    source_ids: sourceIds,
    acceptance_criteria: [],
    hypotheses: [],
    method: 'Initial source exploration',
    priority: 'normal',
    max_actions: 2,
    status: 'pending',
  })
}

function saveRevision() {
  validationError.value = ''
  if (!objective.value.trim()) validationError.value = 'Enter a research objective.'
  else if (tasks.value.some(task => !task.question.trim() || !task.purpose.trim())) validationError.value = 'Every task needs a question and a purpose.'
  else if (props.plan.execution_mode === 'discovery' && tasks.value.some(task => !task.source_ids.length)) validationError.value = 'Every initial direction needs at least one starting file; the coordinator may reassign within the approved catalogue.'
  else if (budgetFields.some(field => !Number.isInteger(budget.value[field.key]) || Number(budget.value[field.key]) < field.min || Number(budget.value[field.key]) > field.max)) validationError.value = 'Enter whole-number resource limits within the displayed ranges.'
  else if (totalActions.value > budget.value.max_actions) validationError.value = `Total task actions must not exceed ${budget.value.max_actions}.`
  if (validationError.value) return
  emit('revise', {
    base_version: props.plan.version,
    objective: objective.value,
    tasks: clonePlainValue(tasks.value).map(task => ({ ...task, acceptance_criteria: [] })),
    report_spec: clonePlainValue(props.plan.report_spec),
    budget: clonePlainValue(budget.value),
    revision_note: revisionNote.value,
  })
}
</script>

<template>
  <div class="space-y-5">
    <div class="border-b border-default pb-5">
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 class="text-lg font-semibold text-highlighted">
            Research plan
          </h2>
          <p class="mt-1 text-sm text-muted">
            Review the objective and initial research directions. Discoveries may change hypotheses and assignments within the approved catalogue.
          </p>
        </div>
        <UBadge
          color="primary"
          variant="soft"
          :label="`${plan.tasks.length} tasks`"
        />
      </div>
      <p
        v-if="!editing"
        class="mt-4 text-sm leading-6 text-muted"
      >
        {{ plan.objective }}
      </p>
      <label
        v-else
        class="mt-4 block"
      >
        <span class="mb-2 block text-sm font-medium text-highlighted">Research objective</span>
        <textarea
          v-model="objective"
          rows="3"
          class="w-full rounded-lg border border-default bg-default px-3 py-2 text-sm leading-6 text-highlighted outline-none transition focus:border-primary focus:ring-2 focus:ring-primary/20"
        />
      </label>
      <div v-if="plan.execution_mode === 'discovery'" class="mt-4 space-y-2 text-sm text-muted">
        <p>Up to {{ plan.budget.max_parallel_agents ?? 3 }} explorers work in parallel. An independent reviewer must approve the report before release.</p>
        <details v-if="plan.source_files?.length">
          <summary class="cursor-pointer">{{ plan.source_files.length }} authorized files available to this plan</summary>
          <ul class="mt-2 max-h-48 overflow-y-auto space-y-1">
            <li v-for="file in plan.source_files" :key="file.doc_id">{{ file.title }} <span v-if="file.version">· version {{ file.version }}</span></li>
          </ul>
        </details>
      </div>
    </div>

    <div class="space-y-3">
      <article
        v-for="(task, index) in (editing ? tasks : plan.tasks)"
        :key="task.task_id"
        class="border-b border-default py-4 last:border-b-0"
      >
        <div class="flex items-start gap-3">
          <span class="flex size-8 shrink-0 items-center justify-center rounded-full bg-primary/10 text-sm font-bold text-primary">{{ index + 1 }}</span>
          <div class="min-w-0 flex-1">
            <template v-if="editing">
              <div class="flex items-center justify-between gap-3">
                <span class="text-xs font-medium text-muted">{{ task.task_id }}</span>
                <div class="flex gap-1">
                  <UButton
                    icon="i-lucide-arrow-up"
                    color="neutral"
                    variant="ghost"
                    size="xs"
                    aria-label="Move task up"
                    :disabled="index === 0"
                    @click="moveTask(index, -1)"
                  />
                  <UButton
                    icon="i-lucide-arrow-down"
                    color="neutral"
                    variant="ghost"
                    size="xs"
                    aria-label="Move task down"
                    :disabled="index === tasks.length - 1"
                    @click="moveTask(index, 1)"
                  />
                  <UButton
                    icon="i-lucide-trash-2"
                    color="error"
                    variant="ghost"
                    size="xs"
                    aria-label="Remove task"
                    :disabled="tasks.length === 1"
                    @click="removeTask(index)"
                  />
                </div>
              </div>
              <label class="mt-3 block">
                <span class="mb-1.5 block text-xs font-medium text-muted">Research question</span>
                <textarea
                  v-model="task.question"
                  rows="2"
                  class="w-full rounded-lg border border-default bg-default px-3 py-2 text-sm text-highlighted outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                />
              </label>
              <label class="mt-3 block">
                <span class="mb-1.5 block text-xs font-medium text-muted">Purpose</span>
                <input
                  v-model="task.purpose"
                  class="h-10 w-full rounded-lg border border-default bg-default px-3 text-sm text-highlighted outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                >
              </label>
              <label class="mt-3 block max-w-40">
                <span class="mb-1.5 block text-xs font-medium text-muted">Maximum actions</span>
                <input
                  v-model.number="task.max_actions"
                  type="number"
                  min="1"
                  max="50"
                  class="h-10 w-full rounded-lg border border-default bg-default px-3 text-sm text-highlighted outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                >
              </label>
              <template v-if="plan.execution_mode === 'discovery'">
                <label class="mt-3 block">
                  <span class="mb-1.5 block text-xs font-medium text-muted">Prerequisite tasks (leave empty for parallel exploration)</span>
                  <select v-model="task.dependencies" multiple class="w-full rounded border border-default bg-default p-2 text-sm">
                    <option v-for="other in tasks.filter(t => t.task_id !== task.task_id)" :key="other.task_id" :value="other.task_id">{{ other.task_id }} · {{ other.question }}</option>
                  </select>
                </label>
                <label class="mt-3 block">
                  <span class="mb-1.5 block text-xs font-medium text-muted">Initial file assignment (within global catalogue)</span>
                  <select v-model="task.source_ids" multiple class="w-full rounded border border-default bg-default p-2 text-sm">
                    <option v-for="file in plan.source_files ?? []" :key="file.doc_id" :value="file.doc_id">{{ file.title }}</option>
                  </select>
                </label>
                <label class="mt-3 block">
                  <span class="mb-1.5 block text-xs font-medium text-muted">Exploration hypotheses (tentative; one per line)</span>
                  <textarea :value="(task.hypotheses ?? []).join('\n')" rows="2" class="w-full rounded border border-default bg-default p-2 text-sm"
                    @input="task.hypotheses = ($event.target as HTMLTextAreaElement).value.split('\n').map(s => s.trim()).filter(Boolean)" />
                </label>
              </template>
            </template>
            <template v-else>
              <div class="flex flex-wrap items-center gap-2">
                <h3 class="font-semibold text-highlighted">
                  {{ task.question }}
                </h3>
                <UBadge
                  v-if="task.priority === 'critical'"
                  color="warning"
                  variant="soft"
                  label="Critical task"
                  size="sm"
                />
              </div>
              <p class="mt-1 text-sm text-muted">
                {{ task.purpose }}
              </p>
              <p v-if="plan.execution_mode === 'discovery'" class="mt-2 text-xs text-muted">
                Starting files: {{ plan.source_files?.filter(file => task.source_ids.includes(file.doc_id)).map(file => file.title).join(', ') }}
              </p>
              <div class="mt-3 flex flex-wrap gap-2 text-xs text-muted">
                <span class="rounded-md bg-elevated px-2 py-1">{{ task.task_id }}</span>
                <span
                  v-if="task.dependencies.length"
                  class="rounded-md bg-elevated px-2 py-1"
                >Dependencies: {{ task.dependencies.join(', ') }}</span>
                <span class="rounded-md bg-elevated px-2 py-1">Up to {{ task.max_actions }} actions</span>
              </div>
              <ul class="mt-3 space-y-1 text-xs text-muted">
                <li v-for="hypothesis in task.hypotheses ?? []" :key="hypothesis">Tentative: {{ hypothesis }}</li>
              </ul>
            </template>
          </div>
        </div>
      </article>
    </div>

    <div
      v-if="editing"
      class="rounded-xl border border-dashed border-default p-4"
    >
      <UButton
        icon="i-lucide-plus"
        color="neutral"
        variant="soft"
        label="Add research task"
        @click="addTask"
      />
      <label class="mt-4 block">
        <span class="mb-1.5 block text-xs font-medium text-muted">Revision note (optional)</span>
        <input
          v-model="revisionNote"
          placeholder="For example: verify the effective date"
          class="h-10 w-full rounded-lg border border-default bg-default px-3 text-sm text-highlighted outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
        >
      </label>
      <p class="mt-3 text-xs text-muted">
        Action budget: {{ totalActions }} / {{ plan.budget.max_actions }}
      </p>
      <p
        v-if="validationError"
        role="alert"
        class="mt-3 text-sm text-error"
      >
        {{ validationError }}
      </p>
    </div>

    <div
      v-else
      class="grid gap-3 border-y border-default py-4 text-sm sm:grid-cols-3"
    >
      <div>
        <p class="text-xs text-muted">
          Plan version
        </p><p class="mt-1 font-medium">
          v{{ plan.version }}
        </p>
      </div>
      <div>
        <p class="text-xs text-muted">
          Maximum runtime
        </p><p class="mt-1 font-medium">
          {{ plan.budget.max_runtime_seconds }} seconds
        </p>
      </div>
      <div>
        <p class="text-xs text-muted">
          Action budget
        </p><p class="mt-1 font-medium">
          {{ plan.tasks.reduce((sum, task) => sum + task.max_actions, 0) }} / {{ plan.budget.max_actions }}
        </p>
      </div>
      <div v-if="plan.execution_mode === 'discovery'">
        <p class="text-xs text-muted">Shared completion token budget</p>
        <p class="mt-1 font-medium">{{ plan.budget.max_tokens.toLocaleString() }} · includes reasoning and review</p>
      </div>
    </div>

    <details v-if="plan.execution_mode === 'discovery'" class="border-t border-default pt-4 text-sm">
      <summary class="cursor-pointer font-medium">Research resource limits</summary>
      <p class="mt-2 text-xs text-muted">These are configurable starting limits, not a quality or currency guarantee. Server-wide spending limits also apply. Changes require a new plan approval.</p>
      <div class="mt-3 grid gap-3 sm:grid-cols-3">
        <label v-for="field in budgetFields" :key="field.key" class="block">
          <span class="block text-xs text-muted">{{ field.label }}</span>
          <input v-if="editing" v-model.number="budget[field.key]" type="number" :min="field.min" :max="field.max" class="mt-1 w-full rounded border border-default bg-default px-2 py-1" />
          <span v-else class="mt-1 block">{{ plan.budget[field.key] ?? budget[field.key] }}</span>
        </label>
      </div>
    </details>

    <div class="flex flex-wrap items-center justify-between gap-3 border-t border-default pt-5">
      <p class="max-w-xl text-xs leading-5 text-muted">
        Saving creates a new plan version that requires approval.
      </p>
      <div
        v-if="editing"
        class="flex gap-2"
      >
        <UButton
          color="neutral"
          variant="ghost"
          label="Discard changes"
          :disabled="revising"
          @click="cancelEditing"
        />
        <UButton
          icon="i-lucide-save"
          label="Save new version"
          :loading="revising"
          :disabled="revising"
          @click="saveRevision"
        />
      </div>
      <div
        v-else
        class="flex flex-wrap gap-2"
      >
        <UButton
          color="neutral"
          variant="ghost"
          label="Cancel research"
          @click="emit('cancel')"
        />
        <UButton
          icon="i-lucide-pencil"
          color="neutral"
          variant="soft"
          label="Edit plan"
          @click="startEditing"
        />
        <UButton
          icon="i-lucide-check"
          label="Approve and start research"
          :loading="approving"
          :disabled="approving"
          @click="emit('approve')"
        />
      </div>
    </div>
  </div>
</template>
