import { useCallback, useEffect, useRef, useState } from 'react'
import {
  AreaChart, Area, XAxis, YAxis, CartesianGrid,
  Tooltip, ResponsiveContainer
} from 'recharts'
import {
  Activity, Cpu, HardDrive, MemoryStick, Network,
  RefreshCw, ServerCog, TriangleAlert, CircleCheck, ArrowDown, ArrowUp
} from 'lucide-react'

import { apiFetch } from './api'
import MonitorThresholds from './MonitorThresholds'

const POLL_MS = 3000
const MAX_SAMPLES = 60

function formatBytes(value, digits = 1) {
  if (!Number.isFinite(value) || value <= 0) return '0 B'

  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  const power = Math.min(
    units.length - 1,
    Math.floor(Math.log(value) / Math.log(1024))
  )

  return `${(value / 1024 ** power).toFixed(power === 0 ? 0 : digits)} ${units[power]}`
}

function formatUptime(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return '—'

  const days = Math.floor(seconds / 86400)
  const hours = Math.floor((seconds % 86400) / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)

  if (days > 0) return `${days}d ${hours}h ${minutes}m`
  if (hours > 0) return `${hours}h ${minutes}m`

  return `${minutes}m`
}

function levelClass(level) {
  if (level === 'critical') return 'red'
  if (level === 'warning') return 'amber'
  return 'green'
}

export default function SystemMonitor() {
  const [data, setData] = useState(null)
  const [samples, setSamples] = useState([])
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(true)
  const [paused, setPaused] = useState(false)
  const inFlight = useRef(false)

  const load = useCallback(async () => {
    if (inFlight.current) return

    inFlight.current = true

    try {
      const response = await apiFetch('/api/monitor')
      const payload = await response.json()

      if (!response.ok) {
        throw new Error(payload.detail || 'Monitor request failed.')
      }

      setData(payload.snapshot)
      setSamples(prev => {
        const incoming = payload.samples ?? []
        const merged = [...prev, ...incoming]
        const seen = new Map()

        for (const sample of merged) {
          seen.set(`${sample.time}|${sample.cpu}|${sample.memory}`, sample)
        }

        return [...seen.values()].slice(-MAX_SAMPLES)
      })
      setError(null)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
      inFlight.current = false
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  useEffect(() => {
    if (paused) return undefined

    const timer = setInterval(load, POLL_MS)
    return () => clearInterval(timer)
  }, [load, paused])

  if (loading && !data) {
    return (
      <div className="monitor-loading">
        <RefreshCw size={16} className="spin" /> Sampling local telemetry...
      </div>
    )
  }

  if (error && !data) {
    return (
      <div className="monitor-loading red">
        <TriangleAlert size={16} /> {error}
      </div>
    )
  }

  const health = data.health
  const maxDisk = [...data.disks].sort((a, b) => b.percent - a.percent)[0]
  const chartData = samples.map(sample => ({
    time: sample.time,
    CPU: sample.cpu,
    Memory: sample.memory
  }))

  return (
    <section className="monitor">
      <div className="monitor-head">
        <div>
          <div className="eyebrow">
            <Activity size={13} /> LIVE TELEMETRY
          </div>
          <h2>System Monitor</h2>
          <p className="monitor-sub">
            {data.hostname} · {data.platform} · up {formatUptime(data.uptime)}
          </p>
        </div>

        <div className="monitor-controls">
          <span className="muted">EVERY {POLL_MS / 1000}s</span>
          <button
            type="button"
            className="ghost-btn"
            onClick={() => setPaused(value => !value)}
          >
            {paused ? 'RESUME' : 'PAUSE'}
          </button>
          <button type="button" className="ghost-btn" onClick={load}>
            <RefreshCw size={12} /> REFRESH
          </button>
        </div>
      </div>

      <div className={`health-banner ${levelClass(health.status)}`}>
        {health.status === 'healthy'
          ? <CircleCheck size={16} />
          : <TriangleAlert size={16} />}

        <b>
          {health.status === 'healthy'
            ? 'All readings normal'
            : health.status === 'warning'
              ? 'Needs attention'
              : 'Critical conditions'}
        </b>

        <span>
          {health.alerts.length === 0
            ? 'CPU, memory, and disk are within thresholds.'
            : health.alerts.map(alert => alert.title).join(' · ')}
        </span>
      </div>

      {health.alerts.length > 0 && (
        <ul className="alert-list">
          {health.alerts.map((alert, index) => (
            <li key={index} className={levelClass(alert.level)}>
              <span className={`status-dot ${levelClass(alert.level)}`} />
              <b>{alert.title}</b>
              <span>{alert.detail}</span>
            </li>
          ))}
        </ul>
      )}

      <MonitorThresholds onSaved={load} />

      <div className="monitor-metrics">
        <article className="monitor-metric">
          <span><Cpu size={13} /> CPU</span>
          <strong className={data.cpu.percent >= 85 ? 'red' : ''}>
            {data.cpu.percent.toFixed(1)}%
          </strong>
          <small>
            {data.cpu.logical} threads
            {data.cpu.frequency_mhz ? ` · ${data.cpu.frequency_mhz} MHz` : ''}
          </small>
        </article>

        <article className="monitor-metric">
          <span><MemoryStick size={13} /> MEMORY</span>
          <strong className={data.memory.percent >= 90 ? 'red' : ''}>
            {data.memory.percent.toFixed(1)}%
          </strong>
          <small>
            {formatBytes(data.memory.used)} of {formatBytes(data.memory.total)}
          </small>
        </article>

        <article className="monitor-metric">
          <span><HardDrive size={13} /> DISK</span>
          <strong className={maxDisk && maxDisk.percent >= 90 ? 'red' : ''}>
            {maxDisk ? `${maxDisk.percent.toFixed(0)}%` : '—'}
          </strong>
          <small>
            {maxDisk
              ? `${maxDisk.device} · ${formatBytes(maxDisk.free)} free`
              : 'No disks reported'}
          </small>
        </article>

        <article className="monitor-metric">
          <span><Network size={13} /> NETWORK</span>
          <strong>{formatBytes(data.network.recv_per_sec)}/s</strong>
          <small>
            <ArrowDown size={10} className="green" /> {formatBytes(data.network.recv_per_sec)}
            {'  '}
            <ArrowUp size={10} className="cyan" /> {formatBytes(data.network.sent_per_sec)}
          </small>
        </article>
      </div>

      <div className="monitor-grid">
        <article className="panel chart-panel">
          <div className="panel-head">
            <div>
              <span className="eyebrow">LAST {MAX_SAMPLES} SAMPLES</span>
              <h3>CPU and memory</h3>
            </div>
            <span className="muted">{chartData.length} POINTS</span>
          </div>

          <div className="chart-box">
            {chartData.length > 1 ? (
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={chartData} margin={{ top: 6, right: 8, left: -18, bottom: 0 }}>
                  <defs>
                    <linearGradient id="cpuFill" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#60d7ec" stopOpacity={0.35} />
                      <stop offset="100%" stopColor="#60d7ec" stopOpacity={0} />
                    </linearGradient>
                    <linearGradient id="memFill" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#55d9a1" stopOpacity={0.3} />
                      <stop offset="100%" stopColor="#55d9a1" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid stroke="#1d2b3d" strokeDasharray="3 3" vertical={false} />
                  <XAxis
                    dataKey="time"
                    tick={{ fill: '#687d96', fontSize: 9 }}
                    stroke="#25354b"
                    interval="preserveStartEnd"
                    minTickGap={40}
                  />
                  <YAxis
                    domain={[0, 100]}
                    tick={{ fill: '#687d96', fontSize: 9 }}
                    stroke="#25354b"
                    width={38}
                  />
                  <Tooltip
                    contentStyle={{
                      background: '#0b111c',
                      border: '1px solid #2b3d54',
                      borderRadius: 8,
                      fontSize: 11,
                      color: '#dce7f5'
                    }}
                    labelStyle={{ color: '#8da1b8' }}
                  />
                  <Area
                    type="monotone"
                    dataKey="CPU"
                    stroke="#60d7ec"
                    strokeWidth={1.8}
                    fill="url(#cpuFill)"
                    isAnimationActive={false}
                  />
                  <Area
                    type="monotone"
                    dataKey="Memory"
                    stroke="#55d9a1"
                    strokeWidth={1.8}
                    fill="url(#memFill)"
                    isAnimationActive={false}
                  />
                </AreaChart>
              </ResponsiveContainer>
            ) : (
              <div className="chart-empty">Collecting samples...</div>
            )}
          </div>
        </article>

        <article className="panel">
          <div className="panel-head">
            <div>
              <span className="eyebrow">PER CORE</span>
              <h3>Processor load</h3>
            </div>
          </div>

          <div className="core-grid">
            {data.cpu.per_core.map((value, index) => (
              <div className="core" key={index}>
                <div className="core-bar">
                  <span
                    style={{ height: `${Math.min(100, value)}%` }}
                    className={value >= 85 ? 'hot' : ''}
                  />
                </div>
                <b>{value.toFixed(0)}%</b>
                <small>#{index}</small>
              </div>
            ))}
          </div>
        </article>

        <article className="panel">
          <div className="panel-head">
            <div>
              <span className="eyebrow">STORAGE</span>
              <h3>Volumes</h3>
            </div>
          </div>

          <div className="disk-list">
            {data.disks.map(disk => (
              <div className="disk-row" key={disk.mountpoint}>
                <div className="disk-top">
                  <b>{disk.device}</b>
                  <span>{disk.percent.toFixed(0)}%</span>
                </div>
                <div className="disk-bar">
                  <span
                    className={disk.percent >= 85 ? 'hot' : ''}
                    style={{ width: `${Math.min(100, disk.percent)}%` }}
                  />
                </div>
                <small>
                  {formatBytes(disk.used)} used · {formatBytes(disk.free)} free
                  {' · '}{disk.fstype || 'unknown'}
                </small>
              </div>
            ))}
          </div>
        </article>

        <article className="panel proc-panel">
          <div className="panel-head">
            <div>
              <span className="eyebrow">TOP CONSUMERS</span>
              <h3>Processes</h3>
            </div>
            <span className="muted">BY CPU</span>
          </div>

          <div className="proc-table">
            <div className="proc-head">
              <span>PID</span>
              <span>PROCESS</span>
              <span>CPU</span>
              <span>MEM</span>
            </div>
            {data.processes.map(process => (
              <div className="proc-row" key={process.pid}>
                <span className="muted">{process.pid}</span>
                <b title={process.name}>{process.name}</b>
                <span className={process.cpu >= 25 ? 'red' : ''}>
                  {process.cpu.toFixed(1)}%
                </span>
                <span>{process.memory_mb.toFixed(0)} MB</span>
              </div>
            ))}
          </div>
        </article>
      </div>

      <div className="monitor-foot">
        <ServerCog size={13} />
        Read-only telemetry sampled on this machine · nothing leaves localhost
        {error && <span className="red"> · last poll failed: {error}</span>}
      </div>
    </section>
  )
}
