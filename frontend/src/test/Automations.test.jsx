import { render, screen, waitFor, within } from '@testing-library/react'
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

    vi.mocked(apiFetch).mockImplementation(async (url) => {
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

  it('submits retry and recovery preferences when creating a job', async () => {
    const user = userEvent.setup()
    render(<Automations />)

    await screen.findByText('TEMPLATES')
    await user.type(screen.getByLabelText('NAME'), 'Retry report')
    await user.selectOptions(screen.getByLabelText('ON FAILURE, RETRY'), '2')
    await user.click(screen.getByRole('checkbox', { name: /recovery notice/i }))
    await user.click(screen.getByRole('checkbox', { name: /I authorize this automation/i }))
    await user.click(screen.getByRole('button', { name: /CREATE & ENABLE/i }))

    await waitFor(() => {
      const post = vi.mocked(apiFetch).mock.calls.find(
        ([url, init]) => url === '/api/automations' && init?.method === 'POST'
      )
      expect(post).toBeTruthy()
      const body = JSON.parse(post[1].body)
      expect(body.max_retries).toBe(2)
      expect(body.notify_recovery).toBe(false)
      expect(body.authorized).toBe(true)
    })
  })

  it('shows a pending retry and attempt numbers in run history', async () => {
    const automation = {
      id: 'job2',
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
      run_count: 2,
      then_automation_id: null,
      max_retries: 2,
      notify_recovery: true,
      retry_at: '2026-12-11T10:05:00+00:00',
      retry_count: 1
    }

    vi.mocked(apiFetch).mockImplementation(async (url) => {
      if (url === '/api/automations') {
        return response({
          automations: [automation],
          stats: { enabled: 1, runs: 2 },
          engine_enabled: true,
          timezone: 'UTC+02:00'
        })
      }

      if (url.startsWith('/api/automations/job2/runs')) {
        return response({
          runs: [
            {
              id: 8,
              status: 'error',
              trigger: 'auto_retry',
              attempt: 2,
              error: 'Disk busy',
              output: null,
              started_at: '2026-12-11T10:05:00+00:00',
              finished_at: '2026-12-11T10:05:02+00:00'
            }
          ]
        })
      }

      return response({}, { ok: false, status: 404 })
    })

    const user = userEvent.setup()
    render(<Automations />)

    expect(await screen.findByText('attempt 2')).toBeInTheDocument()
    expect(screen.getByText(/^RETRY/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /RUN HISTORY/ }))

    expect(await screen.findByText(/auto retry · attempt 2/)).toBeInTheDocument()
  })

  it('edits retry and recovery preferences', async () => {
    const automation = {
      id: 'job3',
      name: 'Nightly backup',
      action: 'backup',
      prompt: '',
      target: '',
      provider: 'ollama',
      interval_minutes: 1440,
      schedule_type: 'interval',
      time_of_day: '08:00',
      days_of_week: '0,1,2,3,4,5,6',
      run_at: null,
      enabled: true,
      authorized: true,
      last_run_at: null,
      next_run_at: '2026-12-12T10:00:00+00:00',
      last_status: null,
      last_error: null,
      run_count: 0,
      then_automation_id: null,
      max_retries: 2,
      notify_recovery: false
    }

    vi.mocked(apiFetch).mockImplementation(async (url, init) => {
      if (url === '/api/automations') {
        return response({
          automations: [automation],
          stats: { enabled: 1, runs: 0 },
          engine_enabled: true,
          timezone: 'UTC+02:00'
        })
      }

      if (url === '/api/automations/job3' && init?.method === 'PATCH') {
        return response({ ...automation })
      }

      return response({}, { ok: false, status: 404 })
    })

    const user = userEvent.setup()
    render(<Automations />)

    await user.click(await screen.findByRole('button', { name: /EDIT/i }))

    const editForm = document.querySelector('.automation-edit')
    await user.selectOptions(
      within(editForm).getByLabelText('ON FAILURE, RETRY'),
      '3'
    )

    const recovery = within(editForm).getByRole('checkbox', {
      name: /recovery notice/i
    })
    expect(recovery).not.toBeChecked()
    await user.click(recovery)
    await user.click(within(editForm).getByRole('button', { name: /SAVE CHANGES/i }))

    await waitFor(() => {
      const patch = vi.mocked(apiFetch).mock.calls.find(
        ([url, init]) => url === '/api/automations/job3' && init?.method === 'PATCH'
      )
      expect(patch).toBeTruthy()
      const body = JSON.parse(patch[1].body)
      expect(body.max_retries).toBe(3)
      expect(body.notify_recovery).toBe(true)
    })
  })

  it('creates a job from a cron expression preset', async () => {
    const user = userEvent.setup()
    render(<Automations />)

    await screen.findByText('TEMPLATES')
    await user.type(screen.getByLabelText('NAME'), 'Monthly report')
    await user.click(screen.getByRole('button', { name: 'Cron expression' }))
    await user.click(screen.getByRole('button', { name: 'Monthly · 1st at 09:00' }))
    expect(screen.getByLabelText('CRON EXPRESSION')).toHaveValue('0 9 1 * *')
    await user.click(screen.getByRole('checkbox', { name: /I authorize this automation/i }))
    await user.click(screen.getByRole('button', { name: /CREATE & ENABLE/i }))

    await waitFor(() => {
      const post = vi.mocked(apiFetch).mock.calls.find(
        ([url, init]) => url === '/api/automations' && init?.method === 'POST'
      )
      expect(post).toBeTruthy()
      const body = JSON.parse(post[1].body)
      expect(body.schedule_type).toBe('cron')
      expect(body.cron_expression).toBe('0 9 1 * *')
      expect(body.time_of_day).toBeNull()
      expect(body.run_at).toBeNull()
    })
  })

  it('shows and edits a cron schedule', async () => {
    const automation = {
      id: 'job4',
      name: 'Weekday digest',
      action: 'monitor_report',
      prompt: '',
      target: '',
      provider: 'ollama',
      interval_minutes: 60,
      schedule_type: 'cron',
      time_of_day: null,
      days_of_week: '0,1,2,3,4,5,6',
      run_at: null,
      cron_expression: '30 8 * * 1-5',
      enabled: true,
      authorized: true,
      last_run_at: null,
      next_run_at: '2026-12-14T06:30:00+00:00',
      last_status: null,
      last_error: null,
      run_count: 0,
      then_automation_id: null,
      max_retries: 0,
      notify_recovery: true
    }

    vi.mocked(apiFetch).mockImplementation(async (url, init) => {
      if (url === '/api/automations') {
        return response({
          automations: [automation],
          stats: { enabled: 1, runs: 0 },
          engine_enabled: true,
          timezone: 'UTC+02:00'
        })
      }

      if (url === '/api/automations/job4' && init?.method === 'PATCH') {
        return response({ ...automation })
      }

      return response({}, { ok: false, status: 404 })
    })

    const user = userEvent.setup()
    render(<Automations />)

    expect(await screen.findByText('cron 30 8 * * 1-5')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /EDIT/i }))

    const editForm = document.querySelector('.automation-edit')
    const cronInput = within(editForm).getByLabelText('CRON EXPRESSION')
    expect(cronInput).toHaveValue('30 8 * * 1-5')
    await user.clear(cronInput)
    await user.type(cronInput, '0 9 1 * *')
    await user.click(within(editForm).getByRole('button', { name: /SAVE CHANGES/i }))

    await waitFor(() => {
      const patch = vi.mocked(apiFetch).mock.calls.find(
        ([url, init]) => url === '/api/automations/job4' && init?.method === 'PATCH'
      )
      expect(patch).toBeTruthy()
      const body = JSON.parse(patch[1].body)
      expect(body.schedule_type).toBe('cron')
      expect(body.cron_expression).toBe('0 9 1 * *')
    })
  })
})
