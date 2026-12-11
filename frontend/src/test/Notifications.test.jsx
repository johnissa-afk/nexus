import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import NotificationCenter from '../Notifications'
import { apiFetch } from '../api'

vi.mock('../api', () => ({ apiFetch: vi.fn() }))

function response(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

function settings(overrides = {}) {
  return {
    master: true,
    automation: true,
    security: true,
    qa: true,
    trading: true,
    system: true,
    quiet_enabled: false,
    quiet_start: '22:00',
    quiet_end: '07:00',
    available: true,
    env_enabled: true,
    telegram_enabled: false,
    telegram_token: '',
    telegram_chat_id: '',
    telegram_ready: false,
    ...overrides
  }
}

describe('NotificationCenter Telegram settings', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('saves the bot token and chat ID, then tests Telegram', async () => {
    const calls = []

    vi.mocked(apiFetch).mockImplementation(async (url, init = {}) => {
      calls.push([url, init])

      if (url.startsWith('/api/notifications?limit')) {
        return response({ items: [], settings: settings() })
      }

      if (url === '/api/notifications/settings') {
        return response({
          settings: settings({
            telegram_enabled: true,
            telegram_token: '1:a',
            telegram_chat_id: '42',
            telegram_ready: true
          })
        })
      }

      if (url === '/api/notifications/test') {
        return response({ delivered: true, detail: 'Test message sent to Telegram.' })
      }

      return response({})
    })

    const user = userEvent.setup()
    render(<NotificationCenter />)

    expect(await screen.findByText('Add a bot token and chat ID')).toBeInTheDocument()

    await user.type(
      screen.getByPlaceholderText('Bot token (123456:ABC-DEF...)'),
      '1:a'
    )
    await user.type(screen.getByPlaceholderText('Chat ID (e.g. 123456789)'), '42')
    await user.click(screen.getByRole('button', { name: 'SAVE TELEGRAM' }))

    await waitFor(() => {
      const put = calls.find(
        ([url, init]) => url === '/api/notifications/settings' && init.method === 'PUT'
      )

      expect(put).toBeTruthy()
      expect(JSON.parse(put[1].body)).toMatchObject({
        telegram_token: '1:a',
        telegram_chat_id: '42'
      })
    })

    expect(await screen.findByText('Bot configured')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /TEST TELEGRAM/ }))

    await waitFor(() => {
      const test = calls.find(([url]) => url === '/api/notifications/test')

      expect(test).toBeTruthy()
      expect(JSON.parse(test[1].body)).toMatchObject({ channel: 'telegram' })
    })
  })
})
