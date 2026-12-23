import { useCallback, useEffect, useState } from 'react'
import {
  CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis
} from 'recharts'
import { RefreshCw, TriangleAlert } from 'lucide-react'

import { api, hold, money, num, query, tone } from './shared'
import { BrokerPeriod, Table } from './ui'

export default function Analytics() {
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
