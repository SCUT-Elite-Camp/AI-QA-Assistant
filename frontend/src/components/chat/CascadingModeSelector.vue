<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(defineProps<{
  modelValue?: 'auto' | 'fast' | 'thinking'
  disabled?: boolean
  expandOnHover?: boolean
}>(), {
  modelValue: 'fast',
  disabled: false,
  expandOnHover: false
})

const emit = defineEmits<{
  (e: 'update:modelValue', val: 'auto' | 'fast' | 'thinking'): void
  (e: 'change', val: 'auto' | 'fast' | 'thinking'): void
}>()

interface ModeConfig {
  id: 'auto' | 'fast' | 'thinking'
  label: string
  dotClass: string
}

const modes: ModeConfig[] = [
  {
    id: 'auto',
    label: 'Auto',
    dotClass: 'bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.8)]'
  },
  {
    id: 'fast',
    label: 'Fast',
    dotClass: 'bg-amber-400 shadow-[0_0_8px_rgba(251,191,36,0.8)]'
  },
  {
    id: 'thinking',
    label: 'Thinking',
    dotClass: 'bg-purple-400 shadow-[0_0_8px_rgba(192,132,252,0.8)]'
  }
]

const defaultMode: ModeConfig = {
  id: 'fast',
  label: 'Fast',
  dotClass: 'bg-amber-400 shadow-[0_0_8px_rgba(251,191,36,0.8)]'
}

const currentMode = computed(() => {
  return modes.find(m => m.id === props.modelValue) || defaultMode
})
const modeDescriptions: Record<ModeConfig['id'], string> = {
  fast: 'One generation for straightforward questions',
  thinking: 'More time for multi-step research and source comparison',
  auto: 'Fast for straightforward questions, Thinking for complex ones'
}
const modeTitle = computed(() => `Current mode: ${currentMode.value.label}. ${modeDescriptions[currentMode.value.id]}. Click to toggle.`)

function cycleNext() {
  const currentIndex = modes.findIndex(m => m.id === props.modelValue)
  const nextIndex = (currentIndex + 1) % modes.length
  const nextMode = modes[nextIndex]?.id ?? defaultMode.id
  emit('update:modelValue', nextMode)
  emit('change', nextMode)
}
</script>

<template>
  <!-- Expand on hover mode: minimal circle with glowing colored dot, expands to pill on hover -->
  <button
    v-if="props.expandOnHover"
    type="button"
    :disabled="props.disabled"
    :aria-label="`Mode: ${currentMode.label}`"
    :title="modeTitle"
    :class="[
      'group relative h-8.5 sm:h-9 rounded-full cursor-pointer flex items-center border shadow-2xs select-none active:scale-95 shrink-0 transition-all duration-300 ease-out overflow-hidden',
      'min-w-[34px] max-w-[34px] sm:min-w-[36px] sm:max-w-[36px] hover:max-w-[140px] justify-center hover:justify-start px-0 hover:px-3',
      'bg-zinc-100 hover:bg-zinc-200/80 dark:bg-zinc-800/90 dark:hover:bg-zinc-700/80 border-zinc-200/90 dark:border-zinc-700/70 text-zinc-800 dark:text-zinc-100',
      props.disabled ? 'opacity-50 cursor-not-allowed' : ''
    ]"
    @click="cycleNext"
  >
    <Transition name="roller-slide">
      <div
        :key="currentMode.id"
        class="flex items-center shrink-0 whitespace-nowrap select-none font-sans"
      >
        <span
          class="w-2.5 h-2.5 rounded-full shrink-0 transition-transform duration-200 group-hover:scale-110"
          :class="currentMode.dotClass"
        />
        <span
          class="max-w-0 opacity-0 group-hover:max-w-24 group-hover:opacity-100 group-hover:ml-2 transition-all duration-300 ease-out overflow-hidden text-xs sm:text-sm font-medium leading-none text-zinc-700 dark:text-zinc-200"
        >
          {{ currentMode.label }}
        </span>
      </div>
    </Transition>
  </button>

  <!-- Standard mode (full pill display with roller transition) -->
  <button
    v-else
    type="button"
    :disabled="props.disabled"
    :aria-label="`Mode: ${currentMode.label}`"
    :title="modeTitle"
    :class="[
      'h-9 px-3.5 sm:px-4 rounded-full text-sm font-medium tracking-normal transition-all duration-200 cursor-pointer flex items-center justify-center border shadow-2xs select-none overflow-hidden relative active:scale-95 shrink-0',
      'bg-zinc-100 hover:bg-zinc-200/80 dark:bg-zinc-800/90 dark:hover:bg-zinc-700/80 border-zinc-200/90 dark:border-zinc-700/70 text-zinc-800 dark:text-zinc-100 hover:text-zinc-950 dark:hover:text-white',
      props.disabled ? 'opacity-50 cursor-not-allowed' : ''
    ]"
    @click="cycleNext"
  >
    <Transition name="roller-slide">
      <div
        :key="currentMode.id"
        class="flex items-center gap-2 whitespace-nowrap select-none font-sans"
      >
        <span class="w-2 h-2 rounded-full shrink-0" :class="currentMode.dotClass" />
        <span class="text-sm font-medium leading-none">{{ currentMode.label }}</span>
      </div>
    </Transition>
  </button>
</template>

<style scoped>
.roller-slide-enter-active,
.roller-slide-leave-active {
  transition: transform 0.22s cubic-bezier(0.16, 1, 0.3, 1), opacity 0.18s ease;
}

.roller-slide-enter-from {
  opacity: 0;
  transform: translateY(-100%);
}

.roller-slide-leave-to {
  opacity: 0;
  transform: translateY(100%);
}

.roller-slide-leave-active {
  position: absolute;
}
</style>
