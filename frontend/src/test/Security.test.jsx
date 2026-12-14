import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import Security from '../Security'
import { apiFetch } from '../api'

vi.mock('../api', () => ({ apiFetch: vi.fn() }))

function response(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

const DEVICE = {
  mac: 'aa:bb:cc:dd:ee:ff',
  ip: '192.168.1.20',
  label: '',
  hostname: 'laptop',
  vendor: 'Acme',
  trusted: false,
  present: true,
  note: '',
  tags: [],
  first_seen: '2026-12-01T00:00:00+00:00',
  last_seen: '2026-12-01T00:00:00+00:00'
}

describe('Security device notes', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
    vi.mocked(apiFetch).mockImplementation(async (url, init = {}) => {
      if (url === '/api/security') {
        return response({
          open_counts: { high: 0, medium: 0, low: 0, info: 0 },
          open_total: 0,
          devices: 1,
          untrusted_devices: 1,
          latest: null,
          last_scan: null
        })
      }
      if (url.startsWith('/api/security/findings')) return response({ findings: [] })
      if (url === '/api/security/devices') return response({ devices: [DEVICE] })
      if (url.startsWith('/api/security/runs')) return response({ runs: [] })
      if (url.startsWith('/api/security/devices/') && init.method === 'PATCH') {
        return response({
          ...DEVICE,
          note: 'Office laptop',
          tags: ['work', 'office']
        })
      }
      return response({}, { ok: false, status: 404 })
    })
  })

  it('saves a note and tags for a device', async () => {
    const user = userEvent.setup()
    render(<Security />)

    await user.click(await screen.findByRole('button', { name: /NOTE/ }))

    await user.type(screen.getByLabelText('NOTE'), 'Office laptop')
    await user.type(screen.getByLabelText('TAGS'), 'work, office')
    await user.click(screen.getByRole('button', { name: /SAVE DEVICE/ }))

    await waitFor(() => {
      const patch = vi.mocked(apiFetch).mock.calls.find(
        ([url, init]) =>
          url === `/api/security/devices/${encodeURIComponent(DEVICE.mac)}` &&
          init?.method === 'PATCH'
      )

      expect(patch).toBeTruthy()
      expect(JSON.parse(patch[1].body)).toMatchObject({
        note: 'Office laptop',
        tags: ['work', 'office']
      })
    })
  }, 15000)
})
