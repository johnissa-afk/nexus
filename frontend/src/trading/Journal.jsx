import { useCallback, useEffect, useState } from 'react'
import { CircleCheck, RefreshCw, TriangleAlert } from 'lucide-react'

import { api, del, hold, money, num, put, query, tone, when } from './shared'
import { BrokerPeriod, Field, Table } from './ui'

export default function Journal() {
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
