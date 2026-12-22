import { render, screen, waitFor, within } from '@testing-library/react'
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

describe('Security posture hardening details', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()

    const latest = {
      ports: { ok: true, ports: [], established: 0 },
      devices: { ok: true, devices: [] },
      posture: {
        ok: true,
        supported: true,
        error: null,
        firewall: [{ Name: 'Private', Enabled: true }],
        defender: {
          AntivirusEnabled: true,
          RealTimeProtectionEnabled: true,
          AntivirusSignatureAge: 0
        },
        antivirus: [],
        pending_updates: 0,
        bitlocker: {
          ok: true,
          available: true,
          error: null,
          volumes: [
            {
              MountPoint: 'C:',
              VolumeType: 'OperatingSystem',
              ProtectionStatus: 'On',
              EncryptionPercentage: 100
            }
          ]
        },
        rdp: { ok: true, enabled: true, nla: true, port: 3389 },
        shares: {
          ok: true,
          items: [{ Name: 'Shared', Path: 'D:\\Shared', Description: '' }]
        },
        admins: {
          ok: true,
          members: [
            {
              Name: 'PC\\User',
              ObjectClass: 'User',
              PrincipalSource: 'Local'
            }
          ],
          builtin_administrator: { Name: 'Administrator', Enabled: false }
        },
        wifi: {
          ok: true,
          interfaces: [
            {
              Name: 'Wi-Fi',
              State: 'connected',
              SSID: 'HomeNet',
              Authentication: 'WPA2-Personal',
              Cipher: 'CCMP'
            }
          ],
          gateways: [
            {
              Interface: 'Wi-Fi',
              IPv4Gateway: '192.168.1.1',
              IPv6Gateway: null,
              DNS: ['1.1.1.1']
            }
          ]
        },
        router: {
          ok: true,
          error: null,
          gateways: [
            {
              Address: '192.168.1.1',
              OpenPorts: [23, 80, 443],
              Ports: [
                { Port: 23, Service: 'Telnet', Open: true },
                { Port: 80, Service: 'HTTP admin', Open: true },
                { Port: 443, Service: 'HTTPS admin', Open: true }
              ]
            }
          ]
        },
        software: {
          ok: true,
          installed_count: 5,
          outdated: [
            {
              Name: 'Google Chrome',
              Version: '90.0',
              Reason: 'Installed version 90.0 is older than 120.',
              Severity: 'medium'
            }
          ]
        }
      },
      scanned_at: '2026-12-22T10:00:00+00:00'
    }

    vi.mocked(apiFetch).mockImplementation(async url => {
      if (url === '/api/security') {
        return response({
          open_counts: { high: 0, medium: 1, low: 1, info: 0 },
          open_total: 2,
          device_count: 0,
          untrusted_devices: 0,
          autorun_count: 0,
          latest,
          last_scan: {
            id: 1,
            kind: 'quick_scan',
            status: 'ok',
            summary: 'quick scan',
            error: null,
            started_at: '2026-12-22T10:00:00+00:00',
            finished_at: '2026-12-22T10:00:05+00:00',
            diff: {
              changed: false,
              new_ports: [],
              new_devices: [],
              new_autoruns: [],
              returned_devices: [],
              ip_changes: [],
              went_offline: []
            }
          }
        })
      }
      if (url.startsWith('/api/security/findings')) return response({ findings: [] })
      if (url === '/api/security/devices') return response({ devices: [] })
      if (url.startsWith('/api/security/runs')) return response({ runs: [] })
      return response({}, { ok: false, status: 404 })
    })
  })

  it('shows BitLocker, RDP, shares, admins, Wi-Fi, router and outdated software', async () => {
    render(<Security />)

    const bitlockerRow = (await screen.findByText('BitLocker · C:')).closest('.sec-row')
    expect(within(bitlockerRow).getByText('ON')).toBeInTheDocument()
    expect(screen.getByText('Remote Desktop (RDP)')).toBeInTheDocument()
    expect(screen.getByText('ON :3389')).toBeInTheDocument()
    expect(screen.getByText('Network share · Shared')).toBeInTheDocument()
    expect(screen.getByText('Built-in Administrator')).toBeInTheDocument()
    expect(screen.getByText('Admin · PC\\User')).toBeInTheDocument()
    expect(screen.getByText('Wi-Fi · Wi-Fi (HomeNet)')).toBeInTheDocument()
    expect(screen.getByText('WPA2-Personal · CCMP')).toBeInTheDocument()
    expect(screen.getByText('Router gateway · Wi-Fi')).toBeInTheDocument()
    expect(
      screen.getByText('Router admin · 192.168.1.1 (23 Telnet, 80 HTTP admin, 443 HTTPS admin)')
    ).toBeInTheDocument()
    expect(screen.getByText('TELNET OPEN')).toBeInTheDocument()
    expect(screen.getByText('Outdated software (5 installed)')).toBeInTheDocument()
    expect(screen.getByText('1 FLAGGED')).toBeInTheDocument()
    expect(screen.getByText(/older than 120/)).toBeInTheDocument()
  })

  it('shows BitLocker as needing admin instead of claiming it is off', async () => {
    vi.mocked(apiFetch).mockImplementation(async url => {
      if (url === '/api/security') {
        return response({
          open_counts: { high: 0, medium: 0, low: 0, info: 0 },
          open_total: 0,
          device_count: 0,
          untrusted_devices: 0,
          autorun_count: 0,
          latest: {
            ports: { ok: true, ports: [], established: 0 },
            devices: { ok: true, devices: [] },
            posture: {
              ok: true,
              supported: true,
              error: null,
              firewall: [{ Name: 'Private', Enabled: true }],
              defender: null,
              antivirus: [],
              pending_updates: 0,
              bitlocker: {
                ok: false,
                available: true,
                error: 'Access denied',
                volumes: []
              },
              shares: { ok: false, items: [], error: 'Access denied' },
              admins: {
                ok: false,
                members: [],
                builtin_administrator: null,
                error: 'Access denied'
              },
              wifi: { ok: false, interfaces: [], gateways: [], error: 'Unavailable' }
            },
            scanned_at: '2026-12-22T10:00:00+00:00'
          },
          last_scan: null
        })
      }
      if (url.startsWith('/api/security/findings')) return response({ findings: [] })
      if (url === '/api/security/devices') return response({ devices: [] })
      if (url.startsWith('/api/security/runs')) return response({ runs: [] })
      return response({}, { ok: false, status: 404 })
    })

    render(<Security />)

    expect(await screen.findByText('BitLocker')).toBeInTheDocument()
    expect(screen.getByText('NEEDS ADMIN')).toBeInTheDocument()
    expect(screen.getByText('Network shares')).toBeInTheDocument()
    expect(screen.getByText('Local administrators')).toBeInTheDocument()
    expect(screen.getAllByText('UNAVAILABLE')).toHaveLength(4)
  })
})
