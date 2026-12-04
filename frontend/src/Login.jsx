import { useState } from 'react'
import {
  Eye, EyeOff, Fingerprint, LockKeyhole, ShieldCheck, Terminal
} from 'lucide-react'

import { loginWithWindowsHello, supportsWindowsHello } from './webauthn'

function errorText(data, status) {
  if (typeof data?.detail === 'string') return data.detail

  if (Array.isArray(data?.detail) && data.detail.length) {
    return data.detail[0]?.msg || 'Check the form and try again.'
  }

  return status === 429
    ? 'Too many attempts. Wait a minute and try again.'
    : 'Sign-in failed. Check your details and try again.'
}

export default function Login({ setup, onSignedIn, onNeedsSetup, helloAvailable, notice }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [visible, setVisible] = useState(false)
  const [busy, setBusy] = useState(false)
  const [helloBusy, setHelloBusy] = useState(false)
  const [error, setError] = useState(null)
  const canHello = Boolean(helloAvailable && supportsWindowsHello())

  async function useHello() {
    if (busy || helloBusy) return

    setError(null)
    setHelloBusy(true)

    try {
      const data = await loginWithWindowsHello()
      onSignedIn?.(data.username)
    } catch (err) {
      setError(err.message)
    } finally {
      setHelloBusy(false)
    }
  }

  async function submit(event) {
    event.preventDefault()

    if (busy) return

    setError(null)

    if (setup && password !== confirm) {
      setError('Passwords do not match.')
      return
    }

    setBusy(true)

    try {
      const response = await fetch(
        setup ? '/api/auth/setup' : '/api/auth/login',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username, password })
        }
      )

      const data = await response.json().catch(() => ({}))

      if (!response.ok) {
        if (response.status === 409 && !setup) {
          onNeedsSetup?.()
        }

        throw new Error(errorText(data, response.status))
      }

      onSignedIn?.(data.username)
    } catch (err) {
      setError(
        err instanceof TypeError
          ? 'Cannot reach the local backend. Start it and try again.'
          : err.message
      )
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="login-screen">
      <section className="login-card" aria-labelledby="login-title">
        <div className="login-brand">
          <div className="login-mark"><Terminal size={20} /></div>
          <div>
            <span className="login-wordmark">NEXUS</span>
            <small>PERSONAL TECH COMMAND CENTER</small>
          </div>
        </div>

        <div className="login-heading">
          <span className="login-kicker">
            <LockKeyhole size={11} />
            {setup ? 'FIRST-RUN SETUP' : 'SECURE ACCESS'}
          </span>
          <h1 id="login-title">
            {setup ? 'Create your local account' : 'Sign in to continue'}
          </h1>
          <p>
            {setup
              ? 'One account guards this dashboard on this PC. Choose credentials you will remember.'
              : 'Dashboard data, automations, scans, and trading stay hidden until you sign in.'}
          </p>
        </div>

        {notice && <div className="login-notice" role="status">{notice}</div>}

        {!setup && canHello && (
          <div className="login-hello-block">
            <button
              type="button"
              className="login-hello"
              onClick={useHello}
              disabled={busy || helloBusy}
            >
              <Fingerprint size={16} />
              {helloBusy ? 'WAITING FOR WINDOWS...' : 'SIGN IN WITH WINDOWS HELLO'}
            </button>
            <div className="login-divider"><span>OR USE PASSWORD</span></div>
          </div>
        )}

        <form className="login-form" onSubmit={submit}>
          <label>
            <span>USERNAME</span>
            <input
              value={username}
              onChange={event => setUsername(event.target.value)}
              autoComplete="username"
              autoFocus
              minLength={3}
              maxLength={32}
              pattern="[A-Za-z0-9._\-]{3,32}"
              title="3-32 letters, numbers, dots, dashes, or underscores"
              disabled={busy}
              required
            />
          </label>

          <label>
            <span>PASSWORD</span>
            <div className="login-password">
              <input
                type={visible ? 'text' : 'password'}
                value={password}
                onChange={event => setPassword(event.target.value)}
                autoComplete={setup ? 'new-password' : 'current-password'}
                minLength={setup ? 8 : 1}
                maxLength={setup ? 128 : 256}
                disabled={busy}
                required
              />
              <button
                type="button"
                className="login-eye"
                onClick={() => setVisible(current => !current)}
                aria-label={visible ? 'Hide password' : 'Show password'}
                tabIndex={-1}
              >
                {visible ? <EyeOff size={14} /> : <Eye size={14} />}
              </button>
            </div>
          </label>

          {setup && (
            <label>
              <span>CONFIRM PASSWORD</span>
              <input
                type={visible ? 'text' : 'password'}
                value={confirm}
                onChange={event => setConfirm(event.target.value)}
                autoComplete="new-password"
                minLength={8}
                maxLength={128}
                disabled={busy}
                required
              />
            </label>
          )}

          {error && <div className="login-error" role="alert">{error}</div>}

          <button type="submit" className="login-submit" disabled={busy || helloBusy}>
            {busy
              ? 'VERIFYING...'
              : setup ? 'CREATE ACCOUNT' : 'UNLOCK DASHBOARD'}
          </button>
        </form>

        <div className="login-foot">
          <ShieldCheck size={13} />
          <span>
            Local only. Passwords are salted PBKDF2-SHA256 hashes; sessions are
            HttpOnly cookies stored in SQLite on this machine.
          </span>
        </div>
      </section>
    </main>
  )
}
