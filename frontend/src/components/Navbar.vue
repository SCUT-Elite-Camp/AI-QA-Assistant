<script setup lang="ts">
import { useUserSession } from '../composables/useUserSession'
const { loggedIn, user } = useUserSession()
</script>

<template>
  <UDashboardNavbar
    class="absolute top-0 inset-x-0 border-b-0 z-10 backdrop-blur lg:backdrop-blur-none pointer-events-none sm:px-4"
    :ui="{ left: 'pointer-events-auto min-w-0', right: 'pointer-events-auto' }"
  >
    <template #left>
      <slot name="title" />
    </template>

    <template #right>
      <slot />

      <a
        v-if="!loggedIn"
        href="/auth/github"
        class="inline-flex items-center rounded-md bg-primary px-3 py-2 text-sm font-medium text-inverted"
      >Sign in with GitHub</a>

      <UButton
        v-if="user?.role === 'admin'"
        to="/admin"
        color="neutral"
        variant="ghost"
        icon="i-lucide-shield-check"
        title="Admin Console"
        aria-label="Admin Panel"
      />

      <UColorModeButton />

      <slot name="right-end" />

    </template>
  </UDashboardNavbar>
</template>
