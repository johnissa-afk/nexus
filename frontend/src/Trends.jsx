import { useCallback, useEffect, useState } from 'react'
import {
  ResponsiveContainer, LineChart, Line, XAxis, YAxis, Tooltip,
  CartesianGrid, Legend
} from 'recharts'
import { Activity, Download, RefreshCw } from 'lucide-react'

import { apiFetch } from './api'

const RANGES = [7, 30, 90]

function label(value) {
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? ''
    : date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

function number(value, digits = 0) {
  return value == null || Number.isNaN(Number(value))
    ? '—'
    : Number(value).toLocaleString(undefined, {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits
    })
}

function delta(value, suffix = '') {
  if (value == null || Number.isNaN(Number(value))) return 'no weekly baseline'
  const numeric = Number(value)
  const sign = numeric > 0 ? '+' : ''
  return `${sign}${number(numeric, Math.abs(numeric) < 10 ? 1 : 0)}${suffix} since last week`
}

function DeltaCard({ title, value, change, detail, invert }) {
  const numeric = change == null ? 0 : Number(change)
  const good = invert ? numeric < 0 : numeric > 0
  const bad = invert ? numeric > 0 : numeric < 0

  return (
    <div className="metric-card trend-card">
      <span>{title}</span>
      <strong>{value}</strong>
      <small className={good ? 'delta-good' : bad ? 'delta-bad' : ''}>
        {detail}
      </small>
    </div>
  )
}

export default function Trends() {
  const [days, setDays] = useState(30)
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(false)

  const load = useCallback(async (range = days) => {
    setLoading(true)

    try {
      const response = await apiFetch(`/api/trends?days=${range}`)
      const payload = await response.json()

      if (!response.ok) throw new Error(payload.detail || 'Trend history unavailable.')

      setData(payload)
      setError(null)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }, [days])

  useEffect(() => {
    load(days)
  }, [days, load])

  const points = (data?.points ?? []).map(point => ({
    ...point,
    day: label(point.captured_at)
  }))

  const hasSecurity = points.some(
    point => point.security_open != null || point.security_high != null
  )

  // Older samples have NULL security columns; plotting them would stretch the
  // x-axis across days of blanks and squeeze the real series into the edge.
  const securityPoints = points.filter(
    point => point.security_open != null || point.security_high != null
  )

  async function capture() {
    await apiFetch('/api/trends/capture', { method: 'POST' })
    await load(days)
  }

  return (
    <section className="trends-page">
      <div className="section-heading">
        <div>
          <span className="eyebrow"><Activity size={13} /> HISTORY</span>
          <h2>Trends</h2>
        </div>
        <div className="trend-controls">
          {RANGES.map(range => (
            <button
              key={range}
              type="button"
              className={range === days ? 'ghost-btn active' : 'ghost-btn'}
              onClick={() => setDays(range)}
            >
              {range}D
            </button>
          ))}
          <button type="button" className="ghost-btn" onClick={() => load()} disabled={loading}>
            <RefreshCw size={12} /> {loading ? 'LOADING' : 'REFRESH'}
          </button>
          <button type="button" className="ghost-btn" onClick={capture}>
            <Activity size={12} /> CAPTURE
          </button>
          <a
            className="ghost-btn"
            href={`/api/trends/export.csv?days=${days}`}
          >
            <Download size={12} /> CSV
          </a>
          <a
            className="ghost-btn"
            href={`/api/trends/export.json?days=${days}`}
          >
            <Download size={12} /> JSON
          </a>
        </div>
      </div>

      {error && <small className="backup-error">{error}</small>}

      <div className="metrics trend-metrics">
        <DeltaCard
          title="OPEN FINDINGS"
          value={number(data?.latest?.security_open)}
          change={data?.deltas?.security_open}
          detail={delta(data?.deltas?.security_open)}
          invert
        />
        <DeltaCard
          title="UNTRUSTED DEVICES"
          value={number(data?.latest?.untrusted_devices)}
          change={data?.deltas?.untrusted_devices}
          detail={delta(data?.deltas?.untrusted_devices)}
          invert
        />
        <DeltaCard
          title="QA SCORE"
          value={number(data?.latest?.qa_score)}
          change={data?.deltas?.qa_score}
          detail={delta(data?.deltas?.qa_score)}
        />
        <DeltaCard
          title="PORTFOLIO EQUITY"
          value={data?.latest?.portfolio_equity == null
            ? '—'
            : `$${number(data.latest.portfolio_equity, 2)}`}
          change={data?.deltas?.portfolio_equity}
          detail={delta(data?.deltas?.portfolio_equity)}
        />
      </div>

      {points.length === 0 ? (
        <div className="panel empty-panel">
          <p>No trend samples yet. NEXUS records one every few minutes on the Overview page.</p>
          <button type="button" className="ghost-btn" onClick={async () => {
            await apiFetch('/api/trends/capture', { method: 'POST' })
            load(days)
          }}>
            CAPTURE NOW
          </button>
        </div>
      ) : (
        <>
          <div className="panel trend-chart">
            <div className="panel-head">
              <h3>Security findings</h3>
              <small className="muted">Open and high-severity findings over time</small>
            </div>
            {hasSecurity ? (
              <ResponsiveContainer width="100%" height={240}>
                <LineChart data={securityPoints}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.15)" />
                  <XAxis dataKey="day" stroke="#64748b" tick={{ fontSize: 11 }} />
                  <YAxis allowDecimals={false} stroke="#64748b" tick={{ fontSize: 11 }} />
                  <Tooltip contentStyle={{ background: '#0f172a', border: '1px solid #1e293b' }} />
                  <Legend />
                  <Line type="monotone" dataKey="security_open" name="Open" stroke="#38bdf8" dot={{ r: 2 }} />
                  <Line type="monotone" dataKey="security_high" name="High" stroke="#f87171" dot={{ r: 2 }} />
                </LineChart>
              </ResponsiveContainer>
            ) : (
              <div className="trend-chart-empty">
                <p className="muted">
                  Security counts were not being recorded before this update, so
                  older samples are blank. Capture a sample now to start the
                  series; the background sampler then keeps it going.
                </p>
                <button type="button" className="ghost-btn" onClick={capture}>
                  <Activity size={12} /> CAPTURE NOW
                </button>
              </div>
            )}
          </div>

          <div className="trend-chart-grid">
            <div className="panel trend-chart">
              <div className="panel-head">
                <h3>QA score</h3>
                <small className="muted">Latest scan score</small>
              </div>
              <ResponsiveContainer width="100%" height={220}>
                <LineChart data={points}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.15)" />
                  <XAxis dataKey="day" stroke="#64748b" tick={{ fontSize: 11 }} />
                  <YAxis domain={[0, 100]} stroke="#64748b" tick={{ fontSize: 11 }} />
                  <Tooltip contentStyle={{ background: '#0f172a', border: '1px solid #1e293b' }} />
                  <Line type="monotone" dataKey="qa_score" name="Score" stroke="#a78bfa" dot={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>

            <div className="panel trend-chart">
              <div className="panel-head">
                <h3>Portfolio equity</h3>
                <small className="muted">Current trading mode</small>
              </div>
              <ResponsiveContainer width="100%" height={220}>
                <LineChart data={points}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.15)" />
                  <XAxis dataKey="day" stroke="#64748b" tick={{ fontSize: 11 }} />
                  <YAxis domain={['auto', 'auto']} stroke="#64748b" tick={{ fontSize: 11 }} />
                  <Tooltip contentStyle={{ background: '#0f172a', border: '1px solid #1e293b' }} />
                  <Line type="monotone" dataKey="portfolio_equity" name="Equity" stroke="#34d399" dot={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>
        </>
      )}
    </section>
  )
}
