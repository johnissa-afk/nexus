import { useState } from 'react'
import { CircleCheck, TriangleAlert } from 'lucide-react'

import { MODE_LABEL, money, num, post, tone } from './shared'
import { Field, Guards, Table } from './ui'

const BLANK_ORDER = {
  symbol: '', asset: 'stock', side: 'buy', intent: 'open', qty: '1',
  type: 'market', limit_price: '', stop_loss: '', take_profit: ''
}

export default function Trade({ status, run, setError }) {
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
