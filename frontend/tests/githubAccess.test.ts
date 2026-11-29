import { describe, expect, it } from 'vitest'
import { githubCallbackUrl, githubUserAllowed } from '../server/utils/githubAccess'

describe('remote GitHub login', () => {
  const remote = { APP_PUBLIC_URL: 'https://example.ngrok-free.dev', GITHUB_ALLOWED_USERS: 'Alice, bob' }
  it('uses the configured HTTPS callback instead of the incoming proxy host or protocol', () => {
    expect(githubCallbackUrl(new URL('http://localhost:3000/auth/github?code=secret'), remote)).toBe('https://example.ngrok-free.dev/auth/github')
  })
  it('denies missing lists and unlisted users on public deployments', () => {
    expect(githubUserAllowed('Alice', { APP_PUBLIC_URL: remote.APP_PUBLIC_URL })).toBe(false)
    expect(githubUserAllowed('mallory', remote)).toBe(false)
    expect(githubUserAllowed('ALICE', remote)).toBe(true)
    expect(githubUserAllowed('bob', remote)).toBe(true)
  })
  it('rejects unsafe public origins', () => {
    for (const url of ['http://example.com', 'https://user:secret@example.com', 'https://example.com/path', 'https://example.com?x=1']) {
      expect(() => githubCallbackUrl(new URL('http://localhost'), { APP_PUBLIC_URL: url })).toThrow()
    }
  })
  it('preserves the local contract without remote settings', () => {
    expect(githubUserAllowed('local', {})).toBe(true)
    expect(githubCallbackUrl(new URL('http://localhost:3000/auth/github'), {})).toBe('http://localhost:3000/auth/github')
  })
})
