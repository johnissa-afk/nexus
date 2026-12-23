import { Activity, CircleCheck, FileText, RefreshCw } from 'lucide-react'

import { formatWhen, lastRunTone, runDuration } from './shared'

export default function RunHistory({
  automation, openRuns, runs, busy, toggleRuns, retryRun
}) {
  const runLog = runs[automation.id]

  return (
    <>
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
  )
}
