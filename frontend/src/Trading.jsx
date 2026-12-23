import { useCallback, useEffect, useState } from 'react'
import {
  CircleCheck, OctagonAlert, ShieldAlert, TrendingUp, TriangleAlert
} from 'lucide-react'

import { MODE_CLASS, MODE_LABEL, TABS, api, money, post, tone } from './trading/shared'
import Market from './trading/Market'
import Trade from './trading/Trade'
import Auto from './trading/Auto'
import Backtest from './trading/Backtest'
import Analytics from './trading/Analytics'
import Journal from './trading/Journal'
import RiskMode from './trading/RiskMode'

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
