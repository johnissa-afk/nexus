import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Clock3, Pencil, Play, RefreshCw, ShieldCheck, Sparkles, Square, Trash2,
  TriangleAlert, Workflow
} from 'lucide-react'

import { apiFetch } from './api'
import CreateAutomationForm from './automations/CreateAutomationForm'
import EditAutomationForm from './automations/EditAutomationForm'
import RunHistory from './automations/RunHistory'
import {
  ACTION_LABELS, ALL_DAYS, defaultRunAt, formatRelative, formatSchedule,
  formatWhen, lastRunTone, POLL_MS, statusOf, toInputValue
} from './automations/shared'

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
        <CreateAutomationForm
          form={form}
          setForm={setForm}
          busy={busy}
          automations={automations}
          editingId={editingId}
          createAutomation={createAutomation}
          applyTemplate={applyTemplate}
          timezone={timezone}
        />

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

            return (
              <article
                key={automation.id}
                className={`automation-card status-${status}`}
              >
                {editingId === automation.id && editForm ? (
                  <EditAutomationForm
                    automation={automation}
                    editForm={editForm}
                    setEditForm={setEditForm}
                    editError={editError}
                    isBusy={isBusy}
                    automations={automations}
                    cancelEdit={cancelEdit}
                    saveEdit={saveEdit}
                    timezone={timezone}
                  />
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

                <RunHistory
                  automation={automation}
                  openRuns={openRuns}
                  runs={runs}
                  busy={busy}
                  toggleRuns={toggleRuns}
                  retryRun={retryRun}
                />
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
