import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import Automations from '../Automations'
import QAScanner from '../QAScanner'
import Security from '../Security'
import SystemMonitor from '../SystemMonitor'
import Trading from '../Trading'

// Recharts needs layout APIs that jsdom does not implement. These smoke tests
// only care that each module mounts and consumes its API data.
vi.mock('recharts', async () => {
  const React = await import('react')
  const Box = ({ children }) => React.createElement('div', null, children)
  const Empty = () => null

  return {
    ResponsiveContainer: Box,
    LineChart: Box,
    AreaChart: Box,
    Line: Empty,
    Area: Empty,
    XAxis: Empty,
    YAxis: Empty,
    CartesianGrid: Empty,
    Tooltip: Empty,
    Legend: Empty
  }
})

function response(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

function installFetch(routes) {
  const fetchMock = vi.fn(async input => {
    const raw = typeof input === 'string' ? input : input?.url || ''
    const path = raw.split('?')[0]

    const entries = Object.entries(routes).sort(
      ([left], [right]) => right.length - left.length
    )

    for (const [route, body] of entries) {
      if (path === route || path.startsWith(`${route}/`)) {
        return response(typeof body === 'function' ? body(path) : body)
      }
    }

    throw new Error(`Unexpected request: ${raw}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('dashboard module smoke tests', () => {
  it('renders Trading with account and mode data', async () => {
    installFetch({
      '/api/trading/status': {
        mode: 'sim',
        market_open: false,
        kill: { engaged: false },
        account: { equity: 10000, cash: 10000, day_pnl: 0 },
        limits: {},
        positions: [],
        auto: { enabled: false }
      },
      '/api/trading/watchlist': { quotes: [] }
    })

    render(<Trading />)

    expect(await screen.findByRole('heading', { name: 'Trading' })).toBeInTheDocument()
    expect(await screen.findByText('SIMULATOR')).toBeInTheDocument()
  })

  it('explains why orders and live trading are blocked', async () => {
    installFetch({
      '/api/trading/status': {
        mode: 'sim',
        market_open: false,
        kill: { engaged: true, reason: 'Daily loss limit reached' },
        account: { equity: 10000, cash: 10000, day_pnl: 0 },
        limits: { daily_loss_pct: 2, max_orders_per_day: 20 },
        positions: [],
        auto: { enabled: false },
        guards: {
          live: {
            ready: false,
            active: false,
            confirmation: 'ENABLE LIVE TRADING',
            checks: [
              {
                key: 'flag',
                label: 'TRADING_LIVE_ENABLED=true in backend/.env',
                ok: false,
                detail: 'Set TRADING_LIVE_ENABLED=true and restart the backend.'
              },
              {
                key: 'keys',
                label: 'Alpaca live API keys configured',
                ok: false,
                detail: 'Set ALPACA_LIVE_KEY_ID and ALPACA_LIVE_SECRET in backend/.env.'
              }
            ]
          },
          orders: {
            allowed: false,
            blockers: ['Kill switch is engaged (Daily loss limit reached).'],
            orders_today: 3,
            max_orders_per_day: 20,
            confirmation: null
          },
          auto: {
            enabled: false,
            allowed: false,
            blockers: ['Release the kill switch first.'],
            confirmation: null
          }
        }
      },
      '/api/trading/watchlist': { quotes: [] }
    })

    render(<Trading />)
    fireEvent.click(await screen.findByRole('button', { name: 'TRADE' }))

    expect(await screen.findByRole('heading', { name: 'Trading guardrails' })).toBeInTheDocument()
    expect(screen.getByText(/Kill switch is engaged/)).toBeInTheDocument()
    expect(screen.getByText(/TRADING_LIVE_ENABLED=true/)).toBeInTheDocument()
    expect(screen.getByText('3 / 20')).toBeInTheDocument()
  })

  it('offers the SMA trend backtest strategy and sends its trend parameter', async () => {
    const fetchMock = installFetch({
      '/api/trading/status': {
        mode: 'sim',
        market_open: false,
        kill: { engaged: false },
        account: { equity: 10000, cash: 10000, day_pnl: 0 },
        limits: {},
        positions: [],
        auto: { enabled: false }
      },
      '/api/trading/watchlist': { quotes: [] },
      '/api/trading/backtest': {
        verdict: 'Inconclusive',
        reason: 'Positive after costs but not proven.',
        checks: [],
        note: '',
        symbols: [{
          symbol: 'SPY',
          in_sample: { total_return_pct: 4.2, profit_factor: 1.3, trades: 12 },
          out_of_sample: { total_return_pct: 1.1, profit_factor: 1.1, trades: 5, max_drawdown_pct: 2.5 },
          buy_hold_oos_pct: 0.9
        }]
      }
    })

    render(<Trading />)
    fireEvent.click(await screen.findByRole('button', { name: 'BACKTEST' }))

    const strategy = await screen.findByLabelText('STRATEGY')
    expect(screen.queryByLabelText('TREND (SMA)')).not.toBeInTheDocument()

    fireEvent.change(strategy, { target: { value: 'sma_trend' } })
    expect(screen.getByLabelText('TREND (SMA)')).toHaveValue('200')

    const marketFilter = screen.getByRole('checkbox', { name: /Market filter/i })
    expect(marketFilter).not.toBeChecked()
    expect(screen.queryByLabelText('MARKET SYMBOL')).not.toBeInTheDocument()

    fireEvent.click(marketFilter)
    expect(screen.getByLabelText('MARKET SYMBOL')).toHaveValue('SPY')
    expect(screen.getByLabelText('MARKET SMA')).toHaveValue('200')
    fireEvent.change(screen.getByLabelText('MARKET SYMBOL'), { target: { value: 'qqq' } })
    fireEvent.change(screen.getByLabelText('MARKET SMA'), { target: { value: '150' } })

    fireEvent.click(screen.getByRole('button', { name: /RUN BACKTEST/i }))
    expect(await screen.findByText('Verdict: Inconclusive')).toBeInTheDocument()

    const call = fetchMock.mock.calls.find(([input]) => String(input).includes('/api/trading/backtest'))
    expect(call).toBeTruthy()
    const body = JSON.parse(call[1].body)
    expect(body.strategy).toBe('sma_trend')
    expect(body.params).toEqual({ fast: 20, slow: 50, trend: 200 })
    expect(body.market_filter).toBe(true)
    expect(body.market_symbol).toBe('QQQ')
    expect(body.market_sma).toBe(150)
  })

  it('lets the auto-trader use the SMA trend strategy with default trend parameters', async () => {
    const fetchMock = installFetch({
      '/api/trading/status': {
        mode: 'sim',
        market_open: false,
        kill: { engaged: false },
        account: { equity: 10000, cash: 10000, day_pnl: 0 },
        limits: {},
        positions: [],
        auto: {
          enabled: false,
          config: {
            strategy: 'sma_cross',
            params: { fast: 20, slow: 50 },
            symbols: ['SPY'],
            allow_short: false,
            atr_mult: 2,
            reward_risk: 2
          }
        }
      },
      '/api/trading/watchlist': { quotes: [] },
      '/api/trading/auto': { auto: {}, log: [] },
      '/api/trading/auto/config': {
        strategy: 'sma_trend',
        params: { fast: 20, slow: 50, trend: 200 },
        symbols: ['SPY']
      }
    })

    render(<Trading />)
    fireEvent.click(await screen.findByRole('button', { name: 'AUTO' }))

    const strategy = await screen.findByLabelText('STRATEGY')
    expect(screen.queryByLabelText('TREND')).not.toBeInTheDocument()

    fireEvent.change(strategy, { target: { value: 'sma_trend' } })
    expect(screen.getByLabelText('FAST')).toHaveValue('20')
    expect(screen.getByLabelText('SLOW')).toHaveValue('50')
    expect(screen.getByLabelText('TREND')).toHaveValue('200')

    const marketFilter = screen.getByRole('checkbox', { name: /Market filter/i })
    expect(marketFilter).not.toBeChecked()
    expect(screen.queryByLabelText('MARKET SYMBOL')).not.toBeInTheDocument()

    fireEvent.click(marketFilter)
    expect(screen.getByLabelText('MARKET SYMBOL')).toHaveValue('SPY')
    expect(screen.getByLabelText('MARKET SMA')).toHaveValue('200')
    fireEvent.change(screen.getByLabelText('MARKET SYMBOL'), { target: { value: 'QQQ' } })
    fireEvent.change(screen.getByLabelText('MARKET SMA'), { target: { value: '150' } })

    fireEvent.click(screen.getByRole('button', { name: 'SAVE' }))
    expect(await screen.findByText('Auto-trader configuration saved.')).toBeInTheDocument()

    const call = fetchMock.mock.calls.find(
      ([input, init]) => String(input).includes('/api/trading/auto/config') && init?.method === 'PUT'
    )
    expect(call).toBeTruthy()
    const body = JSON.parse(call[1].body)
    expect(body.strategy).toBe('sma_trend')
    expect(body.params).toEqual({ fast: 20, slow: 50, trend: 200 })
    expect(body.market_filter).toBe(true)
    expect(body.market_symbol).toBe('QQQ')
    expect(body.market_sma).toBe(150)
  })

  it('renders Automations with the engine state', async () => {
    installFetch({
      '/api/automations': {
        automations: [],
        engine_enabled: true,
        stats: { enabled: 0, runs: 0 },
        timezone: 'UTC+00:00'
      }
    })

    render(<Automations />)

    expect(await screen.findByRole('heading', { name: 'Automation' })).toBeInTheDocument()
    expect(await screen.findByText(/0 ENABLED/)).toBeInTheDocument()
  })

  it('renders Security with an empty overview', async () => {
    installFetch({
      '/api/security': {
        open_counts: { high: 0, medium: 0, low: 0, info: 0 },
        open_total: 0,
        device_count: 0,
        untrusted_devices: 0,
        last_scan: null,
        latest: null
      },
      '/api/security/findings': { findings: [] },
      '/api/security/devices': { devices: [] },
      '/api/security/runs': { runs: [] }
    })

    render(<Security />)

    expect(await screen.findByRole('heading', { name: 'Cybersecurity Center' })).toBeInTheDocument()
    expect(await screen.findByText('No scan yet')).toBeInTheDocument()
  })

  it('renders the QA scanner with empty history', async () => {
    installFetch({ '/api/qa/scans': { scans: [] } })

    render(<QAScanner />)

    expect(await screen.findByRole('heading', { name: 'AI QA Scanner' })).toBeInTheDocument()
    expect(await screen.findByText(/No scans yet/i)).toBeInTheDocument()
  })

  it('renders the system monitor with a snapshot', async () => {
    installFetch({
      '/api/monitor/thresholds': {
        thresholds: {
          cpu_warn: 85,
          cpu_crit: 95,
          memory_warn: 80,
          memory_crit: 92,
          disk_warn: 80,
          disk_crit: 92
        }
      },
      '/api/monitor': {
        snapshot: {
          hostname: 'NEXUS-TEST',
          platform: 'Windows',
          uptime: 3600,
          health: { status: 'healthy', alerts: [] },
          cpu: { percent: 12.5, logical: 8, frequency_mhz: 3200, per_core: [10, 15] },
          memory: { percent: 40, used: 4 * 1024 ** 3, total: 16 * 1024 ** 3 },
          disks: [{
            mountpoint: 'C:',
            device: 'C:',
            percent: 50,
            used: 100,
            total: 200,
            free: 100
          }],
          network: { sent_per_sec: 1024, recv_per_sec: 2048 },
          processes: []
        },
        samples: []
      }
    })

    render(<SystemMonitor />)

    expect(await screen.findByRole('heading', { name: 'System Monitor' })).toBeInTheDocument()
    expect(await screen.findByText(/NEXUS-TEST/)).toBeInTheDocument()
  })
})
