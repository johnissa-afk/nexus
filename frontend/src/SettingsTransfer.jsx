import { useRef, useState } from 'react'
import { Download, FileJson, Upload } from 'lucide-react'

import { apiFetch } from './api'

const MAX_BYTES = 2_000_000

function readFile(file) {
  if (typeof file.text === 'function') return file.text()

  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || ''))
    reader.onerror = () => reject(new Error('Could not read that file.'))
    reader.readAsText(file)
  })
}

export default function SettingsTransfer() {
  const [exportSecrets, setExportSecrets] = useState(false)
  const [importSecrets, setImportSecrets] = useState(false)
  const [file, setFile] = useState(null)
  const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [result, setResult] = useState(null)
  const inputRef = useRef(null)

  async function pick(event) {
    const chosen = event.target.files?.[0]
    setError(null)
    setResult(null)
    setFile(null)
    setConfirm('')

    if (!chosen) return

    if (chosen.size > MAX_BYTES) {
      setError('That file is larger than 2 MB. Choose a NEXUS settings export.')
      event.target.value = ''
      return
    }

    try {
      const text = await readFile(chosen)
      const data = JSON.parse(text)

      if (data?.format !== 'nexus-settings') {
        throw new Error('That file is not a NEXUS settings export.')
      }

      setFile({ name: chosen.name, settings: data })
    } catch (err) {
      setError(err.message)
      event.target.value = ''
    }
  }

  async function submit(event) {
    event.preventDefault()

    if (!file || confirm.trim().toUpperCase() !== 'IMPORT') return

    setBusy(true)
    setError(null)
    setResult(null)

    try {
      const response = await apiFetch('/api/settings/import', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          settings: file.settings,
          include_secrets: importSecrets,
          confirm: confirm.trim().toUpperCase()
        })
      })
      const data = await response.json().catch(() => ({}))

      if (!response.ok) {
        throw new Error(
          typeof data.detail === 'string' ? data.detail : 'Could not import those settings.'
        )
      }

      setResult(data)
      setConfirm('')
      setFile(null)

      if (inputRef.current) inputRef.current.value = ''
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const ruleCount = file?.settings?.alert_rules?.length ?? 0
  const jobCount = file?.settings?.automations?.length ?? 0
  const fileHasSecrets = Boolean(file?.settings?.includes_secrets)

  return (
    <section className="panel settings-transfer">
      <div className="panel-head">
        <div>
          <span className="eyebrow"><FileJson size={13} /> PORTABILITY</span>
          <h3>Settings export &amp; import</h3>
        </div>
        <span className="muted">NOTIFICATIONS · THRESHOLDS · RULES · AUTOMATIONS</span>
      </div>

      <p className="muted tr-note">
        Move your setup to another PC: notification preferences, monitor thresholds,
        alert rules, and automation definitions in one JSON file. Importing merges
        rather than replaces, never edits an existing automation, and always adds
        automations as unauthorized drafts. Telegram credentials stay out unless you
        tick the box on both sides.
      </p>

      <div className="settings-transfer-grid">
        <div className="settings-block">
          <span className="eyebrow"><Download size={11} /> EXPORT</span>
          <label className="authorize">
            <input
              type="checkbox"
              checked={exportSecrets}
              onChange={event => setExportSecrets(event.target.checked)}
            />
            <span>
              <b>Include Telegram token and chat ID</b>
              <small>The file will contain working credentials. Store it carefully.</small>
            </span>
          </label>
          <a
            className="ghost-btn"
            download
            href={
              exportSecrets
                ? '/api/settings/export?include_secrets=true'
                : '/api/settings/export'
            }
          >
            <Download size={13} /> DOWNLOAD SETTINGS
          </a>
        </div>

        <form className="settings-block" onSubmit={submit}>
          <span className="eyebrow"><Upload size={11} /> IMPORT</span>

          <label className="settings-file">
            <input
              ref={inputRef}
              type="file"
              accept="application/json,.json"
              onChange={pick}
            />
            <span>{file ? file.name : 'Choose a settings JSON file'}</span>
          </label>

          {file && (
            <small className="settings-summary">
              {jobCount} automation{jobCount === 1 ? '' : 's'} · {ruleCount} alert rule
              {ruleCount === 1 ? '' : 's'}
              {fileHasSecrets ? ' · file contains Telegram credentials' : ''}
            </small>
          )}

          {fileHasSecrets && !importSecrets && (
            <small className="muted">
              Credentials in this file will be ignored.
            </small>
          )}

          <label className="authorize">
            <input
              type="checkbox"
              checked={importSecrets}
              onChange={event => setImportSecrets(event.target.checked)}
            />
            <span>
              <b>Apply Telegram credentials from the file</b>
              <small>Only pick this for a file you exported yourself.</small>
            </span>
          </label>

          <label className="settings-confirm">
            <span>TYPE IMPORT TO CONFIRM</span>
            <input
              type="text"
              value={confirm}
              onChange={event => setConfirm(event.target.value)}
              placeholder="IMPORT"
              autoComplete="off"
            />
          </label>

          <button
            type="submit"
            className="primary-btn"
            disabled={busy || !file || confirm.trim().toUpperCase() !== 'IMPORT'}
          >
            {busy ? 'IMPORTING...' : 'IMPORT SETTINGS'}
          </button>
        </form>
      </div>

      {error && <small className="backup-error">{error}</small>}

      {result && (
        <div className="settings-result">
          <small className="backup-ok">
            Imported: {result.automations_created} automation
            {result.automations_created === 1 ? '' : 's'} · {result.rules_created} new rule
            {result.rules_created === 1 ? '' : 's'} · {result.rules_updated} updated ·{' '}
            {result.thresholds_updated ? 'thresholds applied' : 'thresholds unchanged'} ·{' '}
            {result.notifications_updated} notification setting
            {result.notifications_updated === 1 ? '' : 's'}
            {result.secrets_imported ? ' · Telegram credentials applied' : ''}
          </small>
          <small className="muted">
            Imported automations are drafts. Review each one and authorize it before it can run.
          </small>
          {result.warnings?.length > 0 && (
            <ul className="settings-warnings">
              {result.warnings.map((warning, index) => (
                <li key={`${index}-${warning}`}>{warning}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  )
}
