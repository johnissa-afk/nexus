import { useCallback, useEffect, useRef, useState } from 'react'
import { Bell, BellOff, Eraser, RefreshCw, Send } from 'lucide-react'

import { apiFetch } from './api'

const MODULES = [
  { key: 'automation', label: 'Automation' },
  { key: 'security', label: 'Security' },
  { key: 'qa', label: 'QA scans' },
  { key: 'trading', label: 'Trading' },
  { key: 'system', label: 'System' }
]

const REASONS = {
  delivered: 'delivered',
  disabled: 'switched off',
  quiet_hours: 'quiet hours',
  unavailable: 'toast unavailable',
  failed: 'delivery failed'
}

function formatWhen(value) {
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? '—'
    : date.toLocaleString(undefined, {
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
      })
}

export default function NotificationCenter() {
  const [items, setItems] = useState([])
  const [settings, setSettings] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)
  const [telegram, setTelegram] = useState({ token: '', chat: '' })
  const telegramDirty = useRef(false)

  const load = useCallback(async () => {
    try {
      const response = await apiFetch('/api/notifications?limit=20')
      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'Could not load notifications.')
      }

      setItems(data.items ?? [])
      setSettings(data.settings)
      setTelegram(current => (
        telegramDirty.current
          ? current
          : {
              token: data.settings?.telegram_token ?? '',
              chat: data.settings?.telegram_chat_id ?? ''
            }
      ))
      setError(null)
    } catch (err) {
      setError(err.message)
    }
  }, [])

  useEffect(() => {
    load()
    const timer = setInterval(load, 30000)
    return () => clearInterval(timer)
  }, [load])

  async function update(patch) {
    const previous = settings
    setSettings(current => ({ ...current, ...patch }))
    setError(null)

    try {
      const response = await apiFetch('/api/notifications/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch)
      })
      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'Could not save notification settings.')
      }

      setSettings(data.settings)
    } catch (err) {
      setSettings(previous)
      setError(err.message)
    }
  }

  async function testNotification(channel = 'desktop') {
    setBusy(true)
    setError(null)
    setNotice(null)

    try {
      const response = await apiFetch('/api/notifications/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ module: 'system', channel })
      })
      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'Test failed.')
      }

      setNotice(data.detail)
      await load()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  async function saveTelegram() {
    setBusy(true)
    setError(null)
    setNotice(null)

    try {
      await update({
        telegram_token: telegram.token.trim(),
        telegram_chat_id: telegram.chat.trim()
      })
      telegramDirty.current = false
      setNotice('Telegram settings saved.')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  async function clearHistory() {
    setBusy(true)
    setError(null)
    setNotice(null)

    try {
      const response = await apiFetch('/api/notifications', { method: 'DELETE' })

      if (!response.ok) {
        throw new Error('Could not clear notification history.')
      }

      setItems([])
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const ready = Boolean(settings)

  return (
    <section className="notification-panel">
      <div className="notification-header">
        <div>
          <span className="eyebrow">
            {settings?.master ? <Bell size={13} /> : <BellOff size={13} />} NOTIFICATIONS
          </span>
          <h3>Notification center</h3>
          <p className="muted">
            Advisory notifications for automations, security scans, QA, and
            trading. Windows toasts and Telegram share the same switches;
            turning a module off never stops the underlying action, and the
            event is still recorded here.
          </p>
        </div>
        <span className={settings?.master ? 'tag-active' : 'tag-planned'}>
          {settings?.master ? 'ON' : 'OFF'}
        </span>
      </div>

      <div className="notification-grid">
        <div className="notification-settings">
          <label className="switch-row">
            <input
              type="checkbox"
              checked={ready ? settings.master : false}
              disabled={!ready}
              onChange={event => update({ master: event.target.checked })}
            />
            <span className="switch-track" aria-hidden="true" />
            <span>Desktop toasts</span>
            {settings && !settings.available && (
              <small className="notify-warning">Windows PowerShell not found</small>
            )}
          </label>

          <span className="eyebrow notify-label">MODULES</span>
          <div className="notify-chips">
            {MODULES.map(module => (
              <button
                key={module.key}
                type="button"
                className={`notify-chip ${settings?.[module.key] ? 'on' : ''}`}
                disabled={!ready}
                onClick={() => update({ [module.key]: !settings[module.key] })}
              >
                {module.label}
              </button>
            ))}
          </div>

          <label className="switch-row quiet-toggle">
            <input
              type="checkbox"
              checked={ready ? settings.quiet_enabled : false}
              disabled={!ready}
              onChange={event => update({ quiet_enabled: event.target.checked })}
            />
            <span className="switch-track" aria-hidden="true" />
            <span>Quiet hours</span>
          </label>

          <div className="quiet-times">
            <input
              type="time"
              value={settings?.quiet_start ?? '22:00'}
              disabled={!ready || !settings.quiet_enabled}
              onChange={event => update({ quiet_start: event.target.value })}
            />
            <span className="muted">to</span>
            <input
              type="time"
              value={settings?.quiet_end ?? '07:00'}
              disabled={!ready || !settings.quiet_enabled}
              onChange={event => update({ quiet_end: event.target.value })}
            />
          </div>

          <div className="notify-telegram">
            <span className="eyebrow notify-label">TELEGRAM</span>

            <label className="switch-row">
              <input
                type="checkbox"
                checked={ready ? settings.telegram_enabled : false}
                disabled={!ready}
                onChange={event => update({ telegram_enabled: event.target.checked })}
              />
              <span className="switch-track" aria-hidden="true" />
              <span>Send to Telegram</span>
              <small className={settings?.telegram_ready ? 'notify-ok' : 'notify-warning'}>
                {settings?.telegram_ready
                  ? 'Bot configured'
                  : 'Add a bot token and chat ID'}
              </small>
            </label>

            <input
              type="password"
              value={telegram.token}
              placeholder="Bot token (123456:ABC-DEF...)"
              autoComplete="off"
              disabled={!ready}
              onChange={event => {
                telegramDirty.current = true
                setTelegram(current => ({ ...current, token: event.target.value }))
              }}
            />
            <input
              type="text"
              value={telegram.chat}
              placeholder="Chat ID (e.g. 123456789)"
              autoComplete="off"
              disabled={!ready}
              onChange={event => {
                telegramDirty.current = true
                setTelegram(current => ({ ...current, chat: event.target.value }))
              }}
            />

            <div className="notification-actions">
              <button type="button" className="ghost-btn" onClick={saveTelegram} disabled={!ready || busy}>
                SAVE TELEGRAM
              </button>
              <button
                type="button"
                className="ghost-btn"
                onClick={() => testNotification('telegram')}
                disabled={!settings?.telegram_ready || busy}
              >
                <Send size={12} /> TEST TELEGRAM
              </button>
            </div>

            <small className="muted">
              Create a bot with @BotFather, then start a chat with it and use
              its numeric chat ID. Messages go directly from this PC to
              Telegram; nothing is proxied.
            </small>
          </div>

          <div className="notification-actions">
            <button
              type="button"
              className="ghost-btn"
              onClick={() => testNotification('desktop')}
              disabled={busy}
            >
              <Send size={12} /> TEST TOAST
            </button>
            <button type="button" className="ghost-btn" onClick={load} disabled={busy}>
              <RefreshCw size={12} /> REFRESH
            </button>
          </div>

          {notice && <small className="backup-ok">{notice}</small>}
          {error && <small className="backup-error">{error}</small>}
        </div>

        <div className="notification-history">
          <div className="notification-history-head">
            <span className="eyebrow">{items.length} RECENT EVENTS</span>
            <button
              type="button"
              className="ghost-btn danger"
              onClick={clearHistory}
              disabled={busy || items.length === 0}
            >
              <Eraser size={12} /> CLEAR
            </button>
          </div>

          {items.length === 0 ? (
            <div className="sec-empty">
              Nothing yet. Background events will appear here whether a toast
              was delivered or suppressed.
            </div>
          ) : (
            <ul className="notify-list">
              {items.map(item => (
                <li key={item.id} className={item.delivered ? 'delivered' : 'suppressed'}>
                  <div className="notify-top">
                    <span className={`notify-mod ${item.module}`}>{item.module}</span>
                    <span className="notify-when">{formatWhen(item.created_at)}</span>
                  </div>
                  <strong>{item.title}</strong>
                  <p>{item.body}</p>
                  {!item.delivered && (
                    <small className="notify-reason">
                      {REASONS[item.reason] || item.reason}
                    </small>
                  )}
                  {item.delivered && item.channels && (
                    <small className="notify-reason">
                      via {item.channels.split('+').join(' + ')}
                    </small>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  )
}
