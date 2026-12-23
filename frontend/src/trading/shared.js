import { apiFetch } from '../api'

export const TABS = ['MARKET', 'TRADE', 'AUTO', 'BACKTEST', 'ANALYTICS', 'JOURNAL', 'RISK & MODE']
export const BROKER_LABEL = { all: 'ALL BROKERS', sim: 'SIMULATOR', alpaca_paper: 'ALPACA PAPER', alpaca_live: 'ALPACA LIVE' }
export const PERIODS = [['0', 'All time'], ['30', 'Last 30 days'], ['90', 'Last 90 days'], ['365', 'Last year']]
export const AUTO_PARAM_DEFAULTS = {
  sma_cross: { fast: 20, slow: 50 },
  sma_trend: { fast: 20, slow: 50, trend: 200 },
  rsi_reversion: { period: 14, low: 30, high: 70 }
}
export const AUTO_MARKET_DEFAULTS = { market_filter: false, market_symbol: 'SPY', market_sma: 200 }
export const MODE_LABEL = { sim: 'SIMULATOR', alpaca_paper: 'ALPACA PAPER', alpaca_live: 'LIVE · REAL MONEY' }
export const COIN_TICKERS = ['BTC', 'ETH', 'XRP', 'DOGE', 'SOL', 'ADA', 'LTC', 'BNB', 'DOT', 'AVAX', 'SHIB', 'MATIC', 'LINK', 'TRX']
export const COIN_TYPOS = { DODGE: 'DOGE' }
export const MODE_CLASS = { sim: 'cyan', alpaca_paper: 'amber', alpaca_live: 'red' }

export const money = value =>
  value == null ? '—' : Number(value).toLocaleString(undefined, { style: 'currency', currency: 'USD' })
export const num = (value, digits = 2) => (value == null ? '—' : Number(value).toFixed(digits))
export const tone = value => (value > 0 ? 'green' : value < 0 ? 'red' : '')

export async function api(path, options) {
  const response = await apiFetch(path, options)
  const payload = await response.json().catch(() => ({}))

  if (!response.ok) {
    const detail = payload.detail
    throw new Error(typeof detail === 'string' ? detail : 'Request failed.')
  }

  return payload
}

export const post = (path, body) =>
  api(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body ?? {})
  })

export const put = (path, body) =>
  api(path, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  })

export const del = path => api(path, { method: 'DELETE' })

export const hold = seconds => {
  if (seconds == null) return '—'
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`
  if (seconds < 86400) return `${(seconds / 3600).toFixed(1)}h`
  return `${(seconds / 86400).toFixed(1)}d`
}

export const when = value =>
  value == null ? '—' : new Date(value).toLocaleString(undefined, {
    month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'
  })

export function query(params) {
  const search = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value !== '' && value != null) search.set(key, value)
  })
  const text = search.toString()
  return text ? `?${text}` : ''
}
