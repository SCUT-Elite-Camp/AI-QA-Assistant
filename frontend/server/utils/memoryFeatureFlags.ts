const ENABLED_VALUES = new Set(['1', 'true', 'yes', 'on'])
import { cacheConfiguration } from './contentCache'

export interface MemoryFeatureFlags {
  persistentMemoryEnabled: boolean
}

export class MemoryFeatureConfigurationError extends Error {
  readonly code = 'memory_cache_configuration_invalid'

  constructor () {
    super('memory_cache_configuration_invalid')
    this.name = 'MemoryFeatureConfigurationError'
  }
}

function isEnabled (
  value: string | undefined
): boolean {
  return ENABLED_VALUES.has(value?.trim().toLowerCase() ?? '')
}

/**
 * Parse Memory flags only on the server and fail closed for unknown values.
 * A cache is optional, but explicit enablement requires server-only settings.
 */
export function getMemoryFeatureFlags (
  environment: Record<string, string | undefined> = process.env
): MemoryFeatureFlags {
  if (isEnabled(environment.MEMORY_CACHE_ENABLED)) {
    try { cacheConfiguration(environment) } catch { throw new MemoryFeatureConfigurationError() }
  }

  return {
    persistentMemoryEnabled: isEnabled(environment.PERSISTENT_MEMORY_ENABLED),
  }
}

export function shouldUsePersistentMemory (
  isAuthenticated: boolean,
  environment?: Record<string, string | undefined>
): boolean {
  const flags = getMemoryFeatureFlags(environment)
  return isAuthenticated && flags.persistentMemoryEnabled
}
