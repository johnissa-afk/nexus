import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import Automations from '../Automations'
import { apiFetch } from '../api'

vi.mock('../api', () => ({ apiFetch: vi.fn() }))

function response(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

describe('Automations templates and chaining', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
    vi.mocked(apiFetch).mockResolvedValue(
      response({
        automations: [],
        stats: {},
        engine_enabled: true,
        timezone: 'UTC+02:00'
      })
    )
  })

  it('prefills the form from a template without saving', async () => {
    const user = userEvent.setup()
    render(<Automations />)

    expect(await screen.findByText('TEMPLATES')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Daily backup' }))

    expect(screen.getByLabelText('NAME')).toHaveValue('Daily backup')
    expect(screen.getByLabelText('ACTION')).toHaveValue('backup')
    expect(screen.getByDisplayValue('02:00')).toBeInTheDocument()

    // Prefilling must not create anything on its own.
    expect(
      vi.mocked(apiFetch).mock.calls.filter(
        ([url, init]) => url === '/api/automations' && init?.method === 'POST'
      )
    ).toHaveLength(0)
  })
})
