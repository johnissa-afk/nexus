import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import Alerts from '../Alerts'
import { apiFetch } from '../api'

vi.mock('../api', () => ({ apiFetch: vi.fn() }))

function response(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

describe('Alert rule presets', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
    vi.mocked(apiFetch).mockImplementation(async url => {
      if (url === '/api/alerts/rules') return response({ rules: [] })
      if (url.startsWith('/api/alerts/events')) return response({ events: [] })
      if (url === '/api/automations') {
        return response({ automations: [], engine_enabled: true })
      }

      return response({}, { ok: false, status: 404 })
    })
  })

  it('fills the form from a preset without creating a rule', async () => {
    const user = userEvent.setup()
    render(<Alerts />)

    await user.click(await screen.findByRole('button', { name: 'High CPU (5 min)' }))

    expect(screen.getByPlaceholderText('Rule name')).toHaveValue(
      'High CPU for 5 minutes'
    )
    expect(screen.getByPlaceholderText('Threshold')).toHaveValue(90)
    expect(screen.getByPlaceholderText('For minutes')).toHaveValue(5)
    expect(screen.getByPlaceholderText('Cooldown')).toHaveValue(30)

    expect(
      vi.mocked(apiFetch).mock.calls.filter(
        ([url, init]) => url === '/api/alerts/rules' && init?.method === 'POST'
      )
    ).toHaveLength(0)
  })

  it('prefills an event preset with zero duration', async () => {
    const user = userEvent.setup()
    render(<Alerts />)

    await user.click(await screen.findByRole('button', { name: 'New LAN device' }))

    expect(screen.getByPlaceholderText('Rule name')).toHaveValue(
      'New device joined the network'
    )
    expect(screen.queryByPlaceholderText('Threshold')).not.toBeInTheDocument()
  })
})
