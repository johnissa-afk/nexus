import { BROKER_LABEL, PERIODS } from './shared'

export function Field({ label, children }) {
  return (
    <label className="tr-field">
      <span>{label}</span>
      {children}
    </label>
  )
}

export function Table({ columns, rows, empty }) {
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

export function Guards({ status }) {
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

export function BrokerPeriod({ broker, setBroker, days, setDays }) {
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
