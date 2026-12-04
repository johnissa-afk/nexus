import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Fingerprint, History, KeyRound, Loader2, LogOut, MonitorSmartphone,
  RefreshCw, ShieldCheck, Trash2, X
} from 'lucide-react'

import { apiFetch } from './api'
import { registerWindowsHello, supportsWindowsHello } from './webauthn'

const EVENT_LABELS = {
  setup: 'ACCOUNT CREATED',
  login: 'PASSWORD SIGN-IN',
  hello_login: 'WINDOWS HELLO SIGN-IN',
  login_failed: 'FAILED SIGN-IN',
  logout: 'SIGNED OUT',
  password_changed: 'PASSWORD CHANGED',
  hello_enrolled: 'WINDOWS HELLO ADDED',
  hello_removed: 'WINDOWS HELLO REMOVED',
  session_revoked: 'SESSION REVOKED',
  sessions_revoked: 'SESSIONS REVOKED'
}

function formatWhen(value) {
  if (!value) return 'not used yet'

  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? 'unknown' : date.toLocaleString()
}

export default function AccountPanel({
  open,
  onClose,
  username,
  onSignOut,
  onCredentialsChange
}) {
  const [credentials, setCredentials] = useState([])
  const [sessions, setSessions] = useState([])
  const [activity, setActivity] = useState([])
  const [loading, setLoading] = useState(false)
  const [sessionBusy, setSessionBusy] = useState(null)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)
  const [helloBusy, setHelloBusy] = useState(false)
  const [removeBusy, setRemoveBusy] = useState(null)
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [passwordBusy, setPasswordBusy] = useState(false)
  const [passwordError, setPasswordError] = useState(null)
  const [passwordNotice, setPasswordNotice] = useState(null)
  const supported = supportsWindowsHello()
  const credentialsChangeRef = useRef(onCredentialsChange)

  useEffect(() => {
    credentialsChangeRef.current = onCredentialsChange
  }, [onCredentialsChange])

  const refresh = useCallback(async () => {
    setLoading(true)
    setError(null)

    try {
      const [credentialResponse, sessionResponse, activityResponse] =
        await Promise.all([
          apiFetch('/api/auth/webauthn/credentials'),
          apiFetch('/api/auth/sessions'),
          apiFetch('/api/auth/activity?limit=30')
        ])
      const credentialData = await credentialResponse.json().catch(() => ({}))
      const sessionData = await sessionResponse.json().catch(() => ({}))
      const activityData = await activityResponse.json().catch(() => ({}))

      if (!credentialResponse.ok) {
        throw new Error(
          credentialData.detail || 'Could not load security settings.'
        )
      }

      if (!sessionResponse.ok) {
        throw new Error(sessionData.detail || 'Could not load sessions.')
      }

      if (!activityResponse.ok) {
        throw new Error(activityData.detail || 'Could not load activity.')
      }

      setCredentials(credentialData.credentials ?? [])
      setSessions(sessionData.sessions ?? [])
      setActivity(activityData.events ?? [])
      credentialsChangeRef.current?.(
        (credentialData.credentials ?? []).length > 0
      )
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!open) return

    setNotice(null)
    setError(null)
    setPasswordError(null)
    setPasswordNotice(null)
    refresh()
  }, [open, refresh])

  useEffect(() => {
    if (!open) return

    function onKeyDown(event) {
      if (event.key === 'Escape') onClose()
    }

    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, onClose])

  async function addHello() {
    setHelloBusy(true)
    setError(null)
    setNotice(null)

    try {
      const next = await registerWindowsHello()
      setCredentials(next)
      onCredentialsChange?.(next.length > 0)
      setNotice('Windows Hello is ready. You can use it on the sign-in screen.')
    } catch (err) {
      setError(err.message)
    } finally {
      setHelloBusy(false)
    }
  }

  async function removeHello(credential) {
    if (!window.confirm(`Remove "${credential.label}" from this account?`)) return

    setRemoveBusy(credential.id)
    setError(null)
    setNotice(null)

    try {
      const response = await apiFetch(
        `/api/auth/webauthn/credentials/${credential.id}`,
        { method: 'DELETE' }
      )
      const data = await response.json().catch(() => ({}))

      if (!response.ok) {
        throw new Error(data.detail || 'Could not remove that credential.')
      }

      await refresh()
      setNotice('Windows Hello credential removed. Password sign-in still works.')
    } catch (err) {
      setError(err.message)
    } finally {
      setRemoveBusy(null)
    }
  }

  async function revokeSession(session) {
    if (
      !window.confirm(
        session.current
          ? 'Sign out of this session now?'
          : `Sign out "${session.label}"?`
      )
    ) {
      return
    }

    setSessionBusy(session.id)
    setError(null)
    setNotice(null)

    try {
      const response = await apiFetch(`/api/auth/sessions/${session.id}`, {
        method: 'DELETE'
      })
      const data = await response.json().catch(() => ({}))

      if (!response.ok) {
        throw new Error(data.detail || 'Could not revoke that session.')
      }

      if (data.current) {
        onSignOut()
        return
      }

      await refresh()
      setNotice('That session was signed out.')
    } catch (err) {
      setError(err.message)
    } finally {
      setSessionBusy(null)
    }
  }

  async function revokeOthers() {
    if (!window.confirm('Sign out every session except this one?')) return

    setSessionBusy('others')
    setError(null)
    setNotice(null)

    try {
      const response = await apiFetch('/api/auth/sessions/revoke-others', {
        method: 'POST'
      })
      const data = await response.json().catch(() => ({}))

      if (!response.ok) {
        throw new Error(data.detail || 'Could not revoke the other sessions.')
      }

      await refresh()
      setNotice(
        data.revoked
          ? `${data.revoked} other session(s) signed out.`
          : 'No other sessions were active.'
      )
    } catch (err) {
      setError(err.message)
    } finally {
      setSessionBusy(null)
    }
  }

  async function changePassword(event) {
    event.preventDefault()

    if (passwordBusy) return

    setPasswordError(null)
    setPasswordNotice(null)

    if (newPassword !== confirmPassword) {
      setPasswordError('New passwords do not match.')
      return
    }

    setPasswordBusy(true)

    try {
      const response = await apiFetch('/api/auth/password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword
        })
      })
      const data = await response.json().catch(() => ({}))

      if (!response.ok) {
        throw new Error(data.detail || 'Could not change the password.')
      }

      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
      setPasswordNotice('Password changed. Other sessions were signed out.')
    } catch (err) {
      setPasswordError(err.message)
    } finally {
      setPasswordBusy(false)
    }
  }

  if (!open) return null

  return (
    <div className="account-backdrop" onMouseDown={onClose}>
      <div
        className="account-panel"
        role="dialog"
        aria-modal="true"
        aria-label="Account and security"
        onMouseDown={event => event.stopPropagation()}
      >
        <header className="account-header">
          <div>
            <span className="account-kicker"><ShieldCheck size={11} /> ACCOUNT &amp; SECURITY</span>
            <b>{username || 'Local account'}</b>
          </div>
          <button
            type="button"
            className="icon-btn"
            onClick={onClose}
            aria-label="Close account panel"
          >
            <X size={14} />
          </button>
        </header>

        {notice && <div className="account-success account-flash" role="status">{notice}</div>}
        {error && <div className="login-error account-flash" role="alert">{error}</div>}

        <section className="account-section">
          <h3><Fingerprint size={15} /> Windows Hello</h3>
          <p>
            Sign in with the PIN, fingerprint, or face already configured in
            Windows. The PIN never reaches NEXUS; Windows verifies it and returns
            a signed assertion.
          </p>

          {!supported && (
            <div className="account-note">
              This browser does not expose Windows Hello. Open NEXUS at
              <code> http://localhost:5173 </code> in Edge or Chrome.
            </div>
          )}

          {loading ? (
            <div className="account-loading"><Loader2 size={13} className="spin" /> Checking credentials...</div>
          ) : credentials.length === 0 ? (
            <div className="account-empty">No Windows Hello credential is registered yet.</div>
          ) : (
            <ul className="credential-list">
              {credentials.map(item => (
                <li key={item.id}>
                  <div>
                    <b>{item.label}</b>
                    <small>Added {formatWhen(item.created_at)} · Last used {formatWhen(item.last_used_at)}</small>
                  </div>
                  <button
                    type="button"
                    className="ghost-btn"
                    onClick={() => removeHello(item)}
                    disabled={removeBusy === item.id}
                  >
                    {removeBusy === item.id
                      ? <Loader2 size={11} className="spin" />
                      : <Trash2 size={11} />} REMOVE
                  </button>
                </li>
              ))}
            </ul>
          )}

          <button
            type="button"
            className="account-action"
            onClick={addHello}
            disabled={helloBusy || !supported}
          >
            {helloBusy
              ? <><Loader2 size={13} className="spin" /> WAITING FOR WINDOWS...</>
              : <><Fingerprint size={13} /> {credentials.length ? 'ADD ANOTHER WINDOWS HELLO' : 'ENABLE WINDOWS HELLO'}</>}
          </button>
        </section>

        <section className="account-section">
          <h3><MonitorSmartphone size={15} /> Active sessions</h3>
          <p>
            Every browser signed in to NEXUS is listed here. Sign out anything you
            do not recognize; the current session is marked.
          </p>

          {loading ? (
            <div className="account-loading"><Loader2 size={13} className="spin" /> Checking sessions...</div>
          ) : sessions.length === 0 ? (
            <div className="account-empty">No active sessions found.</div>
          ) : (
            <ul className="session-list">
              {sessions.map(session => (
                <li key={session.id}>
                  <div className="session-info">
                    <b>
                      {session.label}
                      {session.current && <span className="session-tag">THIS DEVICE</span>}
                    </b>
                    <small>
                      Seen {formatWhen(session.last_seen_at)} · Started {formatWhen(session.created_at)}
                    </small>
                    <small>{session.ip} · expires {formatWhen(session.expires_at)}</small>
                  </div>
                  <button
                    type="button"
                    className="ghost-btn"
                    onClick={() => revokeSession(session)}
                    disabled={sessionBusy === session.id}
                  >
                    {sessionBusy === session.id
                      ? <Loader2 size={11} className="spin" />
                      : <LogOut size={11} />} {session.current ? 'SIGN OUT' : 'REVOKE'}
                  </button>
                </li>
              ))}
            </ul>
          )}

          <button
            type="button"
            className="account-action"
            onClick={revokeOthers}
            disabled={sessionBusy === 'others' || sessions.length < 2}
          >
            {sessionBusy === 'others'
              ? <><Loader2 size={13} className="spin" /> SIGNING OUT...</>
              : 'SIGN OUT OTHER SESSIONS'}
          </button>
        </section>

        <section className="account-section">
          <h3><History size={15} /> Recent security activity</h3>
          <p>
            Sign-ins, credential changes, and session revocations are recorded
            locally. Message content and passwords are never included.
          </p>

          {loading ? (
            <div className="account-loading"><Loader2 size={13} className="spin" /> Loading activity...</div>
          ) : activity.length === 0 ? (
            <div className="account-empty">No security activity recorded yet.</div>
          ) : (
            <ul className="activity-list">
              {activity.map((event, index) => (
                <li key={`${event.created_at}-${index}`}>
                  <span className="activity-kind">
                    {EVENT_LABELS[event.kind] || event.kind.toUpperCase()}
                  </span>
                  <div>
                    {event.detail && <b>{event.detail}</b>}
                    <small>{formatWhen(event.created_at)} · {event.ip}</small>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="account-section">
          <h3><KeyRound size={15} /> Change password</h3>
          <p>
            The password remains the fallback. Changing it signs out every other
            session but keeps Windows Hello enrolled.
          </p>

          <form className="account-password" onSubmit={changePassword}>
            <input
              type="password"
              value={currentPassword}
              onChange={event => setCurrentPassword(event.target.value)}
              placeholder="Current password"
              autoComplete="current-password"
              disabled={passwordBusy}
              required
            />
            <input
              type="password"
              value={newPassword}
              onChange={event => setNewPassword(event.target.value)}
              placeholder="New password (8+ characters)"
              autoComplete="new-password"
              minLength={8}
              maxLength={128}
              disabled={passwordBusy}
              required
            />
            <input
              type="password"
              value={confirmPassword}
              onChange={event => setConfirmPassword(event.target.value)}
              placeholder="Confirm new password"
              autoComplete="new-password"
              minLength={8}
              maxLength={128}
              disabled={passwordBusy}
              required
            />
            <button type="submit" className="account-action" disabled={passwordBusy}>
              {passwordBusy
                ? <><Loader2 size={13} className="spin" /> UPDATING...</>
                : 'UPDATE PASSWORD'}
            </button>
          </form>

          {passwordNotice && <div className="account-success" role="status">{passwordNotice}</div>}
          {passwordError && <div className="login-error" role="alert">{passwordError}</div>}
        </section>

        <footer className="account-footer">
          <button type="button" className="ghost-btn" onClick={refresh} disabled={loading}>
            <RefreshCw size={12} className={loading ? 'spin' : undefined} /> REFRESH
          </button>
          <button type="button" className="account-signout" onClick={onSignOut}>
            <LogOut size={13} /> SIGN OUT
          </button>
        </footer>
      </div>
    </div>
  )
}
