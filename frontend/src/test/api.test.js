import { afterEach, describe, expect, it, vi } from 'vitest'

import { apiFetch, setUnauthorizedHandler } from '../api'

let cleanupHandler = null

function installResponse(status) {
  const handler = vi.fn()
  cleanupHandler = setUnauthorizedHandler(handler)
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ status }))
  return handler
}

afterEach(() => {
  cleanupHandler?.()
  cleanupHandler = null
  vi.unstubAllGlobals()
})

describe('apiFetch unauthorized handling', () => {
  it('notifies the app when a protected endpoint returns 401', async () => {
    const handler = installResponse(401)

    await apiFetch('/api/health')

    expect(handler).toHaveBeenCalledTimes(1)
  })

  it('leaves auth endpoints to handle their own 401 responses', async () => {
    const handler = installResponse(401)

    await apiFetch('/api/auth/login')
    await apiFetch('/api/auth/status')

    expect(handler).not.toHaveBeenCalled()
  })

  it('ignores 401 responses outside the API prefix', async () => {
    const handler = installResponse(401)

    await apiFetch('/health')

    expect(handler).not.toHaveBeenCalled()
  })

  it('does not treat other error statuses as an expired session', async () => {
    const handler = installResponse(500)

    await apiFetch('/api/health')

    expect(handler).not.toHaveBeenCalled()
  })

  it('returns the original response to the caller', async () => {
    installResponse(200)

    const response = await apiFetch('/api/health')

    expect(response.status).toBe(200)
  })
})
