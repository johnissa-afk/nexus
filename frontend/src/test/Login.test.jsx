import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import Login from '../Login'

function response(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

function renderLogin(overrides = {}) {
  const props = {
    setup: false,
    helloAvailable: false,
    onSignedIn: vi.fn(),
    onNeedsSetup: vi.fn(),
    ...overrides
  }

  render(<Login {...props} />)
  return props
}

async function signIn(username = 'operator', password = 'correct-horse-9') {
  const user = userEvent.setup()

  await user.type(screen.getByLabelText('USERNAME'), username)
  await user.type(screen.getByLabelText(/^PASSWORD$/), password)
  await user.click(screen.getByRole('button', { name: /UNLOCK DASHBOARD/ }))

  return user
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Login', () => {
  it('shows the password sign-in form by default', () => {
    renderLogin()

    expect(screen.getByRole('heading', { name: 'Sign in to continue' })).toBeInTheDocument()
    expect(screen.getByLabelText('USERNAME')).toBeInTheDocument()
    expect(screen.queryByLabelText('CONFIRM PASSWORD')).not.toBeInTheDocument()
  })

  it('shows the first-run setup form when no account exists', () => {
    renderLogin({ setup: true })

    expect(screen.getByRole('heading', { name: 'Create your local account' })).toBeInTheDocument()
    expect(screen.getByLabelText('CONFIRM PASSWORD')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /CREATE ACCOUNT/ })).toBeInTheDocument()
  })

  it('shows an idle sign-out notice', () => {
    renderLogin({ notice: 'Signed out after 15 minutes of inactivity.' })

    expect(screen.getByRole('status')).toHaveTextContent(
      'Signed out after 15 minutes of inactivity.'
    )
  })

  it('signs in and reports the username', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      response({ username: 'operator', session_hours: 24 })
    )
    vi.stubGlobal('fetch', fetchMock)
    const { onSignedIn } = renderLogin()

    await signIn()

    await waitFor(() => expect(onSignedIn).toHaveBeenCalledWith('operator'))
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/auth/login',
      expect.objectContaining({ method: 'POST' })
    )
  })

  it('shows the server message when the password is rejected', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        response({ detail: 'Invalid username or password.' }, { ok: false, status: 401 })
      )
    )
    renderLogin()

    await signIn()

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Invalid username or password.'
    )
  })

  it('falls back to setup when the server reports no account', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        response({ detail: 'No account exists.' }, { ok: false, status: 409 })
      )
    )
    const { onNeedsSetup } = renderLogin()

    await signIn()

    await waitFor(() => expect(onNeedsSetup).toHaveBeenCalled())
    expect(await screen.findByRole('alert')).toHaveTextContent('No account exists.')
  })

  it('rejects mismatched setup passwords before calling the backend', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    renderLogin({ setup: true })
    const user = userEvent.setup()

    await user.type(screen.getByLabelText('USERNAME'), 'operator')
    await user.type(screen.getByLabelText(/^PASSWORD$/), 'correct-horse-9')
    await user.type(screen.getByLabelText('CONFIRM PASSWORD'), 'different-horse-9')
    await user.click(screen.getByRole('button', { name: /CREATE ACCOUNT/ }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Passwords do not match.')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('creates the account through the setup endpoint', async () => {
    const fetchMock = vi.fn().mockResolvedValue(response({ username: 'operator' }))
    vi.stubGlobal('fetch', fetchMock)
    const { onSignedIn } = renderLogin({ setup: true })
    const user = userEvent.setup()

    await user.type(screen.getByLabelText('USERNAME'), 'operator')
    await user.type(screen.getByLabelText(/^PASSWORD$/), 'correct-horse-9')
    await user.type(screen.getByLabelText('CONFIRM PASSWORD'), 'correct-horse-9')
    await user.click(screen.getByRole('button', { name: /CREATE ACCOUNT/ }))

    await waitFor(() => expect(onSignedIn).toHaveBeenCalledWith('operator'))
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/auth/setup',
      expect.objectContaining({ method: 'POST' })
    )
  })

  it('explains when the local backend cannot be reached', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    renderLogin()

    await signIn()

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Cannot reach the local backend. Start it and try again.'
    )
  })
})
