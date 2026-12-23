import { useEffect, useState } from 'react'
import { Bot, Play, RefreshCw, Square } from 'lucide-react'

import { AUTO_MARKET_DEFAULTS, AUTO_PARAM_DEFAULTS, MODE_LABEL, api, post, put } from './shared'
import { Field, Table } from './ui'

export default function Auto({ status, run, refresh }) {
  const auto = status?.auto
  const [config, setConfig] = useState(null)
  const [symbols, setSymbols] = useState('')
  const [plans, setPlans] = useState(null)
  const [log, setLog] = useState([])
  const [authorized, setAuthorized] = useState(false)
  const [confirm, setConfirm] = useState('')
  const live = status?.mode === 'alpaca_live'

  useEffect(() => {
    if (auto?.config && !config) {
      setConfig({ ...AUTO_MARKET_DEFAULTS, ...auto.config })
      setSymbols(auto.config.symbols.join(', '))
    }
  }, [auto, config])

  useEffect(() => {
    api('/api/trading/auto').then(data => setLog(data.log)).catch(() => {})
  }, [status])

  if (!config) return <div className="sec-empty">Loading...</div>

  const setParam = (key, value) =>
    setConfig(prev => ({ ...prev, params: { ...prev.params, [key]: Number(value) } }))

  function save() {
    return run(() => put('/api/trading/auto/config', {
      strategy: config.strategy, params: config.params, allow_short: config.allow_short,
      symbols: symbols.split(/[ ,]+/).filter(Boolean), atr_mult: Number(config.atr_mult),
      reward_risk: Number(config.reward_risk), market_filter: Boolean(config.market_filter),
      market_symbol: config.market_symbol, market_sma: Number(config.market_sma)
    }), 'Auto-trader configuration saved.')
  }

  async function preview() {
    try {
      setPlans((await api('/api/trading/auto/preview')).plans)
    } catch (err) {
      setPlans([{ symbol: '—', action: 'error', reason: err.message }])
    }
  }

  const enabled = auto.enabled

  return (
    <div className="monitor-grid">
      <article className="panel">
        <div className="panel-head">
          <div><span className="eyebrow"><Bot size={11} /> AUTO-TRADER</span><h3>Strategy</h3></div>
          <span className={`tr-pill ${enabled ? 'amber' : ''}`}>{enabled ? 'ON' : 'OFF'}</span>
        </div>

        <div className="tr-form">
          <Field label="STRATEGY">
            <select value={config.strategy} disabled={enabled}
              onChange={e => setConfig(prev => ({ ...prev, strategy: e.target.value,
                params: AUTO_PARAM_DEFAULTS[e.target.value] }))}>
              <option value="sma_cross">SMA crossover</option>
              <option value="sma_trend">SMA crossover + trend filter</option>
              <option value="rsi_reversion">RSI mean reversion</option>
            </select>
          </Field>
          {Object.keys(config.params).map(key => (
            <Field key={key} label={key.toUpperCase()}>
              <input value={config.params[key]} disabled={enabled} onChange={e => setParam(key, e.target.value)} inputMode="numeric" />
            </Field>
          ))}
          <Field label="SYMBOLS (max 10)">
            <input value={symbols} disabled={enabled} onChange={e => setSymbols(e.target.value)} spellCheck="false" />
          </Field>
          <Field label="STOP = ATR ×">
            <input value={config.atr_mult} disabled={enabled} onChange={e => setConfig(prev => ({ ...prev, atr_mult: e.target.value }))} />
          </Field>
          <Field label="TARGET = RISK ×">
            <input value={config.reward_risk} disabled={enabled} onChange={e => setConfig(prev => ({ ...prev, reward_risk: e.target.value }))} />
          </Field>
          <label className="authorize">
            <input type="checkbox" checked={config.allow_short} disabled={enabled}
              onChange={e => setConfig(prev => ({ ...prev, allow_short: e.target.checked }))} />
            <span><b>Allow shorts</b><small>Also needs shorting enabled in RISK &amp; MODE.</small></span>
          </label>
          <label className="authorize">
            <input type="checkbox" checked={Boolean(config.market_filter)} disabled={enabled}
              onChange={e => setConfig(prev => ({ ...prev, market_filter: e.target.checked }))} />
            <span>
              <b>Market filter</b>
              <small>Block new longs while the market closes at or below its SMA. Existing longs are not exited; missing market data blocks new longs.</small>
            </span>
          </label>
          {config.market_filter && (
            <>
              <Field label="MARKET SYMBOL">
                <input value={config.market_symbol ?? 'SPY'} disabled={enabled}
                  onChange={e => setConfig(prev => ({ ...prev, market_symbol: e.target.value }))} spellCheck="false" />
              </Field>
              <Field label="MARKET SMA">
                <input value={config.market_sma ?? 200} disabled={enabled}
                  onChange={e => setConfig(prev => ({ ...prev, market_sma: e.target.value }))} inputMode="numeric" />
              </Field>
            </>
          )}
        </div>

        <div className="tr-actions">
          <button type="button" className="ghost-btn" onClick={save} disabled={enabled}>SAVE</button>
          <button type="button" className="ghost-btn" onClick={preview}>DRY RUN (NO ORDERS)</button>
        </div>

        <p className="muted tr-note">
          Checks once a minute during market hours (after 9:45 New York), acts on completed daily bars, and takes at most one
          action per symbol per day. Every order goes through the same risk limits and needs a stop. It manages the symbols
          listed here, so do not trade them by hand. The market filter, when on, blocks new longs in a risk-off market
          and shows why in the dry run and log. It turns itself off when the kill switch engages, the mode changes,
          or the server restarts. Run a backtest first; it is not evidence of future results.
        </p>

        {!enabled ? (
          <>
            <label className="authorize">
              <input type="checkbox" checked={authorized} onChange={e => setAuthorized(e.target.checked)} />
              <span><b>I authorize NEXUS to place orders automatically on {MODE_LABEL[status?.mode ?? 'sim']}</b></span>
            </label>
            {live && (
              <Field label='TYPE "AUTO LIVE"'>
                <input value={confirm} onChange={e => setConfirm(e.target.value)} spellCheck="false" />
              </Field>
            )}
            <button type="button" className={`ghost-btn ${live ? 'danger' : ''}`}
              disabled={!authorized || (live && confirm !== 'AUTO LIVE')}
              onClick={() => run(() => post('/api/trading/auto/enable', { authorized, confirm }), 'Auto-trading enabled.')}>
              <Play size={12} /> ENABLE AUTO-TRADING
            </button>
          </>
        ) : (
          <button type="button" className="ghost-btn danger"
            onClick={() => run(() => post('/api/trading/auto/disable'), 'Auto-trading disabled.')}>
            <Square size={12} /> DISABLE AUTO-TRADING
          </button>
        )}
      </article>

      <article className="panel">
        <div className="panel-head">
          <div><span className="eyebrow">WHAT IT WOULD DO</span><h3>Dry run</h3></div>
        </div>
        {!plans ? <div className="sec-empty">Press DRY RUN to see today's plan without placing orders.</div> : (
          <Table
            empty="No symbols configured."
            rows={plans.map(p => ({ ...p, key: p.symbol }))}
            columns={[
              { label: 'SYMBOL', w: '.8fr', render: p => <b>{p.symbol}</b> },
              { label: 'ACTION', w: '1fr', cls: p => (p.action === 'error' ? 'red' : p.action === 'blocked' ? 'amber' : ''), render: p => p.action },
              { label: 'WHY', w: '2fr', render: p => p.reason }
            ]}
          />
        )}

        <div className="panel-head" style={{ marginTop: 14 }}>
          <div><span className="eyebrow">HISTORY</span><h3>Auto-trader log</h3></div>
          <button type="button" className="ghost-btn" onClick={refresh}><RefreshCw size={12} /></button>
        </div>
        <Table
          empty="No automatic actions yet."
          rows={log.map(l => ({ ...l, key: `${l.symbol}${l.day}${l.broker}` }))}
          columns={[
            { label: 'DAY', w: '.9fr', render: l => l.day },
            { label: 'SYMBOL', w: '.7fr', render: l => l.symbol },
            { label: 'ACTION', w: '.8fr', cls: l => (['error', 'rejected'].includes(l.action) ? 'red' : l.action === 'blocked' ? 'amber' : ''), render: l => l.action },
            { label: 'DETAIL', w: '2fr', render: l => l.detail }
          ]}
        />
      </article>
    </div>
  )
}
