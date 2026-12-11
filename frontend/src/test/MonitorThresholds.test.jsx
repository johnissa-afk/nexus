import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import MonitorThresholds from '../MonitorThresholds'
import { apiFetch } from '../api'

vi.mock('../api', () => ({ apiFetch: vi.fn() }))

function response(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

const LIMITS = {
  cpu_warn: 85,
  cpu_crit: 95,
  memory_warn: 80,
  memory_crit: 92,
  disk_warn: 80,
  disk_crit: 92
}

describe('MonitorThresholds', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
    vi.mocked(apiFetch).mockImplementation(async (url, init = {}) => {
      if (url === '/api/monitor/thresholds' && (!init.method || init.method === 'GET')) {
        return response({ thresholds: LIMITS })
      }

      if (url === '/api/monitor/thresholds' && init.method === 'PUT') {
        return response({ thresholds: JSON.parse(init.body) })
      }

      return response({}, { ok: false, status: 404 })
    })
  })

  it('edits and saves thresholds', async () => {
    const onSaved = vi.fn()
    const user = userEvent.setup()
    render(<MonitorThresholds onSaved={onSaved} />)

    const cpuWarn = await screen.findByLabelText('CPU warning %')
    await user.clear(cpuWarn)
    await user.type(cpuWarn, '70')
    await user.click(screen.getByRole('button', { name: /SAVE THRESHOLDS/ }))

    await waitFor(() => {
      const put = vi.mocked(apiFetch).mock.calls.find(
        ([url, init]) => url === '/api/monitor/thresholds' && init?.method === 'PUT'
      )

      expect(put).toBeTruthy()
      expect(JSON.parse(put[1].body)).toMatchObject({ cpu_warn: 70, cpu_crit: 95 })
    })

    expect(await screen.findByText('Thresholds saved.')).toBeInTheDocument()
    expect(onSaved).toHaveBeenCalled()
  })

  it('shows a validation error from the API', async () => {
    vi.mocked(apiFetch).mockImplementation(async (url, init = {}) => {
      if (init.method === 'PUT') {
        return response(
          { detail: 'CPU warning threshold must be lower than its critical threshold.' },
          { ok: false, status: 400 }
        )
      }

      return response({ thresholds: LIMITS })
    })

    const user = userEvent.setup()
    render(<MonitorThresholds />)

    const cpuWarn = await screen.findByLabelText('CPU warning %')
    await user.clear(cpuWarn)
    await user.type(cpuWarn, '99')
    await user.click(screen.getByRole('button', { name: /SAVE THRESHOLDS/ }))

    expect(
      await screen.findByText(/must be lower than its critical threshold/)
    ).toBeInTheDocument()
  })
})
