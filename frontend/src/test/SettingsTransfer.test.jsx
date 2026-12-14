import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import SettingsTransfer from '../SettingsTransfer'
import { apiFetch } from '../api'

vi.mock('../api', () => ({ apiFetch: vi.fn() }))

const EXPORT = {
  format: 'nexus-settings',
  version: 1,
  includes_secrets: false,
  notifications: { quiet_start: '22:00' },
  monitor_thresholds: { cpu_warn: 80, cpu_crit: 95 },
  alert_rules: [{ name: 'CPU busy' }],
  automations: [{ name: 'Daily report' }, { name: 'Weekly verify' }]
}

function response(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

function upload(user, payload, name = 'nexus-settings.json') {
  const input = document.querySelector('input[type="file"]')
  const file = new File([JSON.stringify(payload)], name, { type: 'application/json' })
  return user.upload(input, file)
}

describe('SettingsTransfer', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
    vi.mocked(apiFetch).mockResolvedValue(
      response({
        ok: true,
        automations_created: 2,
        rules_created: 0,
        rules_updated: 1,
        notifications_updated: 9,
        thresholds_updated: true,
        secrets_imported: false,
        warnings: ['Automation "Daily report" already exists here; left the existing job untouched.']
      })
    )
  })

  it('exports without secrets by default and can opt in', async () => {
    const user = userEvent.setup()
    render(<SettingsTransfer />)

    const link = screen.getByRole('link', { name: /DOWNLOAD SETTINGS/ })
    expect(link.getAttribute('href')).toBe('/api/settings/export')

    await user.click(screen.getByLabelText(/Include Telegram token/))

    expect(link.getAttribute('href')).toBe('/api/settings/export?include_secrets=true')
  })

  it('previews a chosen export before importing', async () => {
    const user = userEvent.setup()
    render(<SettingsTransfer />)

    await upload(user, EXPORT)

    expect(await screen.findByText('nexus-settings.json')).toBeTruthy()
    expect(screen.getByText(/2 automations · 1 alert rule/)).toBeTruthy()
    expect(screen.getByRole('button', { name: /IMPORT SETTINGS/ }).disabled).toBe(true)
  })

  it('requires the IMPORT phrase and posts the settings', async () => {
    const user = userEvent.setup()
    render(<SettingsTransfer />)

    await upload(user, EXPORT)

    const confirm = screen.getByLabelText(/TYPE IMPORT TO CONFIRM/)
    await user.type(confirm, 'IMPORT')
    await user.click(screen.getByRole('button', { name: /IMPORT SETTINGS/ }))

    await waitFor(() => {
      expect(apiFetch).toHaveBeenCalledWith(
        '/api/settings/import',
        expect.objectContaining({ method: 'POST' })
      )
    })

    const [, init] = vi.mocked(apiFetch).mock.calls[0]
    expect(JSON.parse(init.body)).toMatchObject({
      settings: EXPORT,
      include_secrets: false,
      confirm: 'IMPORT'
    })

    expect(await screen.findByText(/Imported: 2 automations/)).toBeTruthy()
    expect(screen.getByText(/already exists here/)).toBeTruthy()
  })

  it('does not send secrets unless the import box is ticked', async () => {
    const user = userEvent.setup()
    render(<SettingsTransfer />)

    await upload(user, { ...EXPORT, includes_secrets: true })
    await user.type(screen.getByLabelText(/TYPE IMPORT TO CONFIRM/), 'IMPORT')
    await user.click(screen.getByLabelText(/Apply Telegram credentials/))
    await user.click(screen.getByRole('button', { name: /IMPORT SETTINGS/ }))

    await waitFor(() => expect(apiFetch).toHaveBeenCalled())

    const [, init] = vi.mocked(apiFetch).mock.calls[0]
    expect(JSON.parse(init.body).include_secrets).toBe(true)
  })

  it('rejects files that are not NEXUS settings', async () => {
    const user = userEvent.setup()
    render(<SettingsTransfer />)

    await upload(user, { format: 'something-else' })

    expect(await screen.findByText(/not a NEXUS settings export/)).toBeTruthy()
    expect(apiFetch).not.toHaveBeenCalled()
  })
})
