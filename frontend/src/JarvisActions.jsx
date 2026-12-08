import { useEffect, useState } from 'react'
import { PlayCircle, RefreshCw } from 'lucide-react'

import { apiFetch } from './api'

export async function confirmAndExecute(item, onResult) {
  let target = item.target || ''

  if (item.action === 'qa_scan' && !target) {
    target = window.prompt('Enter the http:// or https:// URL you are authorized to test:', '') || ''

    if (!target.trim()) return null
  }

  const previewResponse = await apiFetch('/api/jarvis/actions/preview', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      action: item.action,
      automation_id: item.automation_id || null,
      target: target || null
    })
  })
  const previewData = await previewResponse.json()

  if (!previewResponse.ok) {
    throw new Error(previewData.detail || 'Could not prepare that action.')
  }

  const preview = previewData.preview
  const answer = window.prompt(
    `${preview.title}\n\n${preview.description}\n\n` +
    `Type ${preview.confirm} to confirm.`,
    ''
  )

  if (answer === null) return null

  const response = await apiFetch('/api/jarvis/execute', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      action: preview.action,
      automation_id: preview.automation_id,
      target: preview.target || target || null,
      confirm: answer
    })
  })
  const data = await response.json()

  if (!response.ok) {
    throw new Error(data.detail || 'The action did not run.')
  }

  onResult?.(`JARVIS action completed — ${data.title}\n\n${data.output}`)
  return data
}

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
