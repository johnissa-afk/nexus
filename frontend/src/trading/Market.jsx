import { useCallback, useEffect, useState } from 'react'
import {
  CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis
} from 'recharts'
import { RefreshCw, TriangleAlert } from 'lucide-react'

import { COIN_TICKERS, COIN_TYPOS, api, money, num, post, tone } from './shared'
import { Table } from './ui'

export default function Market() {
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
