import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App'

function response(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

function authStatus(overrides = {}) {
  return {
    auth_enabled: true,
    setup_required: false,
    authenticated: false,
    username: null,
    session_hours: 24,
    idle_minutes: 15,
    webauthn_enabled: true,
    webauthn_credentials: 0,
    ...overrides
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('App authentication gate', () => {
  it('shows the login screen and no dashboard content when signed out', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(response(authStatus()))
    )

    render(<App />)

    expect(screen.getByText('NEXUS / SECURE BOOT')).toBeInTheDocument()
    expect(
      await screen.findByRole('heading', { name: 'Sign in to continue' })
    ).toBeInTheDocument()
    expect(screen.queryByText('JARVIS AI')).not.toBeInTheDocument()
    expect(screen.queryByText('PERSONAL COMMAND CENTER')).not.toBeInTheDocument()
  })

  it('shows first-run setup when no account exists', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        response(authStatus({ setup_required: true }))
      )
    )

    render(<App />)

    expect(
      await screen.findByRole('heading', { name: 'Create your local account' })
    ).toBeInTheDocument()
  })

  it('signs out automatically after the idle window', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const state = { authed: true }

    const fetchMock = vi.fn(async input => {
      const url = typeof input === 'string' ? input : input.url

      if (url === '/api/auth/status') {
        return response(
          authStatus({
            authenticated: state.authed,
            username: state.authed ? 'operator' : null,
            idle_minutes: 1
          })
        )
      }

      if (url === '/api/auth/logout') {
        state.authed = false
        return response({ ok: true })
      }

      if (url === '/api/health') return response({ version: '0.11.0' })
      if (url === '/api/ai/status') return response({ providers: {} })
      if (url === '/api/conversations') return response({ conversations: [] })
      if (url === '/api/backup') return response({ backups: [] })
      if (url === '/api/briefing') return response({})
      if (url.startsWith('/api/notifications')) {
        return response({ items: [], settings: { enabled: false } })
      }

      return response({})
    })

    vi.stubGlobal('fetch', fetchMock)

    render(<App />)

    const headings = await screen.findAllByText('JARVIS AI')
    expect(headings.length).toBeGreaterThan(0)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(61_000)
    })

    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent(
        'Signed out after 1 minutes of inactivity.'
      )
    )
    expect(
      screen.getByRole('heading', { name: 'Sign in to continue' })
    ).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith('/api/auth/logout', {
      method: 'POST'
    })
  })

  it('signs out from the sidebar without passing the click event as a notice', async () => {
    const state = { authed: true }

    const fetchMock = vi.fn(async input => {
      const url = typeof input === 'string' ? input : input.url

      if (url === '/api/auth/status') {
        return response(
          authStatus({
            authenticated: state.authed,
            username: state.authed ? 'operator' : null
          })
        )
      }

      if (url === '/api/auth/logout') {
        state.authed = false
        return response({ ok: true })
      }

      if (url === '/api/health') return response({ version: '0.11.0' })
      if (url === '/api/ai/status') return response({ providers: {} })
      if (url === '/api/conversations') return response({ conversations: [] })
      if (url === '/api/backup') return response({ backups: [] })
      if (url === '/api/briefing') return response({})
      if (url.startsWith('/api/notifications')) {
        return response({ items: [], settings: { enabled: false } })
      }

      return response({})
    })

    vi.stubGlobal('fetch', fetchMock)

    render(<App />)

    await screen.findAllByText('JARVIS AI')

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    })

    expect(
      await screen.findByRole('heading', { name: 'Sign in to continue' })
    ).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith('/api/auth/logout', {
      method: 'POST'
    })
  })
})
