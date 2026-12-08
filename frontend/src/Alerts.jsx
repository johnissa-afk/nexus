import { useEffect, useState } from 'react'
import { Bell, Plus, RefreshCw, Trash2 } from 'lucide-react'

import { apiFetch } from './api'

const METRICS = [
  { value: 'cpu_percent', label: 'CPU %', event: false, module: 'system' },
  { value: 'memory_percent', label: 'Memory %', event: false, module: 'system' },
  { value: 'disk_percent', label: 'Busiest disk %', event: false, module: 'system' },
  { value: 'open_findings', label: 'Open security findings', event: false, module: 'security' },
  { value: 'high_findings', label: 'High security findings', event: false, module: 'security' },
  { value: 'untrusted_devices', label: 'Untrusted devices', event: false, module: 'security' },
  { value: 'qa_score', label: 'QA score', event: false, module: 'qa' },
  { value: 'qa_delta', label: 'QA score change', event: false, module: 'qa' },
  { value: 'portfolio_equity', label: 'Portfolio equity ($)', event: false, module: 'trading' },
  { value: 'day_pnl_pct', label: 'Day P/L %', event: false, module: 'trading' },
  { value: 'new_lan_device', label: 'New LAN device (event)', event: true, module: 'security' },
  { value: 'stop_loss_hit', label: 'Stop-loss hit (event)', event: true, module: 'trading' }
]

const EMPTY = {
  name: '',
  metric: 'cpu_percent',
  operator: '>',
  threshold: 90,
  duration_minutes: 5,
  cooldown_minutes: 30,
  action: 'notify',
  automation_id: '',
  enabled: true
}

function condition(rule) {
  if (rule.event) return 'fires when the event occurs'
  return `${rule.operator} ${rule.threshold}${rule.unit || ''} for ${Math.round(rule.duration_seconds / 60)} min`
}

export default function Alerts() {
  const [rules, setRules] = useState([])
  const [events, setEvents] = useState([])
  const [automations, setAutomations] = useState([])
  const [form, setForm] = useState(EMPTY)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)

  const selectedMetric = METRICS.find(item => item.value === form.metric)

  async function load() {
    try {
      const [ruleResponse, eventResponse, automationResponse] = await Promise.all([
        apiFetch('/api/alerts/rules'),
        apiFetch('/api/alerts/events?limit=8'),
        apiFetch('/api/automations')
      ])
      const ruleData = await ruleResponse.json()
      const eventData = await eventResponse.json()
      const automationData = await automationResponse.json()

      if (!ruleResponse.ok) throw new Error(ruleData.detail || 'Alert rules unavailable.')

      setRules(ruleData.rules ?? [])
      setEvents(eventData.events ?? [])
      setAutomations(
        (automationData.automations ?? []).filter(job => job.authorized)
      )
      setError(null)
    } catch (err) {
      setError(err.message)
    }
  }

  useEffect(() => {
    load()
  }, [])

  function update(key, value) {
    setForm(current => ({ ...current, [key]: value }))
  }

  async function createRule(event) {
    event.preventDefault()
    setBusy(true)

    try {
      const response = await apiFetch('/api/alerts/rules', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: form.name,
          metric: form.metric,
          operator: selectedMetric?.event ? 'event' : form.operator,
          threshold: Number(form.threshold) || 0,
          duration_seconds: selectedMetric?.event
            ? 0
            : Math.max(0, Math.round(Number(form.duration_minutes) * 60)),
          cooldown_seconds: Math.max(0, Math.round(Number(form.cooldown_minutes) * 60)),
          action: form.action,
          automation_id: form.action === 'automation' ? form.automation_id || null : null,
          enabled: form.enabled
        })
      })
      const data = await response.json()

      if (!response.ok) throw new Error(data.detail || 'Could not create the rule.')

      setForm(EMPTY)
      await load()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  async function toggle(rule) {
    try {
      const response = await apiFetch(`/api/alerts/rules/${rule.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !rule.enabled })
      })

      if (!response.ok) throw new Error('Could not update the rule.')
      await load()
    } catch (err) {
      setError(err.message)
    }
  }

  async function remove(rule) {
    if (!window.confirm(`Delete the alert rule "${rule.name}"?`)) return

    try {
      const response = await apiFetch(`/api/alerts/rules/${rule.id}`, {
        method: 'DELETE'
      })

      if (!response.ok) throw new Error('Could not delete the rule.')
      await load()
    } catch (err) {
      setError(err.message)
    }
  }

  return (
    <section className="panel alerts-panel">
      <div className="panel-head">
        <div>
          <span className="eyebrow"><Bell size={13} /> ALERT RULES</span>
          <h3>One rule engine</h3>
        </div>
        <button type="button" className="ghost-btn" onClick={load}>
          <RefreshCw size={12} /> REFRESH
        </button>
      </div>

      <p className="muted">
        Rules can notify you or run one authorized automation. Thresholds must
        stay true for the duration you choose before they fire.
      </p>

      {error && <small className="backup-error">{error}</small>}

      <div className="alert-rule-list">
        {rules.length === 0 && <small className="muted">No rules yet.</small>}
        {rules.map(rule => (
          <div className="alert-rule" key={rule.id}>
            <div>
              <b>{rule.name}</b>
              <small className="muted">
                {rule.module} · {rule.label} {condition(rule)} · {rule.action === 'automation' ? 'runs automation' : 'notifies'}
              </small>
            </div>
            <div className="alert-rule-actions">
              <button
                type="button"
                className={rule.enabled ? 'ghost-btn active' : 'ghost-btn'}
                onClick={() => toggle(rule)}
              >
                {rule.enabled ? 'ON' : 'OFF'}
              </button>
              <button
                type="button"
                className="ghost-btn danger"
                onClick={() => remove(rule)}
              >
                <Trash2 size={12} />
              </button>
            </div>
          </div>
        ))}
      </div>

      <form className="alert-form" onSubmit={createRule}>
        <input
          value={form.name}
          onChange={event => update('name', event.target.value)}
          placeholder="Rule name"
          required
        />
        <select value={form.metric} onChange={event => update('metric', event.target.value)}>
          {METRICS.map(metric => (
            <option key={metric.value} value={metric.value}>
              {metric.module.toUpperCase()} · {metric.label}
            </option>
          ))}
        </select>
        {!selectedMetric?.event && (
          <>
            <select value={form.operator} onChange={event => update('operator', event.target.value)}>
              <option value=">">above &gt;</option>
              <option value=">=">at least ≥</option>
              <option value="<">below &lt;</option>
              <option value="<=">at most ≤</option>
            </select>
            <input
              type="number"
              step="any"
              value={form.threshold}
              onChange={event => update('threshold', event.target.value)}
              placeholder="Threshold"
            />
            <input
              type="number"
              min="0"
              value={form.duration_minutes}
              onChange={event => update('duration_minutes', event.target.value)}
              placeholder="For minutes"
              title="Condition must hold this long"
            />
          </>
        )}
        <input
          type="number"
          min="0"
          value={form.cooldown_minutes}
          onChange={event => update('cooldown_minutes', event.target.value)}
          title="Minimum minutes between alerts"
          placeholder="Cooldown"
        />
        <select value={form.action} onChange={event => update('action', event.target.value)}>
          <option value="notify">Notify</option>
          <option value="automation">Run automation</option>
        </select>
        {form.action === 'automation' && (
          <select
            value={form.automation_id}
            onChange={event => update('automation_id', event.target.value)}
            required
          >
            <option value="">Choose an automation</option>
            {automations.map(job => (
              <option key={job.id} value={job.id}>{job.name}</option>
            ))}
          </select>
        )}
        <button type="submit" className="ghost-btn" disabled={busy || !form.name.trim()}>
          <Plus size={12} /> {busy ? 'SAVING' : 'ADD RULE'}
        </button>
      </form>

      {events.length > 0 && (
        <div className="alert-events">
          <span className="eyebrow">RECENT ALERTS</span>
          {events.map(item => (
            <div className="alert-event" key={item.id}>
              <span>{new Date(item.created_at).toLocaleString()}</span>
              <b>{item.rule_name}</b>
              <small className="muted">{item.message}</small>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
