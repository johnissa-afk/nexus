import { render, screen, waitFor } from '@testing-library/react'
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

  it('retries a failed run from the history', async () => {
    const automation = {
      id: 'job1',
      name: 'Nightly backup',
      action: 'backup',
      prompt: '',
      target: '',
      provider: 'ollama',
      interval_minutes: 1440,
      schedule_type: 'interval',
      time_of_day: null,
      days_of_week: '0,1,2,3,4,5,6',
      run_at: null,
      enabled: true,
      authorized: true,
      last_run_at: '2026-12-11T10:00:00+00:00',
      next_run_at: '2026-12-12T10:00:00+00:00',
      last_status: 'error',
      last_error: 'Disk busy',
      run_count: 1,
      then_automation_id: null
    }

    vi.mocked(apiFetch).mockImplementation(async (url, init = {}) => {
      if (url === '/api/automations') {
        return response({
          automations: [automation],
          stats: { enabled: 1, runs: 1 },
          engine_enabled: true,
          timezone: 'UTC+02:00'
        })
      }

      if (url.startsWith('/api/automations/job1/runs')) {
        return response({
          runs: [
            {
              id: 5,
              status: 'error',
              trigger: 'schedule',
              error: 'Disk busy',
              output: null,
              started_at: '2026-12-11T10:00:00+00:00',
              finished_at: '2026-12-11T10:00:02+00:00'
            }
          ]
        })
      }

      if (url === '/api/automations/job1/runs/5/retry') {
        return response({ run: { id: 6, status: 'success' } })
      }

      return response({}, { ok: false, status: 404 })
    })

    const user = userEvent.setup()
    render(<Automations />)

    await user.click(await screen.findByRole('button', { name: /RUN HISTORY/ }))

    expect(await screen.findByText(/2\.0 s/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /RETRY/ }))

    await waitFor(() => {
      expect(apiFetch).toHaveBeenCalledWith(
        '/api/automations/job1/runs/5/retry',
        { method: 'POST' }
      )
    })
  })
})
