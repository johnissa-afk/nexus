import { ArrowRight, GitCompareArrows } from 'lucide-react'

const SEVERITY_CLASS = { high: 'red', medium: 'amber', low: 'cyan', info: 'muted' }

const when = value => (value ? new Date(value).toLocaleString() : '—')

function entries(items) {
  return (items || []).map(item =>
    typeof item === 'string'
      ? { id: item, title: item, severity: 'info', category: '', count: 0 }
      : item
  )
}

function ChangeList({ title, tone, items, empty }) {
  return (
    <div className={`qa-compare-col ${tone}`}>
      <div className="qa-compare-col-head">
        <span>{title}</span>
        <b>{items.length}</b>
      </div>
      {items.length === 0 ? (
        <small className="muted qa-compare-empty">{empty}</small>
      ) : (
        <ul className="qa-compare-items">
          {items.map(item => (
            <li className="qa-compare-item" key={item.id}>
              <span className={`sev-badge ${SEVERITY_CLASS[item.severity] || 'muted'}`}>
                {(item.severity || 'info').toUpperCase()}
              </span>
              <div>
                <b>{item.title}</b>
                <small>
                  {item.category || 'finding'}
                  {item.count ? ` · ${item.count} item(s)` : ''}
                </small>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

export default function QAComparison({
  scan,
  comparison,
  baseline,
  history,
  onBaselineChange,
  onOpenScan,
  busy
}) {
  const report = scan?.report

  if (!report) return null

  const options = (history || []).filter(
    item => item.status === 'done' && item.url === report.url && item.id !== scan.id
  )
  const newItems = entries(comparison?.new)
  const fixedItems = entries(comparison?.fixed)

  return (
    <article className="panel">
      <div className="panel-head">
        <div>
          <span className="eyebrow"><GitCompareArrows size={11} /> WHAT CHANGED</span>
          <h3>Comparison</h3>
        </div>
        <div className="tr-actions">
          <select
            className="qa-select"
            aria-label="Baseline scan"
            value={baseline}
            onChange={event => onBaselineChange(event.target.value)}
            disabled={busy || options.length === 0}
          >
            <option value="">Previous scan (auto)</option>
            {options.map(item => (
              <option value={item.id} key={item.id}>
                {when(item.started_at)} · score {item.score}
              </option>
            ))}
          </select>
          {comparison?.previous_scan_id && (
            <button
              type="button"
              className="ghost-btn"
              onClick={() => onOpenScan(comparison.previous_scan_id)}
              disabled={busy}
            >
              OPEN BASELINE
            </button>
          )}
        </div>
      </div>

      {!comparison ? (
        <div className="sec-empty">
          No earlier completed scan of this site yet, so there is nothing to compare.
        </div>
      ) : (
        <>
          <div className="qa-compare-summary">
            <span>
              Compared with <b>{when(comparison.previous_started_at)}</b>
            </span>
            <span className="qa-compare-scores">
              <b>{comparison.previous_score ?? '—'}</b>
              <ArrowRight size={12} />
              <b>{comparison.current_score ?? report.score}</b>
            </span>
            <b className={comparison.delta >= 0 ? 'green' : 'red'}>
              {comparison.delta >= 0 ? '+' : ''}
              {comparison.delta}
            </b>
          </div>

          <div className="qa-compare-grid">
            <ChangeList
              title="NEW ISSUES"
              tone="red"
              items={newItems}
              empty="No new findings since the baseline."
            />
            <ChangeList
              title="FIXED ISSUES"
              tone="green"
              items={fixedItems}
              empty="No findings were resolved since the baseline."
            />
          </div>
        </>
      )}
    </article>
  )
}
