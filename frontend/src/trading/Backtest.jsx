import { useState } from 'react'
import { Play, ShieldAlert, TriangleAlert } from 'lucide-react'

import { num, post, tone } from './shared'
import { Field, Table } from './ui'

export default function Backtest() {
  const [form, setForm] = useState({ strategy: 'sma_cross', fast: 20, slow: 50, trend: 200, period: 14, low: 30, high: 70,
    symbols: 'SPY, AAPL, MSFT, QQQ', range: '5y', allow_short: false, cost_pct: 0.3,
    market_filter: false, market_symbol: 'SPY', market_sma: 200 })
  const [result, setResult] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)

  async function go() {
    setBusy(true)
    setError(null)
    setResult(null)
    const params = form.strategy === 'sma_cross'
      ? { fast: Number(form.fast), slow: Number(form.slow) }
      : form.strategy === 'sma_trend'
      ? { fast: Number(form.fast), slow: Number(form.slow), trend: Number(form.trend) }
      : { period: Number(form.period), low: Number(form.low), high: Number(form.high) }

    try {
      setResult(await post('/api/trading/backtest', {
        strategy: form.strategy, params, symbols: form.symbols.split(/[ ,]+/).filter(Boolean).map(s => s.toUpperCase()),
        range: form.range, allow_short: form.allow_short, cost_pct: Number(form.cost_pct),
        market_filter: form.market_filter, market_symbol: form.market_symbol.trim().toUpperCase(),
        market_sma: Number(form.market_sma)
      }))
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const set = (key, value) => setForm(prev => ({ ...prev, [key]: value }))
  const verdictClass = result?.verdict === 'No edge' ? 'red' : result?.verdict === 'Inconclusive' ? 'amber' : 'green'

  return (
    <>
      <article className="panel">
        <div className="panel-head">
          <div><span className="eyebrow">VALIDATION</span><h3>Backtest</h3></div>
        </div>
        <div className="tr-form">
          <Field label="STRATEGY">
            <select value={form.strategy} onChange={e => set('strategy', e.target.value)}>
              <option value="sma_cross">SMA crossover</option>
              <option value="sma_trend">SMA crossover + trend filter</option>
              <option value="rsi_reversion">RSI mean reversion</option>
            </select>
          </Field>
          {form.strategy !== 'rsi_reversion' ? (
            <>
              <Field label="FAST"><input value={form.fast} onChange={e => set('fast', e.target.value)} /></Field>
              <Field label="SLOW"><input value={form.slow} onChange={e => set('slow', e.target.value)} /></Field>
              {form.strategy === 'sma_trend' && (
                <Field label="TREND (SMA)"><input value={form.trend} onChange={e => set('trend', e.target.value)} /></Field>
              )}
            </>
          ) : (
            <>
              <Field label="PERIOD"><input value={form.period} onChange={e => set('period', e.target.value)} /></Field>
              <Field label="BUY BELOW"><input value={form.low} onChange={e => set('low', e.target.value)} /></Field>
              <Field label="SHORT ABOVE"><input value={form.high} onChange={e => set('high', e.target.value)} /></Field>
            </>
          )}
          <Field label="SYMBOLS (2+ recommended)">
            <input value={form.symbols} onChange={e => set('symbols', e.target.value)} spellCheck="false" />
          </Field>
          <Field label="HISTORY">
            <select value={form.range} onChange={e => set('range', e.target.value)}>
              {['1y', '2y', '5y', '10y'].map(r => <option key={r} value={r}>{r}</option>)}
            </select>
          </Field>
          <Field label="COST, ROUND TRIP %">
            <input value={form.cost_pct} onChange={e => set('cost_pct', e.target.value)} />
          </Field>
          <label className="authorize">
            <input type="checkbox" checked={form.allow_short} onChange={e => set('allow_short', e.target.checked)} />
            <span><b>Allow shorts</b></span>
          </label>
          <label className="authorize">
            <input type="checkbox" checked={form.market_filter} onChange={e => set('market_filter', e.target.checked)} />
            <span>
              <b>Market filter</b>
              <small>New longs only while this symbol closes above its SMA. Existing longs are not exited by the filter.</small>
            </span>
          </label>
          {form.market_filter && (
            <>
              <Field label="MARKET SYMBOL">
                <input value={form.market_symbol} onChange={e => set('market_symbol', e.target.value)} spellCheck="false" />
              </Field>
              <Field label="MARKET SMA">
                <input value={form.market_sma} onChange={e => set('market_sma', e.target.value)} inputMode="numeric" />
              </Field>
            </>
          )}
        </div>
        <div className="tr-actions">
          <button type="button" className="ghost-btn" onClick={go} disabled={busy}>
            <Play size={12} /> {busy ? 'RUNNING...' : 'RUN BACKTEST'}
          </button>
        </div>
        {error && <div className="health-banner red sec-gap"><TriangleAlert size={16} /> <span>{error}</span></div>}
      </article>

      {result && (
        <>
          <div className={`health-banner ${verdictClass}`}>
            <ShieldAlert size={16} /> <b>Verdict: {result.verdict}</b> <span>{result.reason}</span>
          </div>

          <article className="panel">
            <div className="panel-head"><div><span className="eyebrow">CHECKS</span><h3>What was tested</h3></div></div>
            <Table
              empty=""
              rows={result.checks.map(c => ({ ...c, key: c.check }))}
              columns={[
                { label: 'CHECK', w: '2fr', render: c => c.check },
                { label: 'RESULT', w: '.8fr', cls: c => (c.result === 'pass' ? 'green' : c.result === 'fail' ? 'red' : 'muted'), render: c => c.result.toUpperCase() },
                { label: 'NOTE', w: '3fr', render: c => c.note }
              ]}
            />
          </article>

          <article className="panel">
            <div className="panel-head">
              <div><span className="eyebrow">PER SYMBOL</span><h3>In-sample vs out-of-sample (last 30%)</h3></div>
              <span className="muted">PF = profit factor</span>
            </div>
            <Table
              empty=""
              rows={result.symbols.map(s => ({ ...s, key: s.symbol }))}
              columns={[
                { label: 'SYMBOL', w: '.8fr', render: s => <b>{s.symbol}</b> },
                { label: 'IN-SAMPLE', w: '1.6fr', render: s => `${num(s.in_sample.total_return_pct)}% · PF ${s.in_sample.profit_factor ?? '—'} · ${s.in_sample.trades} trades` },
                { label: 'OUT-OF-SAMPLE', w: '1.8fr', cls: s => tone(s.out_of_sample.total_return_pct), render: s => `${num(s.out_of_sample.total_return_pct)}% · PF ${s.out_of_sample.profit_factor ?? '—'} · ${s.out_of_sample.trades} trades · DD ${num(s.out_of_sample.max_drawdown_pct, 1)}%` },
                { label: 'BUY & HOLD', w: '1fr', render: s => `${num(s.buy_hold_oos_pct)}%` }
              ]}
            />
            <p className="muted tr-note">{result.note}</p>
          </article>
        </>
      )}
    </>
  )
}
