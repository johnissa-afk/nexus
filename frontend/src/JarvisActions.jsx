import { useEffect, useState } from 'react'
import { PlayCircle, RefreshCw } from 'lucide-react'

import { apiFetch } from './api'
import { confirmAndExecute } from './jarvisConfirm'

export default function JarvisActions({ onResult }) {
  const [actions, setActions] = useState([])
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  async function load() {
    try {
      const response = await apiFetch('/api/jarvis/actions')
      const data = await response.json()

      if (!response.ok) throw new Error(data.detail || 'Actions unavailable.')

      setActions(data.actions ?? [])
      setError(null)
    } catch (err) {
      setError(err.message)
    }
  }

  useEffect(() => {
    load()
  }, [])

  async function run(item) {
    setBusy(true)

    try {
      await confirmAndExecute(item, onResult)
      setError(null)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="jarvis-actions">
      <button
        type="button"
        className={open ? 'ghost-btn active' : 'ghost-btn'}
        onClick={() => setOpen(current => !current)}
      >
        <PlayCircle size={13} /> ACTIONS
      </button>

      {open && (
        <div className="jarvis-action-panel">
          <div className="panel-head">
            <span className="eyebrow">ALLOWLISTED · CONFIRMATION REQUIRED</span>
            <button type="button" className="ghost-btn" onClick={load}>
              <RefreshCw size={11} />
            </button>
          </div>
          <div className="jarvis-action-list">
            {actions.map(item => (
              <button
                type="button"
                key={`${item.action}-${item.automation_id || item.title}`}
                className="ghost-btn"
                disabled={busy}
                onClick={() => run(item)}
                title={item.description}
              >
                {item.title}
              </button>
            ))}
          </div>
          {error && <small className="backup-error">{error}</small>}
        </div>
      )}
    </div>
  )
}
