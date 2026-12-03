import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Fingerprint, KeyRound, Loader2, LogOut, RefreshCw, ShieldCheck,
  Trash2, X
} from 'lucide-react'

import { apiFetch } from './api'
import { registerWindowsHello, supportsWindowsHello } from './webauthn'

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
  const [loading, setLoading] = useState(false)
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
      const response = await apiFetch('/api/auth/webauthn/credentials')
      const data = await response.json().catch(() => ({}))

      if (!response.ok) {
        throw new Error(data.detail || 'Could not load security settings.')
      }

      setCredentials(data.credentials ?? [])
      credentialsChangeRef.current?.((data.credentials ?? []).length > 0)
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

          {notice && <div className="account-success" role="status">{notice}</div>}
          {error && <div className="login-error" role="alert">{error}</div>}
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
