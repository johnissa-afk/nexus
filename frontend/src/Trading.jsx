import { useCallback, useEffect, useState } from 'react'
import {
  CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis
} from 'recharts'
import {
  Bot, CircleCheck, OctagonAlert, Play, RefreshCw, ShieldAlert, Square,
  TrendingUp, TriangleAlert
} from 'lucide-react'

import { apiFetch } from './api'

const TABS = ['MARKET', 'TRADE', 'AUTO', 'BACKTEST', 'ANALYTICS', 'JOURNAL', 'RISK & MODE']
const BROKER_LABEL = { all: 'ALL BROKERS', sim: 'SIMULATOR', alpaca_paper: 'ALPACA PAPER', alpaca_live: 'ALPACA LIVE' }
const PERIODS = [['0', 'All time'], ['30', 'Last 30 days'], ['90', 'Last 90 days'], ['365', 'Last year']]
const AUTO_PARAM_DEFAULTS = {
  sma_cross: { fast: 20, slow: 50 },
  sma_trend: { fast: 20, slow: 50, trend: 200 },
  rsi_reversion: { period: 14, low: 30, high: 70 }
}
const AUTO_MARKET_DEFAULTS = { market_filter: false, market_symbol: 'SPY', market_sma: 200 }
const MODE_LABEL = { sim: 'SIMULATOR', alpaca_paper: 'ALPACA PAPER', alpaca_live: 'LIVE · REAL MONEY' }
const COIN_TICKERS = ['BTC', 'ETH', 'XRP', 'DOGE', 'SOL', 'ADA', 'LTC', 'BNB', 'DOT', 'AVAX', 'SHIB', 'MATIC', 'LINK', 'TRX']
const COIN_TYPOS = { DODGE: 'DOGE' }
const MODE_CLASS = { sim: 'cyan', alpaca_paper: 'amber', alpaca_live: 'red' }

const money = value =>
  value == null ? '—' : Number(value).toLocaleString(undefined, { style: 'currency', currency: 'USD' })
const num = (value, digits = 2) => (value == null ? '—' : Number(value).toFixed(digits))
const tone = value => (value > 0 ? 'green' : value < 0 ? 'red' : '')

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
  api(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body ?? {})
  })

const put = (path, body) =>
  api(path, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  })

const del = path => api(path, { method: 'DELETE' })

const hold = seconds => {
  if (seconds == null) return '—'
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`
  if (seconds < 86400) return `${(seconds / 3600).toFixed(1)}h`
  return `${(seconds / 86400).toFixed(1)}d`
}

const when = value =>
  value == null ? '—' : new Date(value).toLocaleString(undefined, {
    month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'
  })

function query(params) {
  const search = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value !== '' && value != null) search.set(key, value)
  })
  const text = search.toString()
  return text ? `?${text}` : ''
}

function Field({ label, children }) {
  return (
    <label className="tr-field">
      <span>{label}</span>
      {children}
    </label>
  )
}

function Table({ columns, rows, empty }) {
  if (!rows.length) return <div className="sec-empty">{empty}</div>

  const template = { gridTemplateColumns: columns.map(c => c.w || '1fr').join(' ') }

  return (
    <div className="proc-table">
      <div className="sec-grid proc-head" style={template}>
        {columns.map(c => <span key={c.label}>{c.label}</span>)}
      </div>
      {rows.map((row, index) => (
        <div className="sec-grid proc-row" style={template} key={row.key ?? index}>
          {columns.map(c => <span key={c.label} className={c.cls ? c.cls(row) : ''}>{c.render(row)}</span>)}
        </div>
      ))}
    </div>
  )
}

export default function Trading() {
  const [tab, setTab] = useState('MARKET')
  const [status, setStatus] = useState(null)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)

  const refresh = useCallback(async () => {
    try {
      setStatus(await api('/api/trading/status'))
      setError(null)
    } catch (err) {
      setError(err.message)
    }
  }, [])

  useEffect(() => {
    refresh()
    const timer = setInterval(refresh, 10000)
    return () => clearInterval(timer)
  }, [refresh])

  async function run(action, success) {
    setNotice(null)
    setError(null)

    try {
      await action()
      if (success) setNotice(success)
      await refresh()
    } catch (err) {
      setError(err.message)
    }
  }

  const account = status?.account
  const mode = status?.mode ?? 'sim'
  const kill = status?.kill

  return (
    <section className="monitor">
      <div className="monitor-head">
        <div>
          <div className="eyebrow"><TrendingUp size={13} /> TRADING INTELLIGENCE</div>
          <h2>Trading</h2>
          <p className="monitor-sub">
            Not financial advice. Trading can lose money, including more than you expect.
          </p>
        </div>

        <div className="monitor-controls">
          <span className={`tr-pill ${MODE_CLASS[mode]}`}>{MODE_LABEL[mode]}</span>
          <span className="muted">MARKET {status?.market_open == null ? '—' : status.market_open ? 'OPEN' : 'CLOSED'}</span>
          <button
            type="button"
            className="ghost-btn danger"
            onClick={() => run(() => post('/api/trading/kill', { engaged: true }), 'Kill switch engaged.')}
            disabled={kill?.engaged}
          >
            <OctagonAlert size={12} /> KILL SWITCH
          </button>
        </div>
      </div>

      {kill?.engaged && (
        <div className="health-banner red">
          <ShieldAlert size={16} /> <b>Kill switch engaged</b>
          <span>New positions are blocked. {kill.reason}. Release it in RISK &amp; MODE.</span>
        </div>
      )}
      {mode === 'alpaca_live' && (
        <div className="health-banner red">
          <TriangleAlert size={16} /> <b>LIVE MODE</b>
          <span>Orders use real money. Mode resets to the simulator when the server restarts.</span>
        </div>
      )}
      {error && (
        <div className="health-banner red"><TriangleAlert size={16} /> <b>Error</b> <span>{error}</span></div>
      )}
      {notice && (
        <div className="health-banner green"><CircleCheck size={16} /> <span>{notice}</span></div>
      )}

      <div className="monitor-metrics">
        <article className="monitor-metric">
          <span>EQUITY</span><strong>{money(account?.equity)}</strong>
          <small>Cash {money(account?.cash)}</small>
        </article>
        <article className="monitor-metric">
          <span>TODAY</span>
          <strong className={tone(account?.day_pnl)}>{account?.day_pnl == null ? '—' : money(account.day_pnl)}</strong>
          <small>Limit −{status?.limits?.daily_loss_pct ?? '—'}%</small>
        </article>
        <article className="monitor-metric">
          <span>POSITIONS</span><strong>{status?.positions?.length ?? 0}</strong>
          <small>Max {status?.limits?.max_open_positions ?? '—'}</small>
        </article>
        <article className="monitor-metric">
          <span>AUTO-TRADER</span>
          <strong className={status?.auto?.enabled ? 'amber' : ''}>{status?.auto?.enabled ? 'ON' : 'OFF'}</strong>
          <small>{status?.auto?.enabled ? status.auto.broker : 'Resets off on restart'}</small>
        </article>
      </div>

      {status?.account == null && status?.error && (
        <div className="health-banner amber"><TriangleAlert size={16} /> <span>{status.error}</span></div>
      )}

      <div className="sec-tabs tr-tabs">
        {TABS.map(name => (
          <button key={name} type="button" className={tab === name ? 'selected' : ''} onClick={() => setTab(name)}>
            {name}
          </button>
        ))}
      </div>

      {tab === 'MARKET' && <Market />}
      {tab === 'TRADE' && <Trade status={status} run={run} setError={setError} />}
      {tab === 'AUTO' && <Auto status={status} run={run} refresh={refresh} />}
      {tab === 'BACKTEST' && <Backtest />}
      {tab === 'ANALYTICS' && <Analytics />}
      {tab === 'JOURNAL' && <Journal />}
      {tab === 'RISK & MODE' && <RiskMode status={status} run={run} />}

      <div className="monitor-foot">
        <ShieldAlert size={13} />
        Delayed data · risk limits enforced on every order · keys stay in backend/.env
      </div>
    </section>
  )
}

/* ------------------------------------------------------------- GUARDRAILS */

function Guards({ status }) {
  const guards = status?.guards
  if (!guards) return null

  const { live, orders, auto } = guards
  const autoBlocked = !auto.enabled && auto.blockers.length > 0
  const liveBlocked = !live.ready

  return (
    <article className="panel tr-guards">
      <div className="panel-head">
        <div><span className="eyebrow">PRE-FLIGHT</span><h3>Trading guardrails</h3></div>
        <span className={`tr-pill ${orders.allowed ? 'green' : 'red'}`}>
          {orders.allowed ? 'CLEAR' : 'BLOCKED'}
        </span>
      </div>

      <div className="sec-rows">
        <div className="sec-row">
          <span>Broker &amp; daily guards</span>
          <b className={orders.allowed ? 'green' : 'red'}>{orders.allowed ? 'CLEAR' : 'BLOCKED'}</b>
        </div>
        {orders.blockers.map(text => (
          <div className="sec-row" key={text}><span className="red">{text}</span></div>
        ))}
        <div className="sec-row">
          <span>New orders today</span>
          <b className={orders.orders_today >= orders.max_orders_per_day ? 'red' : ''}>
            {orders.orders_today} / {orders.max_orders_per_day}
          </b>
        </div>

        <div className="sec-row">
          <span>LIVE mode</span>
          <b className={live.active ? 'red' : liveBlocked ? 'muted' : 'amber'}>
            {live.active ? 'ACTIVE' : liveBlocked ? 'NOT AVAILABLE' : 'READY TO ENABLE'}
          </b>
        </div>
        {liveBlocked && live.checks.filter(check => !check.ok).map(check => (
          <div className="sec-row" key={check.key}>
            <span className="muted">{check.label}: {check.detail}</span>
          </div>
        ))}

        <div className="sec-row">
          <span>Auto-trader</span>
          <b className={auto.enabled ? 'amber' : autoBlocked ? 'red' : 'green'}>
            {auto.enabled ? 'ON' : autoBlocked ? 'BLOCKED' : 'READY TO ENABLE'}
          </b>
        </div>
        {autoBlocked && auto.blockers.map(text => (
          <div className="sec-row" key={text}><span className="red">{text}</span></div>
        ))}
      </div>

      <p className="muted tr-note">
        These are account-wide guards. Every ticket still runs its own stop-loss, risk, size, price and
        buying-power checks. Closing a position is always allowed, even while the kill switch is engaged.
      </p>
    </article>
  )
}

/* ---------------------------------------------------------------- MARKET */

function Market() {
  const [quotes, setQuotes] = useState([])
  const [symbol, setSymbol] = useState('')
  const [selected, setSelected] = useState(null)
  const [range, setRange] = useState('6mo')
  const [chart, setChart] = useState(null)
  const [error, setError] = useState(null)
  const [warning, setWarning] = useState(null)

  const load = useCallback(async () => {
    try {
      setQuotes((await api('/api/trading/watchlist')).quotes)
    } catch (err) {
      setError(err.message)
    }
  }, [])

  useEffect(() => { load() }, [load])

  useEffect(() => {
    if (!selected) return

    api(`/api/trading/chart/${selected}?range=${range}`)
      .then(data => { setChart(data); setError(null) })
      .catch(err => { setChart(null); setError(err.message) })
  }, [selected, range])

  async function add(event) {
    event.preventDefault()

    try {
      const result = await post(`/api/trading/watchlist/${encodeURIComponent(symbol.trim().toUpperCase())}`)
      setSymbol('')
      setWarning(result.warning)
      setError(null)
      await load()
    } catch (err) {
      setWarning(null)
      setError(err.message)
    }
  }

  async function swapToCoin(name) {
    const coin = COIN_TYPOS[name] ?? name

    try {
      await api(`/api/trading/watchlist/${name}`, { method: 'DELETE' })
      const result = await post(`/api/trading/watchlist/${coin}-USD`)
      setWarning(result.warning)
      if (selected === name) { setSelected(null); setChart(null) }
    } catch (err) {
      setError(err.message)
    }

    load()
  }

  async function remove(name) {
    await api(`/api/trading/watchlist/${name}`, { method: 'DELETE' })
    if (selected === name) { setSelected(null); setChart(null) }
    load()
  }

  const points = chart?.bars.map((bar, index) => ({
    t: bar.t, close: bar.c, sma20: chart.sma20[index], sma50: chart.sma50[index]
  })) ?? []
  const last = (list) => list ? [...list].reverse().find(v => v != null) : null

  return (
    <div className="monitor-grid">
      <article className="panel">
        <div className="panel-head">
          <div><span className="eyebrow">WATCHLIST</span><h3>Quotes</h3></div>
          <button type="button" className="ghost-btn" onClick={load}><RefreshCw size={12} /> REFRESH</button>
        </div>

        <form className="sec-scan-form" onSubmit={add}>
          <input value={symbol} onChange={e => setSymbol(e.target.value)} placeholder="Add symbol, e.g. AAPL" spellCheck="false" />
          <button type="submit" className="ghost-btn" disabled={!symbol.trim()}>ADD</button>
        </form>
        {error && <div className="sec-empty red">{error}</div>}
        {warning && <div className="health-banner amber sec-gap"><TriangleAlert size={16} /> <span>{warning}</span></div>}

        <Table
          empty="No symbols yet."
          rows={quotes.map(q => ({ ...q, key: q.symbol }))}
          columns={[
            { label: 'SYMBOL', w: '90px', render: q => <button type="button" className="link-btn" onClick={() => setSelected(q.symbol)}><b>{q.symbol}</b></button> },
            { label: 'WHAT IT IS', w: '1.6fr', render: q => q.error ? '' : `${q.name || '—'} · ${q.instrument_type || '?'}${['EQUITY', 'ETF'].includes(q.instrument_type) ? '' : ' (analysis only)'}` },
            { label: 'PRICE', cls: q => (q.error ? 'red' : ''), render: q => q.error ? 'no data' : money(q.price) },
            { label: 'CHG', cls: q => tone(q.change_pct), render: q => q.error ? '' : `${q.change_pct >= 0 ? '+' : ''}${num(q.change_pct)}%` },
            { label: '', w: '150px', render: q => {
              const coin = COIN_TYPOS[q.symbol] ?? q.symbol
              const wantsCoin = (COIN_TICKERS.includes(coin) || q.symbol in COIN_TYPOS) && q.instrument_type !== 'CRYPTOCURRENCY'

              return (
                <span className="qa-history-right">
                  {wantsCoin && (
                    <button type="button" className="ghost-btn" onClick={() => swapToCoin(q.symbol)} title="Replace with the coin's own price">
                      USE {coin}-USD
                    </button>
                  )}
                  <button type="button" className="link-btn" onClick={() => remove(q.symbol)} title="Remove">×</button>
                </span>
              )
            } }
          ]}
        />
      </article>

      <article className="panel">
        <div className="panel-head">
          <div><span className="eyebrow">{selected ?? 'SELECT A SYMBOL'}</span><h3>Price, SMA 20 / 50</h3></div>
          <div className="sec-tabs">
            {['1mo', '3mo', '6mo', '1y', '2y'].map(r => (
              <button key={r} type="button" className={range === r ? 'selected' : ''} onClick={() => setRange(r)}>{r.toUpperCase()}</button>
            ))}
          </div>
        </div>

        {!chart ? <div className="sec-empty">Click a symbol to chart it.</div> : (
          <>
            <div style={{ width: '100%', height: 250 }}>
              <ResponsiveContainer>
                <LineChart data={points} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
                  <CartesianGrid stroke="#1d2b3d" vertical={false} />
                  <XAxis dataKey="t" tick={{ fill: '#6f8399', fontSize: 9 }} minTickGap={40} />
                  <YAxis domain={['auto', 'auto']} tick={{ fill: '#6f8399', fontSize: 9 }} width={44} />
                  <Tooltip contentStyle={{ background: '#0d1724', border: '1px solid #1d2b3d', fontSize: 11 }} />
                  <Line type="monotone" dataKey="close" stroke="#60d7ec" dot={false} strokeWidth={1.6} isAnimationActive={false} />
                  <Line type="monotone" dataKey="sma20" stroke="#f0b34a" dot={false} strokeWidth={1} isAnimationActive={false} />
                  <Line type="monotone" dataKey="sma50" stroke="#a78bfa" dot={false} strokeWidth={1} isAnimationActive={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
            <div className="sec-rows">
              <div className="sec-row"><span>RSI (14)</span><b>{num(last(chart.rsi14), 1)}</b></div>
              <div className="sec-row"><span>ATR (14)</span><b>{num(last(chart.atr14), 2)}</b></div>
              <div className="sec-row"><span>Indicators describe price history. They are not recommendations.</span></div>
            </div>
          </>
        )}
      </article>
    </div>
  )
}

/* ----------------------------------------------------------------- TRADE */

const BLANK_ORDER = {
  symbol: '', asset: 'stock', side: 'buy', intent: 'open', qty: '1',
  type: 'market', limit_price: '', stop_loss: '', take_profit: ''
}

function Trade({ status, run, setError }) {
  const [form, setForm] = useState(BLANK_ORDER)
  const [preview, setPreview] = useState(null)
  const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false)
  const live = status?.mode === 'alpaca_live'

  const update = (key, value) => { setForm(prev => ({ ...prev, [key]: value })); setPreview(null) }

  const payload = () => ({
    symbol: form.symbol.trim().toUpperCase(), asset: form.asset, side: form.side, intent: form.intent,
    qty: Math.floor(Number(form.qty)) || 0, type: form.type,
    limit_price: form.type === 'limit' && form.limit_price ? Number(form.limit_price) : null,
    stop_loss: form.stop_loss ? Number(form.stop_loss) : null,
    take_profit: form.take_profit ? Number(form.take_profit) : null
  })

  async function suggest() {
    try {
      const size = await post('/api/trading/size', { symbol: form.symbol.trim().toUpperCase(), side: form.side })
      setForm(prev => ({ ...prev, intent: 'open', asset: 'stock', qty: String(size.qty),
        stop_loss: String(size.stop_loss), take_profit: String(size.take_profit) }))
      setPreview(null)
    } catch (err) {
      setError(err.message)
    }
  }

  async function check() {
    setBusy(true)

    try {
      setPreview(await post('/api/trading/orders/preview', payload()))
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  async function submit() {
    setBusy(true)
    await run(() => post('/api/trading/orders', { ...payload(), confirm }), 'Order submitted.')
    setPreview(null)
    setConfirm('')
    setBusy(false)
  }

  const positions = status?.positions ?? []

  return (
    <>
      <Guards status={status} />
      <div className="monitor-grid">
        <article className="panel">
          <div className="panel-head">
            <div><span className="eyebrow">ORDER TICKET</span><h3>{MODE_LABEL[status?.mode ?? 'sim']}</h3></div>
          </div>

          <div className="tr-form">
            <Field label="SYMBOL">
              <input value={form.symbol} onChange={e => update('symbol', e.target.value)}
                placeholder={form.asset === 'option' ? 'AAPL261218C00200000' : 'AAPL'} spellCheck="false" />
            </Field>
            <Field label="ASSET">
              <select value={form.asset} onChange={e => update('asset', e.target.value)}>
                <option value="stock">Stock</option>
                <option value="option">Option (long only)</option>
              </select>
            </Field>
            <Field label="SIDE">
              <select value={form.side} onChange={e => update('side', e.target.value)}>
                <option value="buy">Buy</option>
                <option value="sell">Sell</option>
              </select>
            </Field>
            <Field label="INTENT">
              <select value={form.intent} onChange={e => update('intent', e.target.value)}>
                <option value="open">Open (short = sell to open)</option>
                <option value="close">Close</option>
              </select>
            </Field>
            <Field label={form.asset === 'option' ? 'CONTRACTS' : 'SHARES'}>
              <input value={form.qty} onChange={e => update('qty', e.target.value)} inputMode="numeric" />
            </Field>
            <Field label="TYPE">
              <select value={form.type} onChange={e => update('type', e.target.value)}>
                <option value="market">Market</option>
                <option value="limit">Limit</option>
              </select>
            </Field>
            {form.type === 'limit' && (
              <Field label="LIMIT PRICE">
                <input value={form.limit_price} onChange={e => update('limit_price', e.target.value)} inputMode="decimal" />
              </Field>
            )}
            {form.asset === 'stock' && form.intent === 'open' && (
              <>
                <Field label="STOP-LOSS (required)">
                  <input value={form.stop_loss} onChange={e => update('stop_loss', e.target.value)} inputMode="decimal" />
                </Field>
                <Field label="TAKE-PROFIT (optional)">
                  <input value={form.take_profit} onChange={e => update('take_profit', e.target.value)} inputMode="decimal" />
                </Field>
              </>
            )}
          </div>

          <div className="tr-actions">
            {form.asset === 'stock' && form.intent === 'open' && (
              <button type="button" className="ghost-btn" onClick={suggest} disabled={!form.symbol.trim()}>
                SUGGEST STOP &amp; SIZE (ATR)
              </button>
            )}
            <button type="button" className="ghost-btn" onClick={check} disabled={busy || !form.symbol.trim()}>
              CHECK ORDER
            </button>
          </div>

          {preview && (
            <div className="tr-preview">
              <div className={`health-banner ${preview.ok ? 'green' : 'red'}`}>
                {preview.ok ? <CircleCheck size={16} /> : <TriangleAlert size={16} />}
                <b>{preview.ok ? 'Passes risk checks' : 'Blocked by risk checks'}</b>
              </div>
              {preview.reasons.map(text => <div key={text} className="sec-row"><span className="red">{text}</span></div>)}
              {preview.warnings.map(text => <div key={text} className="sec-row"><span className="amber">{text}</span></div>)}
              <div className="sec-rows">
                {preview.estimate.notional != null && <div className="sec-row"><span>Order value</span><b>{money(preview.estimate.notional)}</b></div>}
                {preview.estimate.risk_dollars != null && (
                  <div className="sec-row"><span>Risk at stop</span>
                    <b>{money(preview.estimate.risk_dollars)} ({num(preview.estimate.risk_pct)}% of equity)</b></div>
                )}
                {preview.estimate.max_qty_by_risk != null && <div className="sec-row"><span>Max size at this stop</span><b>{preview.estimate.max_qty_by_risk}</b></div>}
              </div>

              {preview.ok && live && (
                <Field label='TYPE "LIVE" TO SEND A REAL ORDER'>
                  <input value={confirm} onChange={e => setConfirm(e.target.value)} spellCheck="false" />
                </Field>
              )}
              {preview.ok && (
                <button type="button" className={`ghost-btn ${live ? 'danger' : ''}`} onClick={submit}
                  disabled={busy || (live && confirm !== 'LIVE')}>
                  {live ? 'SEND LIVE ORDER' : 'SUBMIT ORDER'}
                </button>
              )}
            </div>
          )}
        </article>

        <article className="panel">
          <div className="panel-head">
            <div><span className="eyebrow">OPEN</span><h3>Positions</h3></div>
            <span className="muted">{positions.length}</span>
          </div>
          <Table
            empty="No open positions."
            rows={positions.map(p => ({ ...p, key: p.symbol }))}
            columns={[
              { label: 'SYMBOL', w: '1.5fr', render: p => <b>{p.symbol}</b> },
              { label: 'QTY', w: '.7fr', render: p => p.qty },
              { label: 'AVG', render: p => num(p.avg_price) },
              { label: 'P/L', cls: p => tone(p.unrealized_pl), render: p => money(p.unrealized_pl) },
              { label: '', w: '70px', render: p => (
                <button type="button" className="ghost-btn danger"
                  onClick={() => run(() => post(`/api/trading/positions/${encodeURIComponent(p.symbol)}/close`), `Closing ${p.symbol}.`)}>
                  CLOSE
                </button>
              ) }
            ]}
          />
        </article>
      </div>

      <article className="panel">
        <div className="panel-head">
          <div><span className="eyebrow">LEDGER</span><h3>Recent orders</h3></div>
        </div>
        <Table
          empty="No orders yet."
          rows={(status?.orders ?? []).map(o => ({ ...o, key: o.id }))}
          columns={[
            { label: 'WHEN', w: '1.3fr', render: o => new Date(o.created_at).toLocaleString() },
            { label: 'BROKER', w: '1fr', render: o => o.broker },
            { label: 'ORDER', w: '1.6fr', render: o => `${o.source} ${o.side} ${o.qty} ${o.symbol}` },
            { label: 'STATUS', w: '1fr', cls: o => (o.status === 'rejected' || o.status === 'UNPROTECTED' ? 'red' : ''), render: o => o.status },
            { label: 'NOTE', w: '2fr', render: o => o.message || '' }
          ]}
        />
      </article>
    </>
  )
}

/* ------------------------------------------------------------------ AUTO */

function Auto({ status, run, refresh }) {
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

/* -------------------------------------------------------------- BACKTEST */

function Backtest() {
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

/* ------------------------------------------------------------- RISK/MODE */

const LIMIT_FIELDS = [
  ['max_position_pct', 'Max position, % of equity'],
  ['risk_per_trade_pct', 'Max risk per trade, % of equity'],
  ['daily_loss_pct', 'Daily loss limit, % (kills trading)'],
  ['max_open_positions', 'Max open positions'],
  ['max_order_notional', 'Max order value, $'],
  ['max_orders_per_day', 'Max new orders per day'],
  ['max_option_premium_pct', 'Max option premium, % of equity']
]

function RiskMode({ status, run }) {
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

/* ------------------------------------------------------------- ANALYTICS */

function BrokerPeriod({ broker, setBroker, days, setDays }) {
  return (
    <>
      <Field label="BROKER">
        <select value={broker} onChange={e => setBroker(e.target.value)}>
          {Object.entries(BROKER_LABEL).map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </select>
      </Field>
      <Field label="PERIOD">
        <select value={days} onChange={e => setDays(e.target.value)}>
          {PERIODS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </Field>
    </>
  )
}

function Analytics() {
  const [broker, setBroker] = useState('all')
  const [days, setDays] = useState('0')
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    setBusy(true)
    try {
      setData(await api(`/api/trading/analytics${query({ broker, days })}`))
      setError(null)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }, [broker, days])

  useEffect(() => { load() }, [load])

  const m = data?.metrics
  const curve = data?.equity_curve ?? []

  const breakdown = (title, eyebrow, labelKey, groupKey) => (
    <article className="panel" key={groupKey}>
      <div className="panel-head"><div><span className="eyebrow">{eyebrow}</span><h3>{title}</h3></div></div>
      <Table
        empty="No closed trades yet."
        rows={(data?.[groupKey] ?? []).map((row, index) => ({ ...row, key: index }))}
        columns={[
          { label: labelKey.toUpperCase(), w: '1.4fr', render: row => <b>{row[labelKey]}</b> },
          { label: 'TRADES', w: '.6fr', render: row => row.trades },
          { label: 'WIN %', w: '.7fr', render: row => `${row.win_rate_pct}%` },
          { label: 'NET P&L', w: '1fr', cls: row => tone(row.net_pnl), render: row => money(row.net_pnl) }
        ]}
      />
    </article>
  )

  return (
    <>
      <article className="panel">
        <div className="panel-head">
          <div><span className="eyebrow">PERFORMANCE</span><h3>Realized analytics</h3></div>
          <button type="button" className="ghost-btn" onClick={load} disabled={busy}>
            <RefreshCw size={12} /> {busy ? 'LOADING...' : 'REFRESH'}
          </button>
        </div>
        <div className="tr-form">
          <BrokerPeriod broker={broker} setBroker={setBroker} days={days} setDays={setDays} />
        </div>
        {data?.note && <p className="muted tr-note">{data.note}</p>}
      </article>

      {error && <div className="health-banner red sec-gap"><TriangleAlert size={16} /> <span>{error}</span></div>}

      {!m ? (
        <div className="sec-empty">{busy ? 'Loading analytics...' : 'No analytics yet.'}</div>
      ) : (
        <>
          <div className="monitor-metrics">
            <article className="monitor-metric">
              <span>NET REALIZED P&amp;L</span>
              <strong className={tone(m.net_pnl)}>{money(m.net_pnl)}</strong>
              <small>{m.trades} closed trades · gross of fees</small>
            </article>
            <article className="monitor-metric">
              <span>WIN RATE</span>
              <strong>{m.trades ? `${m.win_rate_pct}%` : '—'}</strong>
              <small>{m.wins}W / {m.losses}L{m.scratches ? ` / ${m.scratches} flat` : ''}</small>
            </article>
            <article className="monitor-metric">
              <span>PROFIT FACTOR</span>
              <strong>{m.profit_factor == null ? '—' : num(m.profit_factor)}</strong>
              <small>{m.profit_factor == null && m.gross_profit > 0
                ? 'No losing trades'
                : `Gross +${num(m.gross_profit)} / −${num(m.gross_loss)}`}</small>
            </article>
            <article className="monitor-metric">
              <span>EXPECTANCY / TRADE</span>
              <strong className={tone(m.expectancy)}>{money(m.expectancy)}</strong>
              <small>Avg win {money(m.avg_win)} · avg loss {money(m.avg_loss)}</small>
            </article>
            <article className="monitor-metric">
              <span>MAX DRAWDOWN</span>
              <strong className="red">{money(m.max_drawdown)}</strong>
              <small>Peak-to-trough on realized P&amp;L</small>
            </article>
            <article className="monitor-metric">
              <span>AVG R MULTIPLE</span>
              <strong className={tone(m.avg_r)}>{m.avg_r == null ? '—' : num(m.avg_r)}</strong>
              <small>{m.r_trades} trades with a recorded stop</small>
            </article>
            <article className="monitor-metric">
              <span>AVG HOLD</span>
              <strong>{hold(m.avg_hold_seconds)}</strong>
              <small>Largest win {money(m.largest_win)} · loss {money(m.largest_loss)}</small>
            </article>
            <article className="monitor-metric">
              <span>ESTIMATED TRADES</span>
              <strong className={m.estimated_trades ? 'amber' : ''}>{m.estimated_trades}</strong>
              <small>{data.open_lots} open lot(s) not yet closed</small>
            </article>
          </div>

          <article className="panel">
            <div className="panel-head"><div><span className="eyebrow">EQUITY CURVE</span><h3>Cumulative realized P&amp;L</h3></div></div>
            {curve.length ? (
              <ResponsiveContainer width="100%" height={230}>
                <LineChart data={curve}>
                  <CartesianGrid stroke="#16233a" strokeDasharray="3 3" />
                  <XAxis dataKey="index" stroke="#6f8399" fontSize={10} />
                  <YAxis stroke="#6f8399" fontSize={10} tickFormatter={value => `$${Number(value).toFixed(0)}`} />
                  <Tooltip
                    contentStyle={{ background: '#0b1220', border: '1px solid #1d2b3d' }}
                    labelFormatter={index => `Trade #${index}`}
                    formatter={value => [money(value), 'Cumulative P&L']}
                  />
                  <Line type="monotone" dataKey="cumulative" stroke="#60d7ec" strokeWidth={2} dot={false} />
                </LineChart>
              </ResponsiveContainer>
            ) : (
              <div className="sec-empty">Close a trade to build the realized equity curve.</div>
            )}
          </article>

          <div className="monitor-grid">
            {breakdown('By symbol', 'BREAKDOWN', 'symbol', 'by_symbol')}
            {breakdown('By month', 'BREAKDOWN', 'month', 'by_month')}
            {breakdown('By entry source', 'BREAKDOWN', 'source', 'by_source')}
            {breakdown('By direction', 'BREAKDOWN', 'direction', 'by_direction')}
            {breakdown('By broker', 'BREAKDOWN', 'broker', 'by_broker')}
            {m && (data.by_tag ?? []).length > 0 && breakdown('By journal tag', 'BREAKDOWN', 'tag', 'by_tag')}
          </div>
        </>
      )}
    </>
  )
}

/* ----------------------------------------------------------- TRADE JOURNAL */

function Journal() {
  const [broker, setBroker] = useState('all')
  const [days, setDays] = useState('0')
  const [symbol, setSymbol] = useState('')
  const [tag, setTag] = useState('')
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)
  const [busy, setBusy] = useState(false)
  const [selectedKey, setSelectedKey] = useState(null)
  const [note, setNote] = useState('')
  const [tagsText, setTagsText] = useState('')
  const [rating, setRating] = useState('')
  const [saving, setSaving] = useState(false)

  const load = useCallback(async () => {
    setBusy(true)
    try {
      setData(await api(`/api/trading/journal${query({ broker, days, symbol: symbol.trim(), tag })}`))
      setError(null)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }, [broker, days, symbol, tag])

  useEffect(() => { load() }, [load])

  useEffect(() => {
    if (!selectedKey || !data) return
    const list = data.trades ?? []
    if (!list.some(trade => trade.trade_key === selectedKey)) setSelectedKey(null)
  }, [data, selectedKey])

  const trades = data?.trades ?? []
  const selected = trades.find(trade => trade.trade_key === selectedKey)

  function edit(trade) {
    setSelectedKey(trade.trade_key)
    setNote(trade.note || '')
    setTagsText((trade.tags || []).join(', '))
    setRating(trade.rating == null ? '' : String(trade.rating))
    setNotice(null)
    setError(null)
  }

  async function save() {
    if (!selectedKey) return
    setSaving(true)
    setError(null)
    setNotice(null)
    try {
      await put(`/api/trading/journal/${encodeURIComponent(selectedKey)}`, {
        note,
        tags: tagsText.split(',').map(value => value.trim()).filter(Boolean),
        rating: rating === '' ? null : Number(rating)
      })
      await load()
      setNotice(`Journal saved for ${selected?.symbol ?? 'trade'}.`)
    } catch (err) {
      setError(err.message)
    } finally {
      setSaving(false)
    }
  }

  async function remove() {
    if (!selectedKey) return
    setSaving(true)
    setError(null)
    setNotice(null)
    try {
      const key = selectedKey
      await del(`/api/trading/journal/${encodeURIComponent(key)}`)
      setSelectedKey(null)
      setNote('')
      setTagsText('')
      setRating('')
      await load()
      setNotice('Journal entry deleted.')
    } catch (err) {
      setError(err.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <article className="panel">
        <div className="panel-head">
          <div><span className="eyebrow">REVIEW</span><h3>Trade journal</h3></div>
          <button type="button" className="ghost-btn" onClick={load} disabled={busy}>
            <RefreshCw size={12} /> {busy ? 'LOADING...' : 'REFRESH'}
          </button>
        </div>
        <div className="tr-form">
          <BrokerPeriod broker={broker} setBroker={setBroker} days={days} setDays={setDays} />
          <Field label="SYMBOL">
            <input value={symbol} onChange={e => setSymbol(e.target.value)} placeholder="All symbols" spellCheck="false" />
          </Field>
          <Field label="TAG">
            <select value={tag} onChange={e => setTag(e.target.value)}>
              <option value="">All tags</option>
              {(data?.tags ?? []).map(name => <option key={name} value={name}>{name}</option>)}
            </select>
          </Field>
        </div>
        {data?.note && <p className="muted tr-note">{data.note}</p>}
      </article>

      {error && <div className="health-banner red sec-gap"><TriangleAlert size={16} /> <span>{error}</span></div>}
      {notice && <div className="health-banner green sec-gap"><CircleCheck size={16} /> <span>{notice}</span></div>}

      <article className="panel">
        <div className="panel-head">
          <div><span className="eyebrow">CLOSED TRADES</span><h3>Round trips from the ledger</h3></div>
          <span className="muted">{data ? `${trades.length} of ${data.total} shown` : 'Loading...'}</span>
        </div>
        <Table
          empty="No closed trades match these filters."
          rows={trades.map(trade => ({ ...trade, key: trade.trade_key }))}
          columns={[
            { label: 'EXIT', w: '1.3fr', render: t => when(t.exit_at) },
            { label: 'SYMBOL', w: '.8fr', render: t => <b>{t.symbol}</b> },
            { label: 'DIR', w: '.6fr', cls: t => (t.direction === 'long' ? 'green' : 'amber'), render: t => t.direction.toUpperCase() },
            { label: 'QTY', w: '.5fr', render: t => t.qty },
            { label: 'ENTRY PX', w: '.8fr', render: t => num(t.entry_price, t.entry_price < 1 ? 4 : 2) },
            { label: 'EXIT PX', w: '.8fr', render: t => num(t.exit_price, t.exit_price < 1 ? 4 : 2) },
            { label: 'P&L', w: '1.2fr', cls: t => tone(t.pnl), render: t => `${money(t.pnl)} (${num(t.pnl_pct)}%)` },
            { label: 'R', w: '.5fr', cls: t => tone(t.r_multiple), render: t => (t.r_multiple == null ? '—' : num(t.r_multiple)) },
            { label: 'HOLD', w: '.6fr', render: t => hold(t.hold_seconds) },
            { label: 'JOURNAL', w: '1.5fr', render: t => (t.has_note
              ? [t.rating != null ? `${t.rating}/5` : null, (t.tags || []).join(', '), t.note ? 'note' : null].filter(Boolean).join(' · ')
              : '—') },
            { label: '', w: '.8fr', render: t => (
              <button type="button" className="ghost-btn" onClick={() => edit(t)}>
                {t.trade_key === selectedKey ? 'EDITING' : 'OPEN'}
              </button>
            ) }
          ]}
        />
      </article>

      {selected && (
        <article className="panel">
          <div className="panel-head">
            <div>
              <span className="eyebrow">JOURNAL ENTRY</span>
              <h3>{selected.symbol} · {selected.direction.toUpperCase()} · {money(selected.pnl)}</h3>
            </div>
            <span className="muted">
              {when(selected.entry_at)} → {selected.exit_at ? when(selected.exit_at) : '—'}
              {selected.estimated ? ' · ESTIMATED P&L' : ''}
            </span>
          </div>
          <div className="tr-journal-form">
            <Field label="NOTE">
              <textarea
                rows={4}
                maxLength={2000}
                value={note}
                onChange={e => setNote(e.target.value)}
                placeholder="Setup, entry and exit reasoning, what to repeat or avoid."
              />
            </Field>
            <Field label="TAGS (COMMA SEPARATED)">
              <input value={tagsText} onChange={e => setTagsText(e.target.value)} placeholder="breakout, pullback, mistake" />
            </Field>
            <Field label="RATING">
              <select value={rating} onChange={e => setRating(e.target.value)}>
                <option value="">Unrated</option>
                {[1, 2, 3, 4, 5].map(value => <option key={value} value={value}>{value} / 5</option>)}
              </select>
            </Field>
          </div>
          <div className="tr-actions">
            <button type="button" className="ghost-btn" onClick={save} disabled={saving}>
              {saving ? 'SAVING...' : 'SAVE JOURNAL'}
            </button>
            <button type="button" className="ghost-btn" onClick={remove} disabled={saving}>DELETE ENTRY</button>
            <button type="button" className="ghost-btn" onClick={() => setSelectedKey(null)}>CANCEL</button>
          </div>
        </article>
      )}
    </>
  )
}
