export function githubCallbackUrl(requestUrl: URL, environment: Record<string, string | undefined> = process.env): string {
  const configured = environment.APP_PUBLIC_URL?.trim()
  if (!configured) return `${requestUrl.origin}/auth/github`
  const origin = new URL(configured)
  if (origin.protocol !== 'https:' || origin.username || origin.password || origin.pathname !== '/' || origin.search || origin.hash) {
    throw new Error('Invalid APP_PUBLIC_URL')
  }
  return `${origin.origin}/auth/github`
}

export function githubUserAllowed(username: string, environment: Record<string, string | undefined> = process.env): boolean {
  const configured = environment.GITHUB_ALLOWED_USERS?.trim()
  // Remote deployments require an explicit list. Existing local deployments
  // retain their login contract when neither remote setting is configured.
  if (!configured) return !environment.APP_PUBLIC_URL?.trim()
  const users = configured.split(',').map(value => value.trim().toLowerCase()).filter(Boolean)
  return users.includes(username.toLowerCase())
}
