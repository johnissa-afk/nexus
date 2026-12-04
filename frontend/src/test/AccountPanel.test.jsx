import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import AccountPanel from '../AccountPanel'
import { apiFetch } from '../api'

vi.mock('../api', () => ({ apiFetch: vi.fn() }))
vi.mock('../webauthn', () => ({
  registerWindowsHello: vi.fn(),
  supportsWindowsHello: () => false
}))

const NOW = '2026-12-04T08:00:00+00:00'
const LATER = '2026-12-04T20:00:00+00:00'

function response(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

function makeSessions() {
  return [
    {
      id: 1,
      current: true,
      label: 'Chrome on Windows',
      created_at: NOW,
      last_seen_at: NOW,
      expires_at: LATER,
      ip: '127.0.0.1'
    },
    {
      id: 2,
      current: false,
      label: 'Firefox on Windows',
      created_at: NOW,
      last_seen_at: NOW,
      expires_at: LATER,
      ip: '127.0.0.1'
    }
  ]
}

let sessions = makeSessions()

function installApi() {
  apiFetch.mockImplementation(async (url, init = {}) => {
    if (url === '/api/auth/webauthn/credentials') {
      return response({ credentials: [] })
    }

    if (url === '/api/auth/sessions') {
      return response({ sessions })
    }

    if (url.startsWith('/api/auth/activity')) {
      return response({
        events: [
          {
            kind: 'login',
            detail: 'Password sign-in',
            ip: '127.0.0.1',
            created_at: NOW
          },
          {
            kind: 'session_revoked',
            detail: 'Another session signed out',
            ip: '127.0.0.1',
            created_at: NOW
          }
        ]
      })
    }

    if (url === '/api/auth/sessions/revoke-others') {
      sessions = sessions.filter(item => item.current)
      return response({ revoked: 1 })
    }

    if (url.startsWith('/api/auth/sessions/') && init.method === 'DELETE') {
      const id = Number(url.split('/').pop())
      const target = sessions.find(item => item.id === id)
      sessions = sessions.filter(item => item.id !== id)
      return response({ ok: true, current: Boolean(target?.current) })
    }

    return response({ detail: 'Unexpected request' }, { ok: false, status: 404 })
  })
}

function renderPanel(overrides = {}) {
  const props = {
    open: true,
    username: 'operator',
    onClose: vi.fn(),
    onSignOut: vi.fn(),
    onCredentialsChange: vi.fn(),
    ...overrides
  }

  render(<AccountPanel {...props} />)
  return props
}

beforeEach(() => {
  sessions = makeSessions()
  installApi()
  vi.spyOn(window, 'confirm').mockReturnValue(true)
})

describe('AccountPanel sessions', () => {
  it('lists active sessions and security activity', async () => {
    renderPanel()

    expect(await screen.findByText('Chrome on Windows')).toBeInTheDocument()
    expect(screen.getByText('Firefox on Windows')).toBeInTheDocument()
    expect(screen.getByText('THIS DEVICE')).toBeInTheDocument()
    expect(screen.getByText('PASSWORD SIGN-IN')).toBeInTheDocument()
    expect(screen.getByText('SESSION REVOKED')).toBeInTheDocument()
  })

  it('revokes another session and refreshes the list', async () => {
    renderPanel()
    const user = userEvent.setup()

    const row = (await screen.findByText('Firefox on Windows')).closest('li')
    await user.click(within(row).getByRole('button', { name: /REVOKE/ }))

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith('/api/auth/sessions/2', {
        method: 'DELETE'
      })
    )
    expect(await screen.findByRole('status')).toHaveTextContent(
      'That session was signed out.'
    )
    expect(screen.queryByText('Firefox on Windows')).not.toBeInTheDocument()
  })

  it('signs out of the current session', async () => {
    const { onSignOut } = renderPanel()
    const user = userEvent.setup()

    const row = (await screen.findByText('Chrome on Windows')).closest('li')
    await user.click(within(row).getByRole('button', { name: /SIGN OUT/ }))

    await waitFor(() => expect(onSignOut).toHaveBeenCalledTimes(1))
  })

  it('revokes every other session', async () => {
    renderPanel()
    const user = userEvent.setup()

    await user.click(
      await screen.findByRole('button', { name: /SIGN OUT OTHER SESSIONS/ })
    )

    expect(await screen.findByRole('status')).toHaveTextContent(
      '1 other session(s) signed out.'
    )
    expect(screen.queryByText('Firefox on Windows')).not.toBeInTheDocument()
    expect(screen.getByText('Chrome on Windows')).toBeInTheDocument()
  })

  it('reports a failure to load sessions', async () => {
    apiFetch.mockImplementation(async url => {
      if (url === '/api/auth/webauthn/credentials') {
        return response({ credentials: [] })
      }

      if (url === '/api/auth/sessions') {
        return response({ detail: 'Session store unavailable.' }, { ok: false, status: 500 })
      }

      return response({ events: [] })
    })

    renderPanel()

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Session store unavailable.'
    )
  })

  it('does not render while closed', () => {
    renderPanel({ open: false })

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
