import { useEffect, useState } from 'react'

import { MODE_LABEL, post, put } from './shared'
import { Field, Guards, Table } from './ui'

const LIMIT_FIELDS = [
  ['max_position_pct', 'Max position, % of equity'],
  ['risk_per_trade_pct', 'Max risk per trade, % of equity'],
  ['daily_loss_pct', 'Daily loss limit, % (kills trading)'],
  ['max_open_positions', 'Max open positions'],
  ['max_order_notional', 'Max order value, $'],
  ['max_orders_per_day', 'Max new orders per day'],
  ['max_option_premium_pct', 'Max option premium, % of equity']
]

export default function RiskMode({ status, run }) {
  const [limits, setLimits] = useState(null)
  const [mode, setMode] = useState('sim')
  const [modeConfirm, setModeConfirm] = useState('')
  const [release, setRelease] = useState('')
  const [flat, setFlat] = useState('')
  const [test, setTest] = useState(null)
  const [testing, setTesting] = useState(false)

  async function testConnection() {
    setTesting(true)
    setTest(null)

    try {
      setTest({ ok: true, ...(await post('/api/trading/test-connection', { mode })) })
    } catch (err) {
      setTest({ ok: false, message: err.message })
    } finally {
      setTesting(false)
    }
  }

  useEffect(() => {
    if (status?.limits && !limits) setLimits(status.limits)
  }, [status, limits])

  useEffect(() => {
    if (status?.mode) setMode(status.mode)
  }, [status?.mode])

  if (!limits || !status) return <div className="sec-empty">Loading...</div>

  const save = () => run(() => put('/api/trading/limits', Object.fromEntries(
    Object.entries(limits).map(([key, value]) => [key, typeof value === 'boolean' ? value : Number(value)])
  )), 'Limits saved.')

  return (
    <>
      <Guards status={status} />
      <div className="monitor-grid">
        <article className="panel">
          <div className="panel-head"><div><span className="eyebrow">BROKER</span><h3>Mode</h3></div></div>
          <Field label="TRADING MODE">
            <select value={mode} onChange={e => setMode(e.target.value)}>
              {Object.entries(MODE_LABEL).map(([key, label]) => (
                <option key={key} value={key} disabled={!status.modes[key].available}>{label}</option>
              ))}
            </select>
          </Field>
          <div className="sec-rows">
            {Object.entries(status.modes).map(([key, info]) => (
              <div className="sec-row" key={key}>
                <span>{MODE_LABEL[key]}</span>
                <b className={info.available ? 'green' : 'muted'} title={info.note}>{info.available ? 'READY' : 'NOT SET UP'}</b>
              </div>
            ))}
          </div>
          {!status.modes[mode].available && <p className="muted tr-note">{status.modes[mode].note}</p>}
          {mode === 'alpaca_live' && (
            <Field label='TYPE "ENABLE LIVE TRADING"'>
              <input value={modeConfirm} onChange={e => setModeConfirm(e.target.value)} spellCheck="false" />
            </Field>
          )}
          <button type="button" className={`ghost-btn ${mode === 'alpaca_live' ? 'danger' : ''}`}
            disabled={mode === status.mode || !status.modes[mode].available}
            onClick={() => run(() => post('/api/trading/mode', { mode, confirm: modeConfirm }), 'Mode changed.')}>
            SWITCH MODE
          </button>
          <button type="button" className="ghost-btn" disabled={testing}
            onClick={testConnection}>
            {testing ? 'TESTING...' : `TEST ${MODE_LABEL[mode]} CONNECTION`}
          </button>
          {test && (
            <p className={test.ok ? 'muted tr-note' : 'red tr-note'}>
              {test.ok
                ? `${test.detail} Equity $${Number(test.equity).toLocaleString(undefined, { maximumFractionDigits: 2 })} · market ${test.market_open == null ? 'unknown' : test.market_open ? 'open' : 'closed'}${test.blocked ? ' · ACCOUNT BLOCKED' : ''}`
                : test.message}
            </p>
          )}
          <p className="muted tr-note">
            Broker keys go in backend/.env, never in this window. Use trading-only keys, never ones with withdrawal rights.
            Start with the simulator, then Alpaca paper. The mode always returns to the simulator on restart.
          </p>
        </article>

        <article className="panel">
          <div className="panel-head"><div><span className="eyebrow">SAFETY</span><h3>Kill switch &amp; flatten</h3></div></div>
          <div className="sec-rows">
            <div className="sec-row">
              <span>Kill switch</span>
              <b className={status.kill.engaged ? 'red' : 'green'}>{status.kill.engaged ? 'ENGAGED' : 'OFF'}</b>
            </div>
            {status.kill.engaged && <div className="sec-row"><span>{status.kill.reason}</span></div>}
          </div>
          {status.kill.engaged && (
            <>
              <Field label='TYPE "RELEASE"'>
                <input value={release} onChange={e => setRelease(e.target.value)} spellCheck="false" />
              </Field>
              <button type="button" className="ghost-btn" disabled={release !== 'RELEASE'}
                onClick={() => run(() => post('/api/trading/kill', { engaged: false, confirm: release }), 'Kill switch released.')}>
                RELEASE KILL SWITCH
              </button>
            </>
          )}
          <Field label='FLATTEN ALL: TYPE "FLATTEN"'>
            <input value={flat} onChange={e => setFlat(e.target.value)} spellCheck="false" />
          </Field>
          <button type="button" className="ghost-btn danger" disabled={flat !== 'FLATTEN'}
            onClick={() => run(() => post('/api/trading/flatten'), 'Flatten sent. Kill switch engaged.')}>
            CLOSE EVERYTHING &amp; STOP
          </button>
        </article>
      </div>

      <article className="panel">
        <div className="panel-head"><div><span className="eyebrow">RISK ENGINE</span><h3>Limits (checked on every order)</h3></div></div>
        <div className="tr-form">
          {LIMIT_FIELDS.map(([key, label]) => (
            <Field key={key} label={`${label.toUpperCase()}${status.ceilings[key] ? ` (max ${status.ceilings[key]})` : ''}`}>
              <input value={limits[key]} onChange={e => setLimits(prev => ({ ...prev, [key]: e.target.value }))} inputMode="decimal" />
            </Field>
          ))}
          <label className="authorize">
            <input type="checkbox" checked={limits.allow_short} onChange={e => setLimits(prev => ({ ...prev, allow_short: e.target.checked }))} />
            <span><b>Allow shorting</b><small>Losses on a short are not capped by the price. The stop is your protection.</small></span>
          </label>
          <label className="authorize">
            <input type="checkbox" checked={limits.allow_options} onChange={e => setLimits(prev => ({ ...prev, allow_options: e.target.checked }))} />
            <span><b>Allow options (long calls/puts only)</b><small>The whole premium can go to zero. Selling options is always blocked.</small></span>
          </label>
        </div>
        <div className="tr-actions"><button type="button" className="ghost-btn" onClick={save}>SAVE LIMITS</button></div>
      </article>

      <article className="panel">
        <div className="panel-head"><div><span className="eyebrow">AUDIT</span><h3>Events</h3></div></div>
        <Table
          empty="No events."
          rows={status.events.map(e => ({ ...e, key: e.id }))}
          columns={[
            { label: 'WHEN', w: '1.2fr', render: e => new Date(e.created_at).toLocaleString() },
            { label: 'LEVEL', w: '.7fr', cls: e => (e.level === 'critical' ? 'red' : e.level === 'warning' ? 'amber' : ''), render: e => e.level.toUpperCase() },
            { label: 'MESSAGE', w: '4fr', render: e => e.message }
          ]}
        />
      </article>
    </>
  )
}
