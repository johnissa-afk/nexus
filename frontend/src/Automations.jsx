import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Activity, CircleCheck, Clock3, FileText, Pencil, Play, Plus, RefreshCw,
  ShieldCheck, Sparkles, Square, Trash2, TriangleAlert, Workflow
} from 'lucide-react'

import { apiFetch } from './api'

const POLL_MS = 15000

const ACTION_LABELS = {
  monitor_report: 'System report',
  chat: 'AI prompt',
  security_scan: 'Security scan',
  qa_scan: 'QA scan',
  backup: 'Local backup',
  backup_verify: 'Backup verify',
  trading_digest: 'Trading digest'
}

const ACTION_OPTIONS = [
  { value: 'monitor_report', label: 'System report · local telemetry' },
  { value: 'chat', label: 'AI prompt · ask JARVIS' },
  { value: 'security_scan', label: 'Security scan · devices & ports' },
  { value: 'qa_scan', label: 'QA scan · authorized website' },
  { value: 'backup', label: 'Local backup · database snapshot' },
  { value: 'backup_verify', label: 'Backup verify · integrity + test restore' },
  { value: 'trading_digest', label: 'Trading digest · account summary' }
]

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]

// Templates only prefill the form. The user still reviews, authorizes, and
// saves, so nothing runs without explicit approval.
const TEMPLATES = [
  {
    key: 'daily-backup',
    name: 'Daily backup',
    description: 'Snapshot the database every night and prune old copies.',
    patch: {
      name: 'Daily backup',
      action: 'backup',
      schedule_type: 'time',
      time_of_day: '02:00',
      days_of_week: ALL_DAYS,
      prompt: '',
      target: ''
    }
  },
  {
    key: 'weekly-verify',
    name: 'Weekly backup verify',
    description: 'Verify the newest backup with a test restore each Sunday.',
    patch: {
      name: 'Weekly backup verify',
      action: 'backup_verify',
      schedule_type: 'time',
      time_of_day: '03:00',
      days_of_week: [6],
      prompt: '',
      target: ''
    }
  },
  {
    key: 'daily-security',
    name: 'Daily security scan',
    description: 'Scan ports, devices, and posture every morning and alert on changes.',
    patch: {
      name: 'Daily security scan',
      action: 'security_scan',
      schedule_type: 'time',
      time_of_day: '07:00',
      days_of_week: ALL_DAYS,
      prompt: '',
      target: ''
    }
  },
  {
    key: 'daily-report',
    name: 'Daily system report',
    description: 'Capture CPU, memory, disk, and network health every morning.',
    patch: {
      name: 'Daily system report',
      action: 'monitor_report',
      schedule_type: 'time',
      time_of_day: '08:00',
      days_of_week: ALL_DAYS,
      prompt: '',
      target: ''
    }
  },
  {
    key: 'disk-review',
    name: 'Disk cleanup review',
    description: 'Weekly disk and startup report so you can decide what to clean up.',
    patch: {
      name: 'Disk cleanup review',
      action: 'monitor_report',
      schedule_type: 'time',
      time_of_day: '09:00',
      days_of_week: [0],
      prompt: '',
      target: ''
    }
  }
]

const INTERVALS = [
  { label: '15 min', value: 15 },
  { label: '1 hour', value: 60 },
  { label: '6 hours', value: 360 },
  { label: '1 day', value: 1440 }
]

const CRON_PRESETS = [
  { label: 'Monthly · 1st at 09:00', value: '0 9 1 * *' },
  { label: 'Weekly · Mon 09:00', value: '0 9 * * 1' },
  { label: 'Weekdays · 08:30', value: '30 8 * * 1-5' },
  { label: 'Every 15 min', value: '*/15 * * * *' }
]

function parseDate(value) {
  if (!value) return null

  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

function formatWhen(value) {
  const date = parseDate(value)

  if (!date) return '—'

  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit'
  })
}

function runDuration(run) {
  const start = parseDate(run.started_at)
  const end = parseDate(run.finished_at)

  if (!start || !end) return ''

  const ms = end.getTime() - start.getTime()

  if (!Number.isFinite(ms) || ms < 0) return ''
  if (ms < 1000) return `${ms} ms`

  return `${(ms / 1000).toFixed(1)} s`
}

function formatRelative(value) {
  const date = parseDate(value)

  if (!date) return '—'

  const seconds = Math.round((date.getTime() - Date.now()) / 1000)
  const past = seconds < 0
  const abs = Math.abs(seconds)

  let text

  if (abs < 60) text = `${abs}s`
  else if (abs < 3600) text = `${Math.round(abs / 60)}m`
  else if (abs < 86400) text = `${Math.round(abs / 3600)}h`
  else text = `${Math.round(abs / 86400)}d`

  return past ? `${text} ago` : `in ${text}`
}

function formatInterval(minutes) {
  if (minutes % 1440 === 0) return `${minutes / 1440}d`
  if (minutes % 60 === 0) return `${minutes / 60}h`
  return `${minutes}m`
}

function toInputValue(date) {
  const pad = value => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function defaultRunAt() {
  const date = new Date()
  date.setDate(date.getDate() + 1)
  date.setHours(9, 0, 0, 0)
  return toInputValue(date)
}

function formatSchedule(automation) {
  if (automation.schedule_type === 'once') {
    const when = parseDate(automation.run_at)
    const label = when
      ? when.toLocaleString(undefined, {
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
      })
      : 'no time set'

    return `once on ${label}`
  }

  if (automation.schedule_type === 'cron') {
    return `cron ${automation.cron_expression || ''}`.trim()
  }

  if (automation.schedule_type !== 'time') {
    return `every ${formatInterval(automation.interval_minutes)}`
  }

  const days = (automation.days_of_week || '0,1,2,3,4,5,6').split(',').map(Number)
  const label = days.length === 7 ? 'daily'
    : days.join() === '0,1,2,3,4' ? 'Mon–Fri'
      : days.map(day => WEEKDAYS[day]).join(', ')

  return `${label} at ${automation.time_of_day}`
}

function statusOf(automation) {
  if (!automation.authorized) return 'draft'

  if (automation.retry_at) return 'active'

  if (
    automation.schedule_type === 'once' &&
    !automation.enabled &&
    automation.last_status === 'success'
  ) {
    const runAt = parseDate(automation.run_at)

    if (!runAt || runAt.getTime() <= Date.now()) {
      return 'done'
    }
  }

  return automation.enabled ? 'active' : 'paused'
}

function lastRunTone(status) {
  if (status === 'success') return 'green'
  if (status === 'error') return 'red'
  if (status === 'running' || status === 'skipped') return 'amber'
  return 'muted'
}

export default function Automations() {
  const [automations, setAutomations] = useState([])
  const [stats, setStats] = useState(null)
  const [engineEnabled, setEngineEnabled] = useState(true)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(null)
  const [actionError, setActionError] = useState(null)
  const [busy, setBusy] = useState({})
  const [openRuns, setOpenRuns] = useState({})
  const [runs, setRuns] = useState({})
  const [editingId, setEditingId] = useState(null)
  const [editForm, setEditForm] = useState(null)
  const [editError, setEditError] = useState(null)
  const [form, setForm] = useState({
    name: '',
    action: 'monitor_report',
    provider: 'ollama',
    prompt: '',
    target: '',
    interval_minutes: 60,
    schedule_type: 'interval',
    time_of_day: '08:00',
    days_of_week: ALL_DAYS,
    run_at: defaultRunAt(),
    cron_expression: '0 9 1 * *',
    authorized: false,
    then_automation_id: '',
    max_retries: 0,
    notify_recovery: true
  })
  const [timezone, setTimezone] = useState('')
  const inFlight = useRef(false)

  const load = useCallback(async () => {
    if (inFlight.current) return

    inFlight.current = true

    try {
      const response = await apiFetch('/api/automations')
      const payload = await response.json()

      if (!response.ok) {
        throw new Error(payload.detail || 'Could not load automations.')
      }

      setAutomations(payload.automations)
      setStats(payload.stats)
      setEngineEnabled(payload.engine_enabled)
      setTimezone(payload.timezone || '')
      setLoadError(null)
    } catch (err) {
      setLoadError(err.message)
    } finally {
      setLoading(false)
      inFlight.current = false
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  useEffect(() => {
    const timer = setInterval(() => load({ quiet: true }), POLL_MS)
    return () => clearInterval(timer)
  }, [load])

  const setBusyFor = (id, value) => {
    setBusy(prev => ({ ...prev, [id]: value }))
  }

  const createAutomation = async event => {
    event.preventDefault()

    const name = form.name.trim()
    const prompt = form.prompt.trim()

    if (!name) {
      setActionError('Give the automation a name.')
      return
    }

    if (form.action === 'chat' && !prompt) {
      setActionError('A chat automation needs a prompt.')
      return
    }

    if (form.action === 'qa_scan' && !form.target.trim()) {
      setActionError('A QA scan automation needs a target URL.')
      return
    }

    if (form.schedule_type === 'time' && !form.time_of_day) {
      setActionError('Pick a time of day.')
      return
    }

    if (form.schedule_type === 'time' && form.days_of_week.length === 0) {
      setActionError('Pick at least one weekday.')
      return
    }

    if (form.schedule_type === 'once' && !form.run_at) {
      setActionError('Pick the date and time for the one-off run.')
      return
    }

    if (form.schedule_type === 'cron' && !form.cron_expression.trim()) {
      setActionError('Enter a cron expression.')
      return
    }

    setActionError(null)
    setBusyFor('create', true)

    try {
      const response = await apiFetch('/api/automations', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name,
          action: form.action,
          prompt: form.action === 'chat' ? prompt : '',
          target: form.action === 'qa_scan' ? form.target.trim() : '',
          provider: form.provider,
          interval_minutes: Number(form.interval_minutes) || 60,
          schedule_type: form.schedule_type,
          time_of_day: form.schedule_type === 'time' ? form.time_of_day : null,
          days_of_week: form.days_of_week,
          run_at: form.schedule_type === 'once' ? form.run_at : null,
          cron_expression: form.schedule_type === 'cron'
            ? form.cron_expression.trim()
            : null,
          authorized: form.authorized,
          enabled: form.authorized,
          then_automation_id: form.then_automation_id || null,
          max_retries: Number(form.max_retries) || 0,
          notify_recovery: form.notify_recovery
        })
      })
      const payload = await response.json()

      if (!response.ok) {
        throw new Error(payload.detail || 'Could not create the automation.')
      }

      setForm({
        name: '',
        action: 'monitor_report',
        provider: 'ollama',
        prompt: '',
        target: '',
        interval_minutes: 60,
        schedule_type: 'interval',
        time_of_day: '08:00',
        days_of_week: ALL_DAYS,
        run_at: defaultRunAt(),
        cron_expression: '0 9 1 * *',
        authorized: false,
        then_automation_id: '',
        max_retries: 0,
        notify_recovery: true
      })
      await load({ quiet: true })
    } catch (err) {
      setActionError(err.message)
    } finally {
      setBusyFor('create', false)
    }
  }

  const applyTemplate = template => {
    setActionError(null)
    setForm(current => ({ ...current, ...template.patch }))
  }

  const patchAutomation = async (id, changes) => {
    setActionError(null)
    setBusyFor(id, true)

    try {
      const response = await apiFetch(`/api/automations/${id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(changes)
      })
      const payload = await response.json()

      if (!response.ok) {
        throw new Error(payload.detail || 'Could not update the automation.')
      }

      await load({ quiet: true })
    } catch (err) {
      setActionError(err.message)
    } finally {
      setBusyFor(id, false)
    }
  }

  const deleteAutomation = async id => {
    setActionError(null)
    setBusyFor(id, true)

    try {
      const response = await apiFetch(`/api/automations/${id}`, {
        method: 'DELETE'
      })

      if (!response.ok) {
        const payload = await response.json().catch(() => ({}))
        throw new Error(payload.detail || 'Could not delete the automation.')
      }

      await load({ quiet: true })
    } catch (err) {
      setActionError(err.message)
    } finally {
      setBusyFor(id, false)
    }
  }

  const runNow = async id => {
    setActionError(null)
    setBusyFor(id, true)

    try {
      const response = await apiFetch(`/api/automations/${id}/run`, {
        method: 'POST'
      })
      const payload = await response.json()

      if (!response.ok) {
        throw new Error(payload.detail || 'The automation could not run.')
      }

      await load({ quiet: true })

      if (openRuns[id]) {
        await loadRuns(id)
      }
    } catch (err) {
      setActionError(err.message)
    } finally {
      setBusyFor(id, false)
    }
  }

  const loadRuns = async id => {
    try {
      const response = await apiFetch(`/api/automations/${id}/runs?limit=10`)
      const payload = await response.json()

      if (!response.ok) {
        throw new Error(payload.detail || 'Could not load run history.')
      }

      setRuns(prev => ({ ...prev, [id]: payload.runs }))
    } catch (err) {
      setActionError(err.message)
    }
  }

  const toggleRuns = async id => {
    const next = !openRuns[id]
    setOpenRuns(prev => ({ ...prev, [id]: next }))

    if (next) {
      await loadRuns(id)
    }
  }

  const retryRun = async (automation, run) => {
    setActionError(null)
    setBusyFor(`retry-${run.id}`, true)

    try {
      const response = await apiFetch(
        `/api/automations/${automation.id}/runs/${run.id}/retry`,
        { method: 'POST' }
      )
      const payload = await response.json()

      if (!response.ok) {
        throw new Error(payload.detail || 'The run could not be retried.')
      }

      await load({ quiet: true })
      await loadRuns(automation.id)
    } catch (err) {
      setActionError(err.message)
    } finally {
      setBusyFor(`retry-${run.id}`, false)
    }
  }

  const startEdit = automation => {
    setActionError(null)
    setEditError(null)
    setEditingId(automation.id)
    setEditForm({
      name: automation.name,
      action: automation.action,
      provider: automation.provider,
      prompt: automation.prompt || '',
      target: automation.target || '',
      interval_minutes: automation.interval_minutes,
      schedule_type: automation.schedule_type,
      time_of_day: automation.time_of_day || '08:00',
      days_of_week: (automation.days_of_week || '0,1,2,3,4,5,6')
        .split(',')
        .map(Number),
      run_at: automation.run_at
        ? toInputValue(new Date(automation.run_at))
        : defaultRunAt(),
      cron_expression: automation.cron_expression || '0 9 1 * *',
      authorized: automation.authorized,
      then_automation_id: automation.then_automation_id || '',
      max_retries: automation.max_retries ?? 0,
      notify_recovery: automation.notify_recovery !== false
    })
  }

  const cancelEdit = () => {
    setEditingId(null)
    setEditForm(null)
    setEditError(null)
  }

  const saveEdit = async (event, automation) => {
    event.preventDefault()

    const name = editForm.name.trim()
    const prompt = editForm.prompt.trim()

    if (!name) {
      setEditError('Give the automation a name.')
      return
    }

    if (editForm.action === 'chat' && !prompt) {
      setEditError('A chat automation needs a prompt.')
      return
    }

    if (editForm.action === 'qa_scan' && !editForm.target.trim()) {
      setEditError('A QA scan automation needs a target URL.')
      return
    }

    if (editForm.schedule_type === 'time' && !editForm.time_of_day) {
      setEditError('Pick a time of day.')
      return
    }

    if (editForm.schedule_type === 'time' && editForm.days_of_week.length === 0) {
      setEditError('Pick at least one weekday.')
      return
    }

    if (editForm.schedule_type === 'once' && !editForm.run_at) {
      setEditError('Pick the date and time for the one-off run.')
      return
    }

    if (editForm.schedule_type === 'cron' && !editForm.cron_expression.trim()) {
      setEditError('Enter a cron expression.')
      return
    }

    setEditError(null)
    setBusyFor(automation.id, true)

    try {
      const response = await apiFetch(`/api/automations/${automation.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name,
          action: editForm.action,
          prompt: editForm.action === 'chat' ? prompt : '',
          target: editForm.action === 'qa_scan' ? editForm.target.trim() : '',
          provider: editForm.provider,
          interval_minutes: Number(editForm.interval_minutes) || 60,
          schedule_type: editForm.schedule_type,
          time_of_day: editForm.schedule_type === 'time' ? editForm.time_of_day : null,
          days_of_week: editForm.days_of_week,
          run_at: editForm.schedule_type === 'once' ? editForm.run_at : null,
          cron_expression: editForm.schedule_type === 'cron'
            ? editForm.cron_expression.trim()
            : null,
          authorized: editForm.authorized,
          enabled: editForm.authorized && automation.enabled,
          then_automation_id: editForm.then_automation_id || '',
          max_retries: Number(editForm.max_retries) || 0,
          notify_recovery: editForm.notify_recovery
        })
      })
      const payload = await response.json()

      if (!response.ok) {
        throw new Error(payload.detail || 'Could not save the automation.')
      }

      cancelEdit()
      await load({ quiet: true })
    } catch (err) {
      setEditError(err.message)
    } finally {
      setBusyFor(automation.id, false)
    }
  }

  const activeCount = automations.filter(item => item.enabled).length

  return (
    <section className="automation">
      <div className="monitor-head">
        <div>
          <div className="eyebrow">
            <Workflow size={13} /> AUTHORIZED SCHEDULING
          </div>
          <h2>Automation</h2>
          <p className="monitor-sub">
            {automations.length} configured · {activeCount} running ·{' '}
            every job needs explicit authorization
          </p>
        </div>

        <div className="monitor-controls">
          <span className={`engine-pill ${engineEnabled ? 'green' : 'red'}`}>
            ENGINE {engineEnabled ? 'ON' : 'OFF'}
          </span>
          <button type="button" className="ghost-btn" onClick={() => load()}>
            <RefreshCw size={12} /> REFRESH
          </button>
        </div>
      </div>

      {!engineEnabled && (
        <div className="health-banner amber">
          <TriangleAlert size={16} />
          <b>Scheduler disabled</b>
          <span>
            AUTOMATIONS_ENABLED is off in the backend environment. Jobs are
            saved but will not run until it is turned back on.
          </span>
        </div>
      )}

      {actionError && (
        <div className="health-banner red">
          <TriangleAlert size={16} />
          <b>Action blocked</b>
          <span>{actionError}</span>
        </div>
      )}

      <div className="automation-layout">
        <form className="automation-form" onSubmit={createAutomation}>
          <div className="automation-form-head">
            <div>
              <span className="eyebrow">NEW AUTOMATION</span>
              <h3><Plus size={15} /> Schedule a task</h3>
            </div>
          </div>

          <label>TEMPLATES</label>
          <div className="automation-templates">
            {TEMPLATES.map(template => (
              <button
                key={template.key}
                type="button"
                className="template-chip"
                title={template.description}
                onClick={() => applyTemplate(template)}
              >
                {template.name}
              </button>
            ))}
          </div>
          <p className="muted">
            Templates only fill in the form. Review it, authorize it, then save.
          </p>

          <label htmlFor="automation-name">NAME</label>
          <input
            id="automation-name"
            type="text"
            value={form.name}
            maxLength={80}
            placeholder="Morning system report"
            onChange={event =>
              setForm(prev => ({ ...prev, name: event.target.value }))}
          />

          <label htmlFor="automation-action">ACTION</label>
          <select
            id="automation-action"
            value={form.action}
            onChange={event =>
              setForm(prev => ({ ...prev, action: event.target.value }))}
          >
            {ACTION_OPTIONS.map(option => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>

          {form.action === 'chat' && (
            <>
              <label htmlFor="automation-provider">AI ENGINE</label>
              <select
                id="automation-provider"
                value={form.provider}
                onChange={event =>
                  setForm(prev => ({ ...prev, provider: event.target.value }))}
              >
                <option value="ollama">Ollama · Local</option>
                <option value="gemini">Gemini · Cloud</option>
                <option value="openai">OpenAI · Cloud</option>
              </select>

              <label htmlFor="automation-prompt">PROMPT</label>
              <textarea
                id="automation-prompt"
                rows={3}
                maxLength={4000}
                value={form.prompt}
                placeholder="Summarize the local system state in two sentences."
                onChange={event =>
                  setForm(prev => ({ ...prev, prompt: event.target.value }))}
              />
            </>
          )}

          {form.action === 'qa_scan' && (
            <>
              <label htmlFor="automation-target">TARGET URL</label>
              <input
                id="automation-target"
                type="text"
                maxLength={500}
                value={form.target}
                placeholder="https://your-site.example"
                onChange={event =>
                  setForm(prev => ({ ...prev, target: event.target.value }))}
              />
              <p className="muted">
                Only scan a site you own or are authorized to test. QA scans
                stay passive and never attack the target.
              </p>
            </>
          )}

          <label>SCHEDULE</label>
          <div className="interval-presets">
            <button
              type="button"
              className={form.schedule_type === 'interval' ? 'preset active' : 'preset'}
              onClick={() => setForm(prev => ({ ...prev, schedule_type: 'interval' }))}
            >
              Every N minutes
            </button>
            <button
              type="button"
              className={form.schedule_type === 'time' ? 'preset active' : 'preset'}
              onClick={() => setForm(prev => ({ ...prev, schedule_type: 'time' }))}
            >
              At a set time
            </button>
            <button
              type="button"
              className={form.schedule_type === 'once' ? 'preset active' : 'preset'}
              onClick={() => setForm(prev => ({ ...prev, schedule_type: 'once' }))}
            >
              Once at a date &amp; time
            </button>
            <button
              type="button"
              className={form.schedule_type === 'cron' ? 'preset active' : 'preset'}
              onClick={() => setForm(prev => ({ ...prev, schedule_type: 'cron' }))}
            >
              Cron expression
            </button>
          </div>

          {form.schedule_type === 'interval' ? (
            <>
              <div className="interval-row">
                <input
                  id="automation-interval"
                  type="number"
                  min="1"
                  max="10080"
                  value={form.interval_minutes}
                  onChange={event =>
                    setForm(prev => ({
                      ...prev,
                      interval_minutes: event.target.value
                    }))}
                />
                <span className="muted">minutes</span>
              </div>
              <div className="interval-presets">
                {INTERVALS.map(preset => (
                  <button
                    key={preset.value}
                    type="button"
                    className={
                      Number(form.interval_minutes) === preset.value
                        ? 'preset active'
                        : 'preset'
                    }
                    onClick={() =>
                      setForm(prev => ({
                        ...prev,
                        interval_minutes: preset.value
                      }))}
                  >
                    {preset.label}
                  </button>
                ))}
              </div>
            </>
          ) : form.schedule_type === 'time' ? (
            <>
              <div className="interval-row">
                <input
                  id="automation-time"
                  type="time"
                  value={form.time_of_day}
                  onChange={event =>
                    setForm(prev => ({ ...prev, time_of_day: event.target.value }))}
                />
                <span className="muted">{timezone ? `${timezone} (this PC's clock)` : "this PC's clock"}</span>
              </div>
              <div className="interval-presets">
                {WEEKDAYS.map((label, day) => (
                  <button
                    key={label}
                    type="button"
                    className={form.days_of_week.includes(day) ? 'preset active' : 'preset'}
                    onClick={() =>
                      setForm(prev => ({
                        ...prev,
                        days_of_week: prev.days_of_week.includes(day)
                          ? prev.days_of_week.filter(item => item !== day)
                          : [...prev.days_of_week, day].sort()
                      }))}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <p className="muted">
                Runs within 15 minutes of the set time still fire; if NEXUS was off longer than that, the run is skipped and logged instead of running late.
              </p>
            </>
          ) : form.schedule_type === 'cron' ? (
            <>
              <div className="interval-row">
                <input
                  id="automation-cron"
                  aria-label="CRON EXPRESSION"
                  type="text"
                  spellCheck="false"
                  placeholder="0 9 1 * *"
                  value={form.cron_expression}
                  onChange={event =>
                    setForm(prev => ({
                      ...prev,
                      cron_expression: event.target.value
                    }))}
                />
                <span className="muted">
                  {timezone ? `${timezone} (this PC's clock)` : "this PC's clock"}
                </span>
              </div>
              <div className="interval-presets">
                {CRON_PRESETS.map(preset => (
                  <button
                    key={preset.value}
                    type="button"
                    className={
                      form.cron_expression.trim() === preset.value
                        ? 'preset active'
                        : 'preset'
                    }
                    onClick={() =>
                      setForm(prev => ({
                        ...prev,
                        cron_expression: preset.value
                      }))}
                  >
                    {preset.label}
                  </button>
                ))}
              </div>
              <p className="muted">
                Five fields: minute hour day-of-month month weekday
                (weekday 0 or 7 is Sunday; <code>*</code> means any). Local time;
                runs missed by more than 15 minutes are skipped and logged.
              </p>
            </>
          ) : (
            <>
              <div className="interval-row">
                <input
                  id="automation-run-at"
                  type="datetime-local"
                  value={form.run_at}
                  min={toInputValue(new Date())}
                  onChange={event =>
                    setForm(prev => ({ ...prev, run_at: event.target.value }))}
                />
                <span className="muted">
                  {timezone ? `${timezone} (this PC's clock)` : "this PC's clock"}
                </span>
              </div>
              <p className="muted">
                Fires once at this local time, then pauses itself. If NEXUS was
                off for more than 15 minutes past the time, the job is skipped
                and paused instead of running late.
              </p>
            </>
          )}

          <label htmlFor="automation-chain">AFTER SUCCESS, RUN (OPTIONAL)</label>
          <select
            id="automation-chain"
            value={form.then_automation_id}
            onChange={event =>
              setForm(prev => ({ ...prev, then_automation_id: event.target.value }))}
          >
            <option value="">Nothing — stop after this job</option>
            {automations
              .filter(item => item.id !== editingId)
              .map(item => (
                <option key={item.id} value={item.id}>
                  {item.name}
                  {item.authorized ? '' : ' (draft)'}
                </option>
              ))}
          </select>
          <p className="muted">
            Chaining only runs the next job when this one succeeds. Each chained
            job must already be authorized, and loops are rejected.
          </p>

          <label htmlFor="automation-max-retries">ON FAILURE, RETRY</label>
          <select
            id="automation-max-retries"
            value={form.max_retries}
            onChange={event =>
              setForm(prev => ({ ...prev, max_retries: event.target.value }))}
          >
            <option value={0}>No automatic retries</option>
            <option value={1}>1 retry — after 1 minute</option>
            <option value={2}>2 retries — after 1 min, then 5 min</option>
            <option value={3}>3 retries — after 1 min, 5 min, then 15 min</option>
          </select>
          <p className="muted">
            Automatic retries apply only to failed runs, never skipped or
            interrupted ones. After the last retry fails, NEXUS notifies you
            through the enabled notification channels.
          </p>

          <label className="authorize">
            <input
              type="checkbox"
              checked={form.notify_recovery}
              onChange={event =>
                setForm(prev => ({
                  ...prev,
                  notify_recovery: event.target.checked
                }))}
            />
            <span>
              <b>Send a recovery notice when a later run succeeds.</b>
              <small>
                Sent once after the final failure has been reported, using your
                notification switches and quiet hours.
              </small>
            </span>
          </label>

          <label className="authorize">
            <input
              type="checkbox"
              checked={form.authorized}
              onChange={event =>
                setForm(prev => ({
                  ...prev,
                  authorized: event.target.checked
                }))}
            />
            <span>
              <b>I authorize this automation.</b>
              <small>
                It may run on its schedule and use the selected AI engine.
                Leave unchecked to save it as a disabled draft.
              </small>
            </span>
          </label>

          <button
            type="submit"
            className="primary-btn"
            disabled={busy.create}
          >
            <ShieldCheck size={14} />
            {busy.create
              ? 'SAVING...'
              : form.authorized ? 'CREATE & ENABLE' : 'SAVE DRAFT'}
          </button>

          <p className="form-note">
            Only allowlisted actions exist: system reports, AI prompts,
            security scans, QA scans, local backups, and trading digests.
            NEXUS cannot run shell commands or change files from here.
          </p>
        </form>

        <div className="automation-list">
          <div className="automation-list-head">
            <span className="eyebrow">SCHEDULED JOBS</span>
            {stats && (
              <span className="muted">
                {stats.enabled} ENABLED · {stats.runs}{' '}
                RUN{stats.runs === 1 ? '' : 'S'} LOGGED
              </span>
            )}
          </div>

          {loading && (
            <div className="monitor-loading">
              <RefreshCw size={16} className="spin" /> Loading automations...
            </div>
          )}

          {loadError && (
            <div className="monitor-loading red">
              <TriangleAlert size={16} /> {loadError}
            </div>
          )}

          {!loading && !loadError && automations.length === 0 && (
            <div className="automation-empty">
              <Sparkles size={18} />
              <p>Nothing scheduled yet.</p>
              <small>
                Create one on the left. Drafts stay disabled until you
                authorize them.
              </small>
            </div>
          )}

          {automations.map(automation => {
            const status = statusOf(automation)
            const isBusy = Boolean(busy[automation.id])
            const runLog = runs[automation.id]

            return (
              <article
                key={automation.id}
                className={`automation-card status-${status}`}
              >
                {editingId === automation.id && editForm ? (
                  <form
                    className="automation-form automation-edit"
                    onSubmit={event => saveEdit(event, automation)}
                  >
                    <div className="automation-form-head">
                      <div>
                        <span className="eyebrow">
                          <Pencil size={11} /> EDIT AUTOMATION
                        </span>
                        <h3>{automation.name}</h3>
                      </div>
                    </div>

                    <label htmlFor={`edit-name-${automation.id}`}>NAME</label>
                    <input
                      id={`edit-name-${automation.id}`}
                      type="text"
                      value={editForm.name}
                      maxLength={80}
                      onChange={event =>
                        setEditForm(prev => ({
                          ...prev,
                          name: event.target.value
                        }))}
                    />

                    <label htmlFor={`edit-action-${automation.id}`}>ACTION</label>
                    <select
                      id={`edit-action-${automation.id}`}
                      value={editForm.action}
                      onChange={event =>
                        setEditForm(prev => ({
                          ...prev,
                          action: event.target.value
                        }))}
                    >
                      {ACTION_OPTIONS.map(option => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </select>

                    {editForm.action === 'chat' && (
                      <>
                        <label htmlFor={`edit-provider-${automation.id}`}>AI ENGINE</label>
                        <select
                          id={`edit-provider-${automation.id}`}
                          value={editForm.provider}
                          onChange={event =>
                            setEditForm(prev => ({
                              ...prev,
                              provider: event.target.value
                            }))}
                        >
                          <option value="ollama">Ollama · Local</option>
                          <option value="gemini">Gemini · Cloud</option>
                          <option value="openai">OpenAI · Cloud</option>
                        </select>

                        <label htmlFor={`edit-prompt-${automation.id}`}>PROMPT</label>
                        <textarea
                          id={`edit-prompt-${automation.id}`}
                          rows={3}
                          maxLength={4000}
                          value={editForm.prompt}
                          onChange={event =>
                            setEditForm(prev => ({
                              ...prev,
                              prompt: event.target.value
                            }))}
                        />
                      </>
                    )}

                    {editForm.action === 'qa_scan' && (
                      <>
                        <label htmlFor={`edit-target-${automation.id}`}>
                          TARGET URL
                        </label>
                        <input
                          id={`edit-target-${automation.id}`}
                          type="text"
                          maxLength={500}
                          value={editForm.target}
                          placeholder="https://your-site.example"
                          onChange={event =>
                            setEditForm(prev => ({
                              ...prev,
                              target: event.target.value
                            }))}
                        />
                        <p className="muted">
                          Only scan a site you own or are authorized to test.
                        </p>
                      </>
                    )}

                    <label>SCHEDULE</label>
                    <div className="interval-presets">
                      <button
                        type="button"
                        className={editForm.schedule_type === 'interval' ? 'preset active' : 'preset'}
                        onClick={() =>
                          setEditForm(prev => ({
                            ...prev,
                            schedule_type: 'interval'
                          }))}
                      >
                        Every N minutes
                      </button>
                      <button
                        type="button"
                        className={editForm.schedule_type === 'time' ? 'preset active' : 'preset'}
                        onClick={() =>
                          setEditForm(prev => ({
                            ...prev,
                            schedule_type: 'time'
                          }))}
                      >
                        At a set time
                      </button>
                      <button
                        type="button"
                        className={editForm.schedule_type === 'once' ? 'preset active' : 'preset'}
                        onClick={() =>
                          setEditForm(prev => ({
                            ...prev,
                            schedule_type: 'once'
                          }))}
                      >
                        Once at a date &amp; time
                      </button>
                      <button
                        type="button"
                        className={editForm.schedule_type === 'cron' ? 'preset active' : 'preset'}
                        onClick={() =>
                          setEditForm(prev => ({
                            ...prev,
                            schedule_type: 'cron'
                          }))}
                      >
                        Cron expression
                      </button>
                    </div>

                    {editForm.schedule_type === 'interval' ? (
                      <div className="interval-row">
                        <input
                          type="number"
                          min="1"
                          max="10080"
                          value={editForm.interval_minutes}
                          onChange={event =>
                            setEditForm(prev => ({
                              ...prev,
                              interval_minutes: event.target.value
                            }))}
                        />
                        <span className="muted">minutes</span>
                      </div>
                    ) : editForm.schedule_type === 'time' ? (
                      <>
                        <div className="interval-row">
                          <input
                            type="time"
                            value={editForm.time_of_day}
                            onChange={event =>
                              setEditForm(prev => ({
                                ...prev,
                                time_of_day: event.target.value
                              }))}
                          />
                          <span className="muted">
                            {timezone ? `${timezone} (this PC's clock)` : "this PC's clock"}
                          </span>
                        </div>
                        <div className="interval-presets">
                          {WEEKDAYS.map((label, day) => (
                            <button
                              key={label}
                              type="button"
                              className={editForm.days_of_week.includes(day) ? 'preset active' : 'preset'}
                              onClick={() =>
                                setEditForm(prev => ({
                                  ...prev,
                                  days_of_week: prev.days_of_week.includes(day)
                                    ? prev.days_of_week.filter(item => item !== day)
                                    : [...prev.days_of_week, day].sort()
                                }))}
                            >
                              {label}
                            </button>
                          ))}
                        </div>
                      </>
                    ) : editForm.schedule_type === 'cron' ? (
                      <>
                        <div className="interval-row">
                          <input
                            aria-label="CRON EXPRESSION"
                            type="text"
                            spellCheck="false"
                            placeholder="0 9 1 * *"
                            value={editForm.cron_expression}
                            onChange={event =>
                              setEditForm(prev => ({
                                ...prev,
                                cron_expression: event.target.value
                              }))}
                          />
                          <span className="muted">
                            {timezone ? `${timezone} (this PC's clock)` : "this PC's clock"}
                          </span>
                        </div>
                        <div className="interval-presets">
                          {CRON_PRESETS.map(preset => (
                            <button
                              key={preset.value}
                              type="button"
                              className={
                                editForm.cron_expression.trim() === preset.value
                                  ? 'preset active'
                                  : 'preset'
                              }
                              onClick={() =>
                                setEditForm(prev => ({
                                  ...prev,
                                  cron_expression: preset.value
                                }))}
                            >
                              {preset.label}
                            </button>
                          ))}
                        </div>
                      </>
                    ) : (
                      <div className="interval-row">
                        <input
                          type="datetime-local"
                          value={editForm.run_at}
                          onChange={event =>
                            setEditForm(prev => ({
                              ...prev,
                              run_at: event.target.value
                            }))}
                        />
                        <span className="muted">
                          {timezone ? `${timezone} (this PC's clock)` : "this PC's clock"}
                        </span>
                      </div>
                    )}

                    <label htmlFor="automation-chain-edit">
                      AFTER SUCCESS, RUN (OPTIONAL)
                    </label>
                    <select
                      id="automation-chain-edit"
                      value={editForm.then_automation_id}
                      onChange={event =>
                        setEditForm(prev => ({
                          ...prev,
                          then_automation_id: event.target.value
                        }))}
                    >
                      <option value="">Nothing — stop after this job</option>
                      {automations
                        .filter(item => item.id !== editingId)
                        .map(item => (
                          <option key={item.id} value={item.id}>
                            {item.name}
                            {item.authorized ? '' : ' (draft)'}
                          </option>
                        ))}
                    </select>

                    <label htmlFor={`edit-max-retries-${automation.id}`}>
                      ON FAILURE, RETRY
                    </label>
                    <select
                      id={`edit-max-retries-${automation.id}`}
                      value={editForm.max_retries}
                      onChange={event =>
                        setEditForm(prev => ({
                          ...prev,
                          max_retries: event.target.value
                        }))}
                    >
                      <option value={0}>No automatic retries</option>
                      <option value={1}>1 retry — after 1 minute</option>
                      <option value={2}>2 retries — after 1 min, then 5 min</option>
                      <option value={3}>3 retries — after 1 min, 5 min, then 15 min</option>
                    </select>
                    <p className="muted">
                      Failed runs retry automatically; skipped and interrupted
                      runs do not. The final failure sends a notification.
                    </p>

                    <label className="authorize">
                      <input
                        type="checkbox"
                        checked={editForm.notify_recovery}
                        onChange={event =>
                          setEditForm(prev => ({
                            ...prev,
                            notify_recovery: event.target.checked
                          }))}
                      />
                      <span>
                        <b>Send a recovery notice when a later run succeeds.</b>
                        <small>
                          Sent once after the final failure has been reported.
                        </small>
                      </span>
                    </label>

                    <label className="authorize">
                      <input
                        type="checkbox"
                        checked={editForm.authorized}
                        onChange={event =>
                          setEditForm(prev => ({
                            ...prev,
                            authorized: event.target.checked
                          }))}
                      />
                      <span>
                        <b>I authorize this automation.</b>
                        <small>
                          It may run on its schedule and use the selected AI
                          engine. Unchecking disables it.
                        </small>
                      </span>
                    </label>

                    {editError && (
                      <p className="automation-error red">
                        <TriangleAlert size={12} /> {editError}
                      </p>
                    )}

                    <div className="automation-actions">
                      <button
                        type="submit"
                        className="primary-btn"
                        disabled={isBusy}
                      >
                        <ShieldCheck size={14} />
                        {isBusy ? 'SAVING...' : 'SAVE CHANGES'}
                      </button>
                      <button
                        type="button"
                        className="ghost-btn"
                        onClick={cancelEdit}
                        disabled={isBusy}
                      >
                        CANCEL
                      </button>
                    </div>
                  </form>
                ) : (
                  <>
                <div className="automation-card-top">
                  <div>
                    <h3>{automation.name}</h3>
                    <div className="automation-meta">
                      <span className="tag-action">
                        {ACTION_LABELS[automation.action]}
                      </span>
                      <span className={`tag-state ${status}`}>
                        {status.toUpperCase()}
                      </span>
                      <span className="muted">
                        <Clock3 size={11} /> {formatSchedule(automation)}
                      </span>
                    </div>
                  </div>

                  <div className="automation-actions">
                    {automation.authorized ? (
                      <button
                        type="button"
                        className="ghost-btn"
                        disabled={isBusy || !engineEnabled}
                        onClick={() => runNow(automation.id)}
                      >
                        <Play size={11} /> RUN NOW
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="ghost-btn"
                        disabled={isBusy}
                        onClick={() =>
                          patchAutomation(automation.id, {
                            authorized: true,
                            enabled: true
                          })}
                      >
                        <ShieldCheck size={11} /> AUTHORIZE
                      </button>
                    )}

                    {automation.authorized && status !== 'done'
                      && !(automation.schedule_type === 'once' && automation.retry_at) && (
                      <button
                        type="button"
                        className="ghost-btn"
                        disabled={isBusy}
                        onClick={() =>
                          patchAutomation(automation.id, {
                            enabled: !automation.enabled
                          })}
                      >
                        {automation.enabled
                          ? <><Square size={11} /> PAUSE</>
                          : <><Play size={11} /> ENABLE</>}
                      </button>
                    )}

                    <button
                      type="button"
                      className="ghost-btn"
                      disabled={isBusy}
                      onClick={() => startEdit(automation)}
                    >
                      <Pencil size={11} /> EDIT
                    </button>

                    <button
                      type="button"
                      className="ghost-btn danger"
                      disabled={isBusy}
                      onClick={() => deleteAutomation(automation.id)}
                    >
                      <Trash2 size={11} /> DELETE
                    </button>
                  </div>
                </div>

                <div className="automation-times">
                  <span>
                    NEXT <b>{formatRelative(automation.next_run_at)}</b>
                    {automation.next_run_at && (
                      <small>{formatWhen(automation.next_run_at)}</small>
                    )}
                  </span>
                  <span>
                    LAST <b>{formatRelative(automation.last_run_at)}</b>
                    {automation.last_status && (
                      <small className={lastRunTone(automation.last_status)}>
                        {automation.last_status.toUpperCase()}
                      </small>
                    )}
                  </span>
                  <span>
                    RUNS <b>{automation.run_count ?? 0}</b>
                  </span>
                  {automation.retry_at && (
                    <span>
                      RETRY <b>{formatRelative(automation.retry_at)}</b>
                      <small>attempt {Number(automation.retry_count || 0) + 1}</small>
                    </span>
                  )}
                </div>

                {automation.last_error && (
                  <p className="automation-error red">
                    <TriangleAlert size={12} /> {automation.last_error}
                  </p>
                )}

                {automation.action === 'chat' && automation.prompt && (
                  <p className="automation-prompt">
                    “{automation.prompt}”
                  </p>
                )}

                {automation.action === 'qa_scan' && automation.target && (
                  <p className="automation-prompt">
                    Target: {automation.target}
                  </p>
                )}

                <button
                  type="button"
                  className="history-toggle"
                  onClick={() => toggleRuns(automation.id)}
                >
                  <FileText size={12} />
                  {openRuns[automation.id] ? 'HIDE HISTORY' : 'RUN HISTORY'}
                </button>

                {openRuns[automation.id] && (
                  <div className="run-history">
                    {!runLog && (
                      <span className="muted">Loading runs...</span>
                    )}

                    {runLog && runLog.length === 0 && (
                      <span className="muted">No runs recorded yet.</span>
                    )}

                    {runLog && runLog.length > 0 && runLog.map(run => (
                      <div className="run-row" key={run.id}>
                        <div className="run-row-head">
                          <span className={`run-status ${lastRunTone(run.status)}`}>
                            {run.status === 'success'
                              ? <CircleCheck size={11} />
                              : <Activity size={11} />}
                            {run.status.toUpperCase()}
                          </span>
                          <span className="muted">
                            {run.trigger.replaceAll('_', ' ')}
                            {(run.attempt || 1) > 1 ? ` · attempt ${run.attempt}` : ''}
                            {` · ${formatWhen(run.started_at)}`}
                            {runDuration(run) ? ` · ${runDuration(run)}` : ''}
                          </span>
                          {(run.status === 'error' || run.status === 'skipped') && (
                            <button
                              type="button"
                              className="run-retry"
                              disabled={busy[`retry-${run.id}`]}
                              onClick={() => retryRun(automation, run)}
                            >
                              <RefreshCw size={11} />
                              {busy[`retry-${run.id}`] ? 'RETRYING...' : 'RETRY'}
                            </button>
                          )}
                        </div>
                        {(run.output || run.error) && (
                          <pre className={run.error ? 'red' : undefined}>
                            {(run.error || run.output || '').slice(0, 400)}
                          </pre>
                        )}
                      </div>
                    ))}
                  </div>
                )}
                  </>
                )}
              </article>
            )
          })}
        </div>
      </div>
    </section>
  )
}
