import { useCallback, useEffect, useState } from 'react'
import { Save, SlidersHorizontal, TriangleAlert } from 'lucide-react'

import { apiFetch } from './api'

const FIELDS = [
  { key: 'cpu_warn', label: 'CPU warning %' },
  { key: 'cpu_crit', label: 'CPU critical %' },
  { key: 'memory_warn', label: 'Memory warning %' },
  { key: 'memory_crit', label: 'Memory critical %' },
  { key: 'disk_warn', label: 'Disk warning %' },
  { key: 'disk_crit', label: 'Disk critical %' }
]

export default function MonitorThresholds({ onSaved }) {
  const [values, setValues] = useState(null)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)
  const [saving, setSaving] = useState(false)

  const load = useCallback(async () => {
    try {
      const response = await apiFetch('/api/monitor/thresholds')
      const payload = await response.json()

      if (!response.ok) {
        throw new Error(payload.detail || 'Thresholds unavailable.')
      }

      setValues(payload.thresholds)
      setError(null)
    } catch (err) {
      setError(err.message)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const update = (key, value) => {
    setNotice(null)
    setValues(current => ({ ...current, [key]: value }))
  }

  const save = async event => {
    event.preventDefault()
    setSaving(true)
    setError(null)
    setNotice(null)

    try {
      const body = {}
      for (const field of FIELDS) {
        body[field.key] = Number(values[field.key])
      }

      const response = await apiFetch('/api/monitor/thresholds', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
      })
      const payload = await response.json()

      if (!response.ok) {
        throw new Error(payload.detail || 'Could not save thresholds.')
      }

      setValues(payload.thresholds)
      setNotice('Thresholds saved.')
      onSaved?.()
    } catch (err) {
      setError(err.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <article className="panel monitor-thresholds">
      <div className="panel-head">
        <div>
          <span className="eyebrow">
            <SlidersHorizontal size={12} /> ALERT THRESHOLDS
          </span>
          <h3>When this page warns you</h3>
        </div>
        <span className="muted">
          {values ? 'SAVED LOCALLY' : 'LOADING'}
        </span>
      </div>

      <p className="muted">
        Warning must stay below critical for each resource. These limits drive
        the health banner and alerts on this page; the Alert Rules engine can
        additionally notify you or run an authorized automation.
      </p>

      {values && (
        <form className="threshold-form" onSubmit={save}>
          <div className="threshold-grid">
            {FIELDS.map(field => (
              <label key={field.key} htmlFor={`threshold-${field.key}`}>
                {field.label}
                <input
                  id={`threshold-${field.key}`}
                  type="number"
                  min="1"
                  max="100"
                  step="1"
                  value={values[field.key]}
                  onChange={event => update(field.key, event.target.value)}
                />
              </label>
            ))}
          </div>

          <div className="threshold-actions">
            <button type="submit" className="primary-btn" disabled={saving}>
              <Save size={13} />
              {saving ? 'SAVING...' : 'SAVE THRESHOLDS'}
            </button>
            {notice && <small className="green">{notice}</small>}
            {error && (
              <small className="red">
                <TriangleAlert size={11} /> {error}
              </small>
            )}
          </div>
        </form>
      )}

      {!values && error && (
        <p className="monitor-error red">
          <TriangleAlert size={12} /> {error}
        </p>
      )}
    </article>
  )
}
