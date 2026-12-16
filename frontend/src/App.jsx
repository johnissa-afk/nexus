import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import {
  Activity, Bot, ShieldCheck, ScanSearch, TrendingUp,
  Monitor, Send, Cpu, Wifi, Terminal, Sparkles,
  ChevronDown, CircleDot, Plus, Trash2, Workflow,
  Database, Download, RotateCcw, Search, LogOut,
  LineChart, ShieldAlert
} from 'lucide-react'

import NotificationCenter from './Notifications'
import DailyBriefing from './DailyBriefing'
import CommandPalette from './CommandPalette'
import AccountPanel from './AccountPanel'
import Alerts from './Alerts'
import SettingsTransfer from './SettingsTransfer'
import JarvisActions from './JarvisActions'
import { confirmAndExecute } from './jarvisConfirm'
import Login from './Login'
import { apiFetch, setUnauthorizedHandler } from './api'

const SystemMonitor = lazy(() => import('./SystemMonitor'))
const Automations = lazy(() => import('./Automations'))
const Security = lazy(() => import('./Security'))
const Trading = lazy(() => import('./Trading'))
const QAScanner = lazy(() => import('./QAScanner'))
const Trends = lazy(() => import('./Trends'))

const modules = [
  { key: 'overview', name: 'JARVIS AI', description: 'Your AI command interface', icon: Bot, status: 'ACTIVE', active: true },
  { key: 'automations', name: 'Automation', description: 'Scheduled reports and AI tasks', icon: Workflow, status: 'ACTIVE', active: true },
  { key: 'security', name: 'Cybersecurity', description: 'Defensive checks and security posture', icon: ShieldCheck, status: 'ACTIVE', active: true },
  { key: 'qa', name: 'AI QA Scanner', description: 'Authorized website quality analysis', icon: ScanSearch, status: 'ACTIVE', active: true },
  { key: 'trading', name: 'Trading Intelligence', description: 'Market analysis, backtests, paper and live trading', icon: TrendingUp, status: 'ACTIVE', active: true },
  { key: 'monitor', name: 'System Monitor', description: 'Local system health and telemetry', icon: Monitor, status: 'ACTIVE', active: true },
  { key: 'trends', name: 'Trend History', description: 'Security, QA, and portfolio changes since last week', icon: LineChart, status: 'ACTIVE', active: true },
]

const GREETING = {
  role: 'assistant',
  text: 'NEXUS online. I am JARVIS. Choose a provider and send a message to begin.'
}

const STORAGE_KEY = 'nexus.conversation'

function formatSize(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'

  const units = ['B', 'KB', 'MB', 'GB']
  const power = Math.min(
    units.length - 1,
    Math.floor(Math.log(bytes) / Math.log(1024))
  )

  return `${(bytes / 1024 ** power).toFixed(power === 0 ? 0 : 1)} ${units[power]}`
}

function formatBackupTime(value) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString()
}

export default function App() {
  const [provider, setProvider] = useState('ollama')
  const [message, setMessage] = useState('')
  const [messages, setMessages] = useState([GREETING])
  const [conversationId, setConversationId] = useState(null)
  const [conversations, setConversations] = useState([])
  const [loadingConversation, setLoadingConversation] = useState(false)
  const [sending, setSending] = useState(false)
  const [status, setStatus] = useState(null)
  const [apiState, setApiState] = useState('checking')
  const [appVersion, setAppVersion] = useState(null)
  const [view, setView] = useState('overview')
  const [backups, setBackups] = useState([])
  const [backupBusy, setBackupBusy] = useState(false)
  const [backupInfo, setBackupInfo] = useState(null)
  const [backupError, setBackupError] = useState(null)
  const [backupMeta, setBackupMeta] = useState(null)
  const [verifyBusy, setVerifyBusy] = useState(null)
  const [verifyResult, setVerifyResult] = useState(null)
  const [restoreBusy, setRestoreBusy] = useState(null)
  const [probing, setProbing] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [accountOpen, setAccountOpen] = useState(false)
  const [authNotice, setAuthNotice] = useState(null)
  const [auth, setAuth] = useState({
    loading: true,
    setup: false,
    authed: false,
    username: null,
    webauthn: false,
    idle: 15
  })
  const bootedRef = useRef(false)
  const endRef = useRef(null)

  async function refreshStatus() {
    try {
      const [health, ai] = await Promise.all([
        apiFetch('/api/health'),
        apiFetch('/api/ai/status')
      ])

      if (!health.ok || !ai.ok) {
        throw new Error('Backend unavailable')
      }

      setStatus(await ai.json())
      setAppVersion((await health.json()).version ?? null)
      setApiState('online')
    } catch {
      setApiState('offline')
    }
  }

  async function probeProviders() {
    setProbing(true)

    try {
      const response = await apiFetch('/api/ai/probe', { method: 'POST' })
      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'Provider check failed.')
      }

      setStatus(data)
      setApiState('online')
    } catch {
      await refreshStatus()
    } finally {
      setProbing(false)
    }
  }

  async function refreshConversations() {
    try {
      const response = await apiFetch('/api/conversations')

      if (!response.ok) return

      const data = await response.json()
      setConversations(data.conversations ?? [])
    } catch {
      // Backend offline; the status bar already reports it.
    }
  }

  function rememberConversation(id) {
    setConversationId(id)

    if (id) {
      localStorage.setItem(STORAGE_KEY, id)
    } else {
      localStorage.removeItem(STORAGE_KEY)
    }
  }

  function startNewChat() {
    rememberConversation(null)
    setMessages([GREETING])
  }

  async function openConversation(id) {
    if (!id) {
      startNewChat()
      return
    }

    setLoadingConversation(true)

    try {
      const response = await apiFetch(`/api/conversations/${id}`)
      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'Conversation not found.')
      }

      rememberConversation(data.id)
      setMessages(
        data.messages.map(item => ({
          role: item.role,
          text: item.content,
          model: item.model
        }))
      )
    } catch (error) {
      startNewChat()
      setMessages(prev => [
        ...prev,
        { role: 'error', text: error.message }
      ])
    } finally {
      setLoadingConversation(false)
    }
  }

  async function deleteConversation() {
    if (!conversationId) return

    if (!window.confirm('Delete this conversation permanently?')) return

    try {
      const response = await apiFetch(`/api/conversations/${conversationId}`, {
        method: 'DELETE'
      })

      if (!response.ok && response.status !== 404) {
        throw new Error('Could not delete the conversation.')
      }

      startNewChat()
      refreshConversations()
    } catch (error) {
      setMessages(prev => [
        ...prev,
        { role: 'error', text: error.message }
      ])
    }
  }

  async function refreshBackups() {
    try {
      const response = await apiFetch('/api/backup')

      if (!response.ok) {
        throw new Error('Backup status unavailable.')
      }

      const data = await response.json()
      setBackups(data.backups ?? [])
      setBackupMeta(data)
      setBackupError(null)
    } catch (error) {
      setBackupError(error.message)
    }
  }

  async function verifyBackup(backup) {
    setVerifyBusy(backup?.name || 'latest')
    setVerifyResult(null)

    try {
      const response = await apiFetch('/api/backup/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ filename: backup?.name || null })
      })
      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'Could not verify the backup.')
      }

      setVerifyResult(data)
      setBackupError(null)
    } catch (error) {
      setBackupError(error.message)
    } finally {
      setVerifyBusy(null)
    }
  }

  async function createBackup() {
    setBackupBusy(true)
    setBackupError(null)

    try {
      const response = await apiFetch('/api/backup', { method: 'POST' })
      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'Could not create the backup.')
      }

      setBackupInfo(data)
      await refreshBackups()
    } catch (error) {
      setBackupError(error.message)
    } finally {
      setBackupBusy(false)
    }
  }

  async function restoreBackup(backup) {
    const answer = window.prompt(
      `Replace all current data with the snapshot from ${formatBackupTime(backup.created_at)}?\n\n` +
        'A safety copy of the current database is saved first.\n\n' +
        'Type RESTORE to continue.',
      ''
    )

    if (answer === null) return

    if (answer.trim().toUpperCase() !== 'RESTORE') {
      setBackupError('Restore cancelled: type RESTORE exactly to confirm.')
      return
    }

    setRestoreBusy(backup.name)
    setBackupError(null)
    setBackupInfo(null)

    try {
      const response = await apiFetch('/api/backup/restore', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          filename: backup.name,
          confirm: answer.trim().toUpperCase()
        })
      })
      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'Could not restore the backup.')
      }

      window.alert(
        `Restored ${data.restored}.\n` +
          `Safety copy: ${data.pre_restore.name}\n\n` +
          'Auto-trading is off and the kill switch is engaged. ' +
          'Review open positions and risk limits before releasing it.\n\n' +
          'NEXUS will reload with the restored data.'
      )
      window.location.reload()
    } catch (error) {
      setBackupError(error.message)
      setRestoreBusy(null)
    }
  }

  async function checkAuth() {
    try {
      const response = await fetch('/api/auth/status')

      if (!response.ok) throw new Error('Authentication unavailable.')

      const data = await response.json()

      setAuth({
        loading: false,
        setup: Boolean(data.setup_required),
        authed: Boolean(data.authenticated),
        username: data.username ?? null,
        webauthn: (data.webauthn_credentials ?? 0) > 0,
        idle: Number(data.idle_minutes ?? 15)
      })
    } catch {
      setAuth({
        loading: false,
        setup: false,
        authed: false,
        username: null,
        webauthn: false,
        idle: 15
      })
    }
  }

  function clearSessionState(notice = null) {
    bootedRef.current = false
    setAuthNotice(notice)
    setAuth({
      loading: false,
      setup: false,
      authed: false,
      username: null,
      webauthn: false,
      idle: 15
    })
    setMessages([GREETING])
    setConversationId(null)
    setConversations([])
    setBackups([])
    setBackupMeta(null)
    setVerifyResult(null)
    setStatus(null)
    setPaletteOpen(false)
    setAccountOpen(false)
    setView('overview')
    localStorage.removeItem(STORAGE_KEY)
    void checkAuth()
  }

  async function signOut(notice = null) {
    try {
      await fetch('/api/auth/logout', { method: 'POST' })
    } catch {
      // The session is local; clearing the screen matters more than the call.
    }

    clearSessionState(notice)
  }

  function signedIn(username) {
    bootedRef.current = false
    setAuthNotice(null)
    setAuth({
      loading: false,
      setup: false,
      authed: true,
      username: username ?? null,
      webauthn: auth.webauthn,
      idle: auth.idle
    })
  }

  useEffect(() => {
    checkAuth()
  }, [])

  // Mount-only: subscribing again on every render would churn the 401 handler.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => setUnauthorizedHandler(clearSessionState), [])

  useEffect(() => {
    if (!auth.authed || !auth.idle) return undefined

    const limit = auth.idle * 60 * 1000
    const events = ['pointerdown', 'keydown', 'wheel', 'touchstart', 'scroll']
    let timer = null
    let lastReset = 0

    function arm() {
      clearTimeout(timer)
      timer = setTimeout(() => {
        signOut(`Signed out after ${auth.idle} minutes of inactivity.`)
      }, limit)
    }

    function onActivity() {
      const now = Date.now()

      if (now - lastReset < 3000) return

      lastReset = now
      arm()
    }

    events.forEach(name =>
      window.addEventListener(name, onActivity, { passive: true })
    )
    arm()

    return () => {
      clearTimeout(timer)
      events.forEach(name => window.removeEventListener(name, onActivity))
    }
    // Re-arm only when the session or idle limit changes, not on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [auth.authed, auth.idle])

  useEffect(() => {
    if (!auth.authed || bootedRef.current) return

    bootedRef.current = true

    async function boot() {
      await Promise.all([
        refreshStatus(),
        refreshConversations(),
        refreshBackups()
      ])

      const stored = localStorage.getItem(STORAGE_KEY)

      if (stored) {
        await openConversation(stored)
      }
    }

    boot()
    // Boot once per sign-in; bootedRef guards against duplicate refreshes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [auth.authed])

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, sending])

  useEffect(() => {
    function onKeyDown(event) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setPaletteOpen(current => !current)
        return
      }

      if (event.key === 'Escape') {
        setPaletteOpen(false)
      }
    }

    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  function appendActionResult(text) {
    setMessages(prev => [
      ...prev,
      { role: 'assistant', text, model: 'NEXUS action' }
    ])
  }

  async function runSuggestedAction(item) {
    if (sending) return

    setSending(true)

    try {
      const result = await confirmAndExecute(item, appendActionResult)

      if (result) {
        refreshConversations()
        refreshStatus()
      }
    } catch (error) {
      setMessages(prev => [
        ...prev,
        { role: 'error', text: error.message }
      ])
    } finally {
      setSending(false)
    }
  }

  async function sendMessage(e) {
    e.preventDefault()

    const text = message.trim()

    if (!text || sending || loadingConversation) return

    setMessages(prev => [
      ...prev,
      { role: 'user', text }
    ])

    setMessage('')
    setSending(true)

    try {
      const response = await apiFetch('/api/ai/chat', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json'
        },
        body: JSON.stringify({
          provider,
          message: text,
          conversation_id: conversationId
        })
      })

      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'The request failed.')
      }

      rememberConversation(data.conversation_id)

      setMessages(prev => [
        ...prev,
        {
          role: 'assistant',
          text: data.reply,
          model: data.model,
          context: Boolean(data.context),
          notice: data.notice || null,
          suggestions: data.suggested_actions?.length
            ? data.suggested_actions
            : null,
          actionResult: Boolean(data.action_result)
        }
      ])

      refreshConversations()
    } catch (error) {
      setMessages(prev => [
        ...prev,
        {
          role: 'error',
          text: error.message
        }
      ])
    } finally {
      setSending(false)
      refreshStatus()
    }
  }

  const providerLabel =
    provider === 'openai'
      ? 'OPENAI CLOUD'
      : provider === 'gemini' ? 'GEMINI CLOUD' : 'OLLAMA LOCAL'

  const engines = status?.providers ?? {}
  const readyCount = Object.values(engines).filter(engine => engine.ok).length
  const selectedEngine = engines[provider]
  const selectedDot = selectedEngine
    ? selectedEngine.ok
      ? 'green'
      : selectedEngine.kind === 'rate_limit' ? 'amber' : 'red'
    : 'amber'

  function engineTag(key) {
    const engine = engines[key]

    if (!engine) return 'checking'
    if (engine.ok) return 'ready'
    if (engine.kind === 'config') return 'no key'
    if (engine.kind === 'quota') return 'quota exhausted'
    if (engine.kind === 'auth') return 'key rejected'
    if (engine.kind === 'rate_limit') return 'rate limited'
    if (engine.kind === 'model') return 'model missing'
    if (engine.kind === 'network') return 'offline'
    return 'unavailable'
  }

  if (auth.loading) {
    return (
      <main className="login-screen">
        <div className="login-boot">
          <Terminal size={15} />
          NEXUS / SECURE BOOT
        </div>
      </main>
    )
  }

  if (!auth.authed) {
    return (
      <Login
        setup={auth.setup}
        helloAvailable={auth.webauthn}
        notice={authNotice}
        onSignedIn={signedIn}
        onNeedsSetup={() => setAuth(current => ({ ...current, setup: true }))}
      />
    )
  }

  return (
    <main className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark"><Cpu size={22} /></div>
          <div>
            <strong>NEXUS</strong>
            <span>PERSONAL COMMAND CENTER</span>
          </div>
        </div>

        <div className="side-label">WORKSPACE</div>

        <nav>
          {modules.map(({ key: viewKey, name, description, icon: Icon }) => {
            const selected = Boolean(viewKey) && view === viewKey
            const Tag = viewKey ? 'button' : 'div'

            return (
              <Tag
                key={name}
                {...(viewKey ? { type: 'button' } : {})}
                className={selected ? 'nav-item selected' : 'nav-item'}
                onClick={viewKey ? () => setView(viewKey) : undefined}
              >
                <Icon size={18} />
                <div className="nav-copy">
                  <b>{name}</b>
                  <small>{description}</small>
                </div>
                {selected && <span className="nav-dot" />}
              </Tag>
            )
          })}
        </nav>

        <div className="sidebar-bottom">
          <div className="profile-icon">
            {(auth.username || 'N').slice(0, 1).toUpperCase()}
          </div>
          <button
            type="button"
            className="sidebar-user account-btn"
            onClick={() => setAccountOpen(true)}
            title="Account and security"
          >
            <b>{auth.username || 'LOCAL INSTANCE'}</b>
            <small>Account &amp; security</small>
          </button>
          <button
            type="button"
            className="icon-btn logout-btn"
            onClick={() => signOut()}
            title="Sign out"
            aria-label="Sign out"
          >
            <LogOut size={13} />
          </button>
        </div>
      </aside>

      <section className="main-area">
        <header className="topbar">
          <div>
            <span className="breadcrumb">NEXUS /</span>{' '}
            <b>{view === 'monitor'
              ? 'SYSTEM MONITOR'
              : view === 'automations' ? 'AUTOMATION'
                : view === 'security' ? 'CYBERSECURITY'
                  : view === 'trading' ? 'TRADING'
                    : view === 'trends' ? 'TREND HISTORY'
                      : view === 'qa' ? 'QA SCANNER' : 'OVERVIEW'}</b>
          </div>
          <div className="top-status">
            <button
              type="button"
              className="palette-trigger"
              onClick={() => setPaletteOpen(true)}
              title="Search NEXUS (Ctrl+K)"
            >
              <Search size={12} /> SEARCH <kbd>CTRL K</kbd>
            </button>
            <span className="top-divider" />
            <span className={apiState === "online" ? "status-dot green" : "status-dot red"} />
            API {apiState.toUpperCase()}
            <span className="top-divider" />
            <Wifi size={15} /> LOCALHOST
          </div>
        </header>

        <div className="content">
          {view === 'monitor' ? (
            <Suspense fallback={<div className="monitor-loading">Loading monitor...</div>}>
              <SystemMonitor />
            </Suspense>
          ) : view === 'qa' ? (
            <Suspense fallback={<div className="monitor-loading">Loading QA scanner...</div>}>
              <QAScanner />
            </Suspense>
          ) : view === 'trading' ? (
            <Suspense fallback={<div className="monitor-loading">Loading trading...</div>}>
              <Trading />
            </Suspense>
          ) : view === 'security' ? (
            <Suspense fallback={<div className="monitor-loading">Loading security center...</div>}>
              <Security />
            </Suspense>
          ) : view === 'automations' ? (
            <Suspense fallback={<div className="monitor-loading">Loading automations...</div>}>
              <Automations />
            </Suspense>
          ) : view === 'trends' ? (
            <Suspense fallback={<div className="monitor-loading">Loading trend history...</div>}>
              <Trends />
            </Suspense>
          ) : (
            <>
          <section className="welcome">
            <div>
              <div className="eyebrow">
                <span className="pulse" /> SYSTEM READY
              </div>
              <h1>Your command center<span>.</span></h1>
              <p>One workspace for intelligence, automation, security, and control.</p>
            </div>

            <div className="date-chip">
              <Activity size={16} /> NEXUS CORE <span>{appVersion ? `v${appVersion}` : 'v—'}</span>
            </div>
          </section>

          <section className="metrics">
            <div className="metric-card">
              <span>CORE STATUS</span>
              <strong className="metric-green">OPERATIONAL</strong>
              <small><span className="status-dot green" /> Backend connection</small>
            </div>

            <div className="metric-card">
              <span>AI PROVIDERS</span>
              <strong>
                {status ? `${readyCount} / 3` : '— / 3'}
              </strong>
              <small>
                {status
                  ? Object.values(engines).filter(engine => !engine.ok)
                      .map(engine => `${engine.label} ${engineTag(engine.provider)}`)
                      .join(' · ') || 'All engines ready'
                  : 'Checking engines'}
              </small>
            </div>

            <div className="metric-card">
              <span>CONVERSATIONS</span>
              <strong>{String(conversations.length).padStart(2, '0')}</strong>
              <small>Stored locally in SQLite</small>
            </div>
          </section>

          <DailyBriefing onNavigate={setView} />

          <div className="section-heading">
            <div>
              <span className="eyebrow">YOUR WORKSPACE</span>
              <h2>Modules</h2>
            </div>
            <span className="muted">07 ACTIVE · 00 IN DEVELOPMENT</span>
          </div>

          <section className="module-grid">
            {modules.map(({ key: viewKey, name, description, icon: Icon, status: moduleStatus, active }) => (
              <article
                className={`module-card ${active ? 'module-active' : 'module-disabled'}${viewKey ? ' clickable' : ''}`}
                key={name}
                onClick={viewKey ? () => setView(viewKey) : undefined}
                role={viewKey ? 'button' : undefined}
                tabIndex={viewKey ? 0 : undefined}
                onKeyDown={viewKey ? event => {
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault()
                    setView(viewKey)
                  }
                } : undefined}
              >
                <div className="module-top">
                  <div className="module-icon"><Icon size={20} /></div>
                  <span className={active ? 'tag-active' : 'tag-planned'}>
                    {moduleStatus}
                  </span>
                </div>
                <h3>{name}</h3>
                <p>{description}</p>
                <div className="module-footer">
                  {active ? 'OPEN MODULE' : 'COMING NEXT'} <span>↗</span>
                </div>
              </article>
            ))}
          </section>

          <section className="backup-panel">
            <div className="backup-copy">
              <span className="eyebrow"><Database size={13} /> LOCAL DATA</span>
              <h3>Backup &amp; export</h3>
              <p className="muted">
                Download a consistent snapshot of the local database, or save a
                copy next to it. The last 10 local copies are kept. Snapshots
                include conversations, automations, security history, and the
                trading ledger. Restoring replaces current data and saves a
                safety copy first.
              </p>
              {backupInfo && (
                <small className="backup-ok">
                  Saved {backupInfo.name} · {formatSize(backupInfo.size)}
                </small>
              )}
              {backupError && <small className="backup-error">{backupError}</small>}
            </div>

            <div className="backup-actions">
              <a className="ghost-btn" href="/api/backup/database" download>
                <Download size={13} /> DOWNLOAD SNAPSHOT
              </a>
              <button
                type="button"
                className="ghost-btn"
                onClick={createBackup}
                disabled={backupBusy}
              >
                <Database size={13} />
                {backupBusy ? 'SAVING...' : 'SAVE LOCAL COPY'}
              </button>
              <button
                type="button"
                className="ghost-btn"
                onClick={() => verifyBackup(null)}
                disabled={Boolean(verifyBusy) || backups.length === 0}
              >
                <ShieldAlert size={13} />
                {verifyBusy === 'latest' ? ' VERIFYING...' : ' VERIFY LATEST'}
              </button>
              <small className="muted">
                {backups.length === 0
                  ? 'No local backups yet'
                  : `${backups.length} local backup${backups.length === 1 ? '' : 's'} · latest ${formatBackupTime(backups[0].created_at)}`}
                {backupMeta?.encryption_enabled ? ' · AES-256 encryption ON' : ' · encryption off'}
              </small>
              {verifyResult && (
                <small className="backup-ok">
                  Verified {verifyResult.name} · {verifyResult.integrity} · restore test {verifyResult.restore_test}
                  {verifyResult.counts?.conversations != null
                    ? ` · ${verifyResult.counts.conversations} conversations`
                    : ''}
                </small>
              )}
            </div>

            <div className="backup-list">
              <span className="eyebrow">LOCAL SNAPSHOTS</span>
              {backups.length === 0 ? (
                <small className="muted">
                  Nothing to restore yet. Save a local copy first.
                </small>
              ) : (
                backups.map(backup => (
                  <div className="backup-row" key={backup.name}>
                    <span className="backup-when">
                      {formatBackupTime(backup.created_at)}
                    </span>
                    <span className="backup-size">{formatSize(backup.size)}</span>
                    <span className="backup-name" title={backup.name}>
                      {backup.encrypted ? '🔒 ' : ''}{backup.name}
                    </span>
                    <button
                      type="button"
                      className="ghost-btn"
                      onClick={() => verifyBackup(backup)}
                      disabled={Boolean(verifyBusy) || Boolean(restoreBusy) || backupBusy}
                    >
                      <ShieldAlert size={12} />
                      {verifyBusy === backup.name ? ' VERIFYING...' : ' VERIFY'}
                    </button>
                    <button
                      type="button"
                      className="ghost-btn danger"
                      onClick={() => restoreBackup(backup)}
                      disabled={Boolean(restoreBusy) || backupBusy}
                    >
                      <RotateCcw size={12} />
                      {restoreBusy === backup.name ? ' RESTORING...' : ' RESTORE'}
                    </button>
                  </div>
                ))
              )}
            </div>
          </section>

          <SettingsTransfer />

          <Alerts />

          <NotificationCenter />

          <section className="jarvis-panel">
            <div className="chat-header">
              <div className="chat-title">
                <div className="jarvis-icon"><Sparkles size={19} /></div>
                <div>
                  <span className="eyebrow">INTELLIGENCE INTERFACE</span>
                  <h2>JARVIS <span>AI</span></h2>
                  {status?.live_context_enabled && (
                    <span
                      className="live-context"
                      title="Replies are grounded in current security, automation, trading, and QA telemetry."
                    >
                      <CircleDot size={9} /> LIVE CONTEXT
                    </span>
                  )}
                </div>
              </div>

              <div className="provider-control">
                <label htmlFor="provider">AI ENGINE</label>
                <div className="select-wrap">
                  <select
					  id="provider"
					  value={provider}
					  onChange={e => setProvider(e.target.value)}
					>
					  <option value="ollama">Ollama · Local · {engineTag('ollama')}</option>
					  <option value="gemini">Gemini · Cloud · {engineTag('gemini')}</option>
					  <option value="openai">OpenAI · Cloud · {engineTag('openai')}</option>
					</select>
                  <ChevronDown size={14} />
                </div>
              </div>
            </div>

            <div className="chat-toolbar">
              <div className="conversation-picker">
                <label htmlFor="conversation">CONVERSATION</label>
                <div className="select-wrap">
                  <select
                    id="conversation"
                    value={conversationId ?? ''}
                    onChange={e => openConversation(e.target.value || null)}
                    disabled={loadingConversation || sending}
                  >
                    <option value="">New conversation</option>
                    {conversations.map(item => (
                      <option key={item.id} value={item.id}>
                        {item.title}
                      </option>
                    ))}
                  </select>
                  <ChevronDown size={14} />
                </div>
              </div>

              <div className="conversation-actions">
                <JarvisActions onResult={appendActionResult} />
                <button
                  type="button"
                  className="ghost-btn"
                  onClick={startNewChat}
                  disabled={sending}
                >
                  <Plus size={13} /> NEW
                </button>
                {conversationId && (
                  <button
                    type="button"
                    className="ghost-btn danger"
                    onClick={deleteConversation}
                    disabled={sending}
                  >
                    <Trash2 size={13} /> DELETE
                  </button>
                )}
              </div>
            </div>

            <div className="provider-info">
			  <span className={`status-dot ${selectedDot}`} />

			  <span>
				{selectedEngine
				  ? `${selectedEngine.label} · ${engineTag(provider)} · ${selectedEngine.model}`
				  : 'Checking engines...'}
				{selectedEngine?.latency_ms != null && selectedEngine.ok
				  ? ` · ${selectedEngine.latency_ms} ms`
				  : ''}
				{selectedEngine && !selectedEngine.ok
				  ? ` — ${selectedEngine.detail}`
				  : ''}
			  </span>

			  <button
				onClick={probeProviders}
				className="refresh-btn"
				disabled={probing}
			  >
				{probing ? 'CHECKING...' : 'REFRESH STATUS'}
			  </button>
			</div>

            <div className="chat-messages">
              {messages.map((item, index) => (
                <div className={'message-row ' + item.role} key={index}>
                  <div className="message-avatar">
                    {item.role === 'user'
                      ? 'YOU'
                      : item.role === 'error' ? '!' : 'J'}
                  </div>

                  <div className="message-content">
                    <span className="message-role">
                      {item.role === 'user'
                        ? 'YOU'
                        : item.role === 'error' ? 'SYSTEM ERROR' : 'JARVIS'}
                      {item.model && <small> · {item.model}</small>}
                      {item.context && <small className="context-tag"> · live</small>}
                    </span>
                    {item.notice && <small className="msg-notice">{item.notice}</small>}
                    <p>{item.text}</p>
                    {item.suggestions?.length > 0 && (
                      <div className="suggested-actions">
                        <span className="eyebrow">SUGGESTED ACTIONS · CONFIRM TO RUN</span>
                        {item.suggestions.map((suggestion, suggestionIndex) => (
                          <button
                            type="button"
                            className="ghost-btn"
                            key={`${suggestion.action}-${suggestion.automation_id || suggestionIndex}`}
                            onClick={() => runSuggestedAction(suggestion)}
                            disabled={sending}
                          >
                            {suggestion.title}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              ))}

              {(sending || loadingConversation) && (
                <div className="message-row">
                  <div className="message-avatar">J</div>
                  <div className="message-content">
                    <span className="message-role">JARVIS</span>
                    <p className="typing">
                      {loadingConversation ? 'Loading conversation...' : 'Processing request...'}
                    </p>
                  </div>
                </div>
              )}

              <div ref={endRef} />
            </div>

            <form className="chat-form" onSubmit={sendMessage}>
              <Terminal size={17} />
              <input
                value={message}
                onChange={e => setMessage(e.target.value)}
                placeholder={'Send a message to JARVIS using ' + providerLabel + '...'}
                disabled={sending || loadingConversation}
              />
              <button
                type="submit"
                disabled={sending || loadingConversation || !message.trim()}
              >
                <Send size={16} /> SEND
              </button>
            </form>

            <div className="chat-footnote">
              JARVIS prototype · Conversations are stored locally in SQLite · Delete anytime
            </div>
          </section>
            </>
          )}

          <footer>
            NEXUS <span>·</span> LOCAL-FIRST BY DESIGN
            <span>·</span> YOUR SYSTEM, YOUR CONTROL
          </footer>
        </div>
      </section>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onNavigate={next => setView(next)}
        onNewChat={() => {
          setView('overview')

          if (!sending) startNewChat()
        }}
        onOpenConversation={id => {
          setView('overview')
          openConversation(id)
        }}
        onProbe={probeProviders}
        onBackup={createBackup}
      />

      <AccountPanel
        open={accountOpen}
        onClose={() => setAccountOpen(false)}
        username={auth.username}
        onSignOut={() => {
          setAccountOpen(false)
          signOut()
        }}
        onCredentialsChange={hasCredentials => setAuth(current => ({
          ...current,
          webauthn: hasCredentials
        }))}
      />
    </main>
  )
}
