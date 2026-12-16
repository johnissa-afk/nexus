import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Bot, CircleCheck, Download, ScanSearch, Square, Trash2, TriangleAlert
} from 'lucide-react'

import QAComparison from './QAComparison'
import { apiFetch } from './api'

const SEVERITY_CLASS = { high: 'red', medium: 'amber', low: 'cyan', info: 'muted' }
const CATEGORIES = ['all', 'security', 'reliability', 'seo', 'accessibility', 'performance']

async function api(path, options) {
  const response = await apiFetch(path, options)
  const payload = await response.json().catch(() => ({}))

  if (!response.ok) {
    const detail = payload.detail
    throw new Error(typeof detail === 'string' ? detail : 'Request failed.')
  }

  return payload
}

const post = (path, body) =>
  api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {}) })

const when = value => (value ? new Date(value).toLocaleString() : '—')
const scoreClass = score => (score >= 80 ? 'green' : score >= 55 ? 'amber' : 'red')

export default function QAScanner() {
  const [url, setUrl] = useState('')
  const [maxPages, setMaxPages] = useState(15)
  const [external, setExternal] = useState(true)
  const [authorized, setAuthorized] = useState(false)
  const [history, setHistory] = useState([])
  const [scan, setScan] = useState(null)
  const [error, setError] = useState(null)
  const [filter, setFilter] = useState('all')
  const [open, setOpen] = useState(null)
  const [provider, setProvider] = useState('ollama')
  const [summaryNotice, setSummaryNotice] = useState(null)
  const [summarizing, setSummarizing] = useState(false)
  const [baseline, setBaseline] = useState('')
  const [comparison, setComparison] = useState(null)
  const [comparing, setComparing] = useState(false)
  const timer = useRef(null)

  const loadHistory = useCallback(async () => {
    try {
      setHistory((await api('/api/qa/scans')).scans)
    } catch (err) {
      setError(err.message)
    }
  }, [])

  const poll = useCallback(async id => {
    clearTimeout(timer.current)

    try {
      const data = await api(`/api/qa/scans/${id}`)
      setScan(data)

      if (data.status === 'running') {
        timer.current = setTimeout(() => poll(id), 1500)
      } else {
        loadHistory()
      }
    } catch (err) {
      setError(err.message)
    }
  }, [loadHistory])

  useEffect(() => {
    loadHistory()
    return () => clearTimeout(timer.current)
  }, [loadHistory])

  // Reset only when the scan changes; depending on comparison would wipe a newly
  // chosen baseline after its comparison finishes loading.
  useEffect(() => {
    setBaseline('')
    setComparison(scan?.report?.comparison ?? null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scan?.id])

  async function changeBaseline(value) {
    setBaseline(value)
    setError(null)

    if (!value) {
      setComparison(scan?.report?.comparison ?? null)
      return
    }

    setComparing(true)

    try {
      const result = await api(
        `/api/qa/scans/${scan.id}/comparison?previous=${encodeURIComponent(value)}`
      )
      setComparison(result.comparison)
    } catch (err) {
      setError(err.message)
    } finally {
      setComparing(false)
    }
  }

  async function start(event) {
    event.preventDefault()
    setError(null)
    setScan(null)
    setOpen(null)

    try {
      const { scan_id } = await post('/api/qa/scans', {
        url, authorized, max_pages: Number(maxPages), check_external: external
      })
      poll(scan_id)
    } catch (err) {
      setError(err.message)
    }
  }

  async function summarize() {
    setSummarizing(true)
    setError(null)

    try {
      const result = await post(`/api/qa/scans/${scan.id}/ai-summary`, { provider })
      setScan(prev => ({ ...prev, ai_summary: result.summary }))
      setSummaryNotice(result.notice || null)
    } catch (err) {
      setError(err.message)
    } finally {
      setSummarizing(false)
    }
  }

  async function remove(id) {
    try {
      await api(`/api/qa/scans/${id}`, { method: 'DELETE' })
      if (scan?.id === id) setScan(null)
      loadHistory()
    } catch (err) {
      setError(err.message)
    }
  }

  const report = scan?.report
  const running = scan?.status === 'running'
  const findings = report?.findings.filter(item => filter === 'all' || item.category === filter) ?? []

  return (
    <section className="monitor">
      <div className="monitor-head">
        <div>
          <div className="eyebrow"><ScanSearch size={13} /> PASSIVE WEBSITE CHECKS</div>
          <h2>AI QA Scanner</h2>
          <p className="monitor-sub">
            Security headers, links, SEO, accessibility and performance for sites you own or may test
          </p>
        </div>
      </div>

      {error && (
        <div className="health-banner red"><TriangleAlert size={16} /> <b>Error</b> <span>{error}</span></div>
      )}

      <article className="panel">
        <div className="panel-head">
          <div><span className="eyebrow">NEW SCAN</span><h3>Scan a website</h3></div>
          <span className="muted">GET/HEAD ONLY · NO LOGINS · NO FORMS</span>
        </div>

        <form onSubmit={start}>
          <div className="sec-scan-form">
            <input type="text" value={url} onChange={event => setUrl(event.target.value)}
              placeholder="https://example.com" spellCheck="false" />
            <button type="submit" className="ghost-btn" disabled={running || !authorized || !url.trim()}>
              <ScanSearch size={12} /> {running ? ' SCANNING...' : ' SCAN'}
            </button>
          </div>

          <div className="tr-form qa-options">
            <label className="tr-field">
              <span>PAGES TO CRAWL (1-30)</span>
              <input value={maxPages} onChange={event => setMaxPages(event.target.value)} inputMode="numeric" />
            </label>
            <label className="authorize">
              <input type="checkbox" checked={external} onChange={event => setExternal(event.target.checked)} />
              <span><b>Check external links</b><small>Sends up to 20 HEAD requests to other sites.</small></span>
            </label>
          </div>

          <label className="authorize">
            <input type="checkbox" checked={authorized} onChange={event => setAuthorized(event.target.checked)} />
            <span>
              <b>I own this site or am authorized to test it</b>
              <small>
                Requests are rate-limited and identify as NEXUS-QA-Scanner. Link-local and cloud-metadata addresses are refused.
                Localhost and private-network sites are allowed.
              </small>
            </span>
          </label>
        </form>
      </article>

      {running && (
        <div className="health-banner cyan">
          <ScanSearch size={16} />
          <b>{scan.progress?.step ?? 'Scanning'}</b>
          <span>
            {scan.progress?.total ? `${scan.progress.done} of ${scan.progress.total}` : scan.url}
          </span>
          <button type="button" className="ghost-btn" onClick={() => post(`/api/qa/scans/${scan.id}/cancel`)}>
            <Square size={12} /> CANCEL
          </button>
        </div>
      )}

      {scan && !running && scan.status !== 'done' && (
        <div className="health-banner amber">
          <TriangleAlert size={16} /> <b>Scan {scan.status}</b> <span>{scan.error}</span>
        </div>
      )}

      {report && (
        <>
          <div className="monitor-metrics">
            <article className="monitor-metric">
              <span>OVERALL SCORE</span>
              <strong className={scoreClass(report.score)}>{report.score}</strong>
              <small>Grade {report.grade}{comparison ? ` · ${comparison.delta >= 0 ? '+' : ''}${comparison.delta} vs baseline` : ''}</small>
            </article>
            {Object.entries(report.scores).map(([name, value]) => (
              <article className="monitor-metric" key={name}>
                <span>{name.toUpperCase()}</span>
                <strong className={scoreClass(value)}>{value}</strong>
                <small>{report.findings.filter(item => item.category === name).length} finding(s)</small>
              </article>
            ))}
          </div>

          <QAComparison
            scan={scan}
            comparison={comparison}
            baseline={baseline}
            history={history}
            onBaselineChange={changeBaseline}
            onOpenScan={id => { setOpen(null); poll(id) }}
            busy={comparing}
          />

          <article className="panel">
            <div className="panel-head">
              <div>
                <span className="eyebrow">REPORT</span>
                <h3>{report.url}</h3>
              </div>
              <div className="tr-actions">
                <a className="ghost-btn" href={`/api/qa/scans/${scan.id}/report.pdf`}><Download size={12} /> PDF</a>
                <a className="ghost-btn" href={`/api/qa/scans/${scan.id}/report.html`}><Download size={12} /> HTML</a>
                <a className="ghost-btn" href={`/api/qa/scans/${scan.id}/report.md`}><Download size={12} /> MARKDOWN</a>
              </div>
            </div>
            <p className="muted tr-note">
              Scan {report.scan_id} · {when(report.started_at)} · {report.pages.length} pages · {report.requests} requests · {report.duration_s}s ·
              {' '}{report.counts.high} high · {report.counts.medium} medium · {report.counts.low} low
            </p>

            <div className="panel-head" style={{ marginTop: 12 }}>
              <div><span className="eyebrow"><Bot size={11} /> AI SUMMARY</span></div>
              <div className="tr-actions">
                <select className="qa-select" value={provider} onChange={event => setProvider(event.target.value)}>
                  <option value="ollama">Ollama (local)</option>
                  <option value="openai">OpenAI</option>
                  <option value="gemini">Gemini</option>
                </select>
                <button type="button" className="ghost-btn" onClick={summarize} disabled={summarizing}>
                  {summarizing ? 'WRITING...' : scan.ai_summary ? 'REGENERATE' : 'GENERATE'}
                </button>
              </div>
            </div>
            {summaryNotice && <small className="msg-notice">{summaryNotice}</small>}
            {scan.ai_summary
              ? <pre className="qa-summary">{scan.ai_summary}</pre>
              : <div className="sec-empty">Optional. Sends finding titles (not page contents) to the provider you choose; Ollama stays on this PC.</div>}
          </article>

          <article className="panel">
            <div className="panel-head">
              <div><span className="eyebrow">FINDINGS</span><h3>{findings.length} shown</h3></div>
              <div className="sec-tabs">
                {CATEGORIES.map(name => (
                  <button key={name} type="button" className={filter === name ? 'selected' : ''} onClick={() => setFilter(name)}>
                    {name.toUpperCase()}
                  </button>
                ))}
              </div>
            </div>

            {findings.length === 0 ? (
              <div className="sec-empty"><CircleCheck size={12} /> Nothing found in this category.</div>
            ) : (
              <ul className="alert-list">
                {findings.map(item => (
                  <li key={item.id} className={`sec-finding ${SEVERITY_CLASS[item.severity]} qa-finding`}>
                    <span className={`sev-badge ${SEVERITY_CLASS[item.severity]}`}>{item.severity.toUpperCase()}</span>
                    <div className="sec-finding-text">
                      <b>{item.title}</b>
                      <small>{item.category} · {item.count} item(s)</small>
                      {open === item.id && (
                        <div className="qa-detail">
                          <p><b>Fix:</b> {item.fix}</p>
                          {item.details.map(text => <p key={text} className="muted">{text}</p>)}
                          {item.pages.map(page => <p key={page} className="muted">{page}</p>)}
                        </div>
                      )}
                    </div>
                    <button type="button" className="ghost-btn" onClick={() => setOpen(open === item.id ? null : item.id)}>
                      {open === item.id ? 'HIDE' : 'FIX'}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </article>

          <article className="panel">
            <div className="panel-head"><div><span className="eyebrow">CRAWLED</span><h3>Pages</h3></div></div>
            <div className="proc-table">
              <div className="sec-grid proc-head" style={{ gridTemplateColumns: '3fr 1.5fr .6fr .7fr .7fr' }}>
                <span>PAGE</span><span>TITLE</span><span>STATUS</span><span>TTFB</span><span>SIZE</span>
              </div>
              {report.pages.map(page => (
                <div className="sec-grid proc-row" style={{ gridTemplateColumns: '3fr 1.5fr .6fr .7fr .7fr' }} key={page.url}>
                  <span title={page.url}>{page.url.replace(/^https?:\/\//, '')}</span>
                  <span>{page.title || '—'}</span>
                  <span className={page.status < 400 ? 'green' : 'red'}>{page.status}</span>
                  <span>{page.ttfb_ms} ms</span>
                  <span>{Math.round(page.size / 1024)} KB</span>
                </div>
              ))}
            </div>
            {report.notes.map(note => <p key={note} className="muted tr-note">{note}</p>)}
          </article>
        </>
      )}

      <article className="panel">
        <div className="panel-head">
          <div><span className="eyebrow">HISTORY</span><h3>Previous scans</h3></div>
          <span className="muted">{history.length}</span>
        </div>

        {history.length === 0 ? <div className="sec-empty">No scans yet.</div> : (
          <div className="sec-rows">
            {history.map(item => (
              <div className="sec-row" key={item.id}>
                <button type="button" className="link-btn" onClick={() => { setOpen(null); poll(item.id) }}>
                  {item.url} <small className="muted">· {when(item.started_at)}</small>
                </button>
                <span className="qa-history-right">
                  <b className={item.score == null ? 'muted' : scoreClass(item.score)}>{item.score ?? item.status.toUpperCase()}</b>
                  <button type="button" className="link-btn" onClick={() => remove(item.id)} title="Delete"><Trash2 size={12} /></button>
                </span>
              </div>
            ))}
          </div>
        )}
      </article>

      <div className="monitor-foot">
        <ScanSearch size={13} />
        Passive checks only · each report is built solely from its own scan · sites you own or are authorized to test
      </div>
    </section>
  )
}
