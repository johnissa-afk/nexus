import { useCallback, useEffect, useState } from 'react'
import {
  CalendarDays, RefreshCw, ScanSearch, ShieldAlert, TrendingUp, Workflow
} from 'lucide-react'

import { apiFetch } from './api'

const MODE_LABELS = {
  sim: 'Simulator',
  alpaca_paper: 'Alpaca paper',
  alpaca_live: 'Alpaca live'
}

const ACTION_LABELS = {
  monitor_report: 'System report',
  chat: 'AI prompt',
  security_scan: 'Security scan',
  qa_scan: 'QA scan',
  backup: 'Local backup',
  trading_digest: 'Trading digest'
}

function gradeFor(score) {
  if (score == null) return null
  if (score >= 90) return 'A'
  if (score >= 80) return 'B'
  if (score >= 70) return 'C'
  if (score >= 55) return 'D'
  return 'F'
}

function until(value) {
  if (!value) return null

  const target = new Date(value)
  const diff = target.getTime() - Date.now()

  if (Number.isNaN(diff)) return null
  if (diff <= 0) return 'due now'

  const minutes = Math.round(diff / 60000)

  if (minutes < 60) return `in ${minutes}m`

  const hours = Math.round(minutes / 60)

  if (hours < 24) return `in ${hours}h`

  return `in ${Math.round(hours / 24)}d`
}

function when(value) {
  if (!value) return ''

  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? ''
    : date.toLocaleString(undefined, {
        weekday: 'short',
        hour: '2-digit',
        minute: '2-digit'
      })
}

function money(value) {
  return value == null
    ? '—'
    : `$${Number(value).toLocaleString(undefined, {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2
      })}`
}

export default function DailyBriefing({ onNavigate }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)

  const load = useCallback(async () => {
    setLoading(true)

    try {
      const response = await apiFetch('/api/briefing')
      const payload = await response.json()

      if (!response.ok) {
        throw new Error(payload.detail || 'Could not load the briefing.')
      }

      setData(payload)
      setError(null)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
    const timer = setInterval(load, 60000)
    return () => clearInterval(timer)
  }, [load])

  const security = data?.security
  const automation = data?.automation
  const trade = data?.trading
  const qa = data?.qa?.latest

  const severity = security?.high
    ? 'red'
    : security?.medium ? 'amber' : 'green'

  const pnl = trade?.day_pnl
  const pnlClass = pnl == null ? '' : pnl >= 0 ? 'green' : 'red'
  const qaGrade = gradeFor(qa?.score)
  const next = automation?.next

  const today = new Date().toLocaleDateString(undefined, {
    weekday: 'long',
    month: 'long',
    day: 'numeric'
  })

  return (
    <section className="briefing-panel">
      <div className="briefing-header">
        <div>
          <span className="eyebrow"><CalendarDays size={13} /> DAILY BRIEFING</span>
          <h3>{today}</h3>
          <p className="muted">
            Security, scheduling, portfolio, and site quality at a glance.
          </p>
        </div>
        <button type="button" className="ghost-btn" onClick={load} disabled={loading}>
          <RefreshCw size={12} /> {loading ? 'UPDATING...' : 'REFRESH'}
        </button>
      </div>

      {error && <small className="backup-error">{error}</small>}

      <div className="briefing-grid">
        <button
          type="button"
          className="briefing-card"
          onClick={() => onNavigate?.('security')}
        >
          <div className="briefing-card-top">
            <ShieldAlert size={15} />
            <span>SECURITY</span>
            <span className={`status-dot ${severity}`} />
          </div>
          <strong className={severity === 'red' ? 'red' : severity === 'amber' ? 'amber' : 'green'}>
            {security ? `${security.open_total} open` : '—'}
          </strong>
          <small>
            {security
              ? `${security.high} high · ${security.medium} medium · ${security.untrusted_devices} untrusted`
              : 'Loading'}
          </small>
          <span className="briefing-foot">
            {security?.last_scan_at ? `Last scan ${when(security.last_scan_at)}` : 'No scan yet'}
          </span>
        </button>

        <button
          type="button"
          className="briefing-card"
          onClick={() => onNavigate?.('automations')}
        >
          <div className="briefing-card-top">
            <Workflow size={15} />
            <span>NEXT JOB</span>
            <span className={`status-dot ${next ? 'green' : 'amber'}`} />
          </div>
          <strong className="briefing-name">
            {next ? next.name : automation ? 'Nothing scheduled' : '—'}
          </strong>
          <small>
            {next
              ? `${ACTION_LABELS[next.action] || next.action} · ${when(next.next_run_at)} (${until(next.next_run_at)})`
              : automation
                ? `${automation.enabled} enabled job${automation.enabled === 1 ? '' : 's'} · no future run`
                : 'Loading'}
          </small>
          <span className="briefing-foot">
            {automation ? `${automation.runs} runs recorded` : ''}
          </span>
        </button>

        <button
          type="button"
          className="briefing-card"
          onClick={() => onNavigate?.('trading')}
        >
          <div className="briefing-card-top">
            <TrendingUp size={15} />
            <span>PORTFOLIO</span>
            <span className={`status-dot ${trade?.kill_engaged ? 'red' : 'green'}`} />
          </div>
          <strong>{trade ? money(trade.equity) : '—'}</strong>
          <small className={pnlClass}>
            {trade && trade.error
              ? trade.error
              : trade
                ? `Day P&L ${pnl >= 0 ? '+' : ''}${money(pnl)}${trade.day_pnl_pct == null ? '' : ` (${trade.day_pnl_pct >= 0 ? '+' : ''}${trade.day_pnl_pct}%)`}`
                : 'Loading'}
          </small>
          <span className="briefing-foot">
            {trade
              ? `${MODE_LABELS[trade.mode] || trade.mode} · ${trade.open_positions} position${trade.open_positions === 1 ? '' : 's'}${trade.kill_engaged ? ' · KILL SWITCH' : ''}`
              : ''}
          </span>
        </button>

        <button
          type="button"
          className="briefing-card"
          onClick={() => onNavigate?.('qa')}
        >
          <div className="briefing-card-top">
            <ScanSearch size={15} />
            <span>QA SCORE</span>
            <span className={`status-dot ${qa?.score == null ? 'amber' : qa.score >= 80 ? 'green' : 'amber'}`} />
          </div>
          <strong>
            {qa?.score != null ? `${qa.score} / 100` : qa ? qa.status : '—'}
          </strong>
          <small>
            {qa
              ? `${qaGrade ? `Grade ${qaGrade} · ` : ''}${qa.status === 'done' ? 'latest finished scan' : qa.status}`
              : 'No scans yet'}
          </small>
          <span className="briefing-foot">
            {qa?.url
              ? qa.url.replace(/^https?:\/\//, '').slice(0, 48)
              : 'Run a QA scan to populate this'}
          </span>
        </button>
      </div>
    </section>
  )
}
