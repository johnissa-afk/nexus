import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Bot, Database, Workflow, ShieldCheck, ScanSearch, TrendingUp, Monitor,
  Plus, RefreshCw, Search, MessageSquare, ShieldAlert, ArrowRight
} from 'lucide-react'

import { apiFetch } from './api'

const MODULES = [
  { view: 'overview', label: 'Overview / JARVIS', hint: 'Chat, briefing, backups', icon: Bot, keywords: 'home chat jarvis briefing' },
  { view: 'automations', label: 'Automation', hint: 'Schedules and runs', icon: Workflow, keywords: 'jobs schedule cron' },
  { view: 'security', label: 'Cybersecurity', hint: 'Findings, devices, scans', icon: ShieldCheck, keywords: 'network ports devices' },
  { view: 'qa', label: 'AI QA Scanner', hint: 'Site quality scans', icon: ScanSearch, keywords: 'website audit quality' },
  { view: 'trading', label: 'Trading Intelligence', hint: 'Portfolio, orders, backtests', icon: TrendingUp, keywords: 'market stocks alpaca' },
  { view: 'monitor', label: 'System Monitor', hint: 'CPU, memory, disks', icon: Monitor, keywords: 'system health performance' }
]

const MAX_PER_GROUP = 6

function shortDate(value) {
  if (!value) return ''

  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? ''
    : date.toLocaleString(undefined, {
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
      })
}

function downloadDatabase() {
  const link = document.createElement('a')
  link.href = '/api/backup/database'
  link.download = ''
  document.body.appendChild(link)
  link.click()
  link.remove()
}

export default function CommandPalette({
  open,
  onClose,
  onNavigate,
  onNewChat,
  onOpenConversation,
  onProbe,
  onBackup
}) {
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const [remote, setRemote] = useState({ conversations: [], findings: [], orders: [] })
  const [loading, setLoading] = useState(false)
  const inputRef = useRef(null)
  const panelRef = useRef(null)

  useEffect(() => {
    if (!open) return

    setQuery('')
    setActive(0)
    const frame = requestAnimationFrame(() => inputRef.current?.focus())

    const controller = new AbortController()
    setLoading(true)

    async function load(url, fallback) {
      try {
        const response = await apiFetch(url, { signal: controller.signal })

        if (!response.ok) return fallback

        return await response.json()
      } catch {
        return fallback
      }
    }

    Promise.all([
      load('/api/conversations', { conversations: [] }),
      load('/api/security/findings?status=open', { findings: [] }),
      load('/api/trading/orders?limit=12', { orders: [] })
    ]).then(([conversations, findings, orders]) => {
      if (controller.signal.aborted) return

      setRemote({
        conversations: conversations.conversations ?? [],
        findings: findings.findings ?? [],
        orders: orders.orders ?? []
      })
      setLoading(false)
    })

    return () => {
      cancelAnimationFrame(frame)
      controller.abort()
    }
  }, [open])

  const results = useMemo(() => {
    const q = query.trim().toLowerCase()

    function matches(...parts) {
      return !q || parts.filter(Boolean).join(' ').toLowerCase().includes(q)
    }

    const items = []

    for (const module of MODULES) {
      if (!matches(module.label, module.hint, module.keywords)) continue
      items.push({
        group: 'Go to',
        label: module.label,
        hint: module.hint,
        icon: module.icon,
        run: () => onNavigate(module.view)
      })
    }

    const actions = [
      {
        label: 'New conversation',
        hint: 'Start a fresh JARVIS chat',
        icon: Plus,
        keywords: 'new chat reset',
        run: onNewChat
      },
      {
        label: 'Refresh AI provider status',
        hint: 'Probe OpenAI, Gemini, and Ollama',
        icon: RefreshCw,
        keywords: 'probe health models',
        run: onProbe
      },
      {
        label: 'Save local backup',
        hint: 'Write a timestamped SQLite snapshot',
        icon: Database,
        keywords: 'snapshot export database',
        run: onBackup
      },
      {
        label: 'Download database snapshot',
        hint: 'Save a consistent copy to Downloads',
        icon: Database,
        keywords: 'export sqlite download',
        run: downloadDatabase
      }
    ]

    for (const action of actions) {
      if (!matches(action.label, action.hint, action.keywords)) continue
      items.push({ group: 'Actions', ...action })
    }

    const conversations = remote.conversations
      .filter(item => matches(item.title, 'conversations conversation chat'))
      .slice(0, MAX_PER_GROUP)

    for (const item of conversations) {
      items.push({
        group: 'Conversations',
        label: item.title || 'Untitled conversation',
        hint: shortDate(item.updated_at),
        icon: MessageSquare,
        run: () => onOpenConversation(item.id)
      })
    }

    const findings = remote.findings
      .filter(item => matches(item.title, item.detail, item.severity, 'open findings finding'))
      .slice(0, MAX_PER_GROUP)

    for (const item of findings) {
      items.push({
        group: 'Open findings',
        label: item.title,
        hint: [item.severity, item.detail].filter(Boolean).join(' · '),
        icon: ShieldAlert,
        run: () => onNavigate('security')
      })
    }

    const orders = remote.orders
      .filter(item => matches(item.symbol, item.side, item.status, item.type, 'recent orders order'))
      .slice(0, MAX_PER_GROUP)

    for (const item of orders) {
      items.push({
        group: 'Recent orders',
        label: `${String(item.side || '').toUpperCase()} ${item.qty} ${item.symbol}`,
        hint: [item.status, item.type].filter(Boolean).join(' · '),
        icon: TrendingUp,
        run: () => onNavigate('trading')
      })
    }

    return items
  }, [query, remote, onNavigate, onNewChat, onOpenConversation, onProbe, onBackup])

  useEffect(() => {
    setActive(current => Math.min(current, Math.max(0, results.length - 1)))
  }, [results.length])

  useEffect(() => {
    if (!open) return

    const target = panelRef.current?.querySelector(`[data-index="${active}"]`)
    target?.scrollIntoView({ block: 'nearest' })
  }, [active, open])

  function choose(item) {
    if (!item) return
    item.run()
    onClose()
  }

  function handleKeyDown(event) {
    if (event.key === 'Escape') {
      event.preventDefault()
      onClose()
      return
    }

    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActive(current => (results.length ? (current + 1) % results.length : 0))
      return
    }

    if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActive(current => (
        results.length ? (current - 1 + results.length) % results.length : 0
      ))
      return
    }

    if (event.key === 'Enter') {
      event.preventDefault()
      choose(results[active])
    }
  }

  if (!open) return null

  let lastGroup = null

  return (
    <div className="palette-backdrop" onMouseDown={onClose}>
      <div
        className="palette"
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
        ref={panelRef}
        onMouseDown={event => event.stopPropagation()}
      >
        <div className="palette-input">
          <Search size={16} />
          <input
            ref={inputRef}
            value={query}
            onChange={event => {
              setQuery(event.target.value)
              setActive(0)
            }}
            onKeyDown={handleKeyDown}
            placeholder="Search modules, conversations, findings, orders..."
            aria-label="Search NEXUS"
            spellCheck="false"
          />
          <kbd>ESC</kbd>
        </div>

        <div className="palette-results" role="listbox" aria-label="Results">
          {results.length === 0 && (
            <div className="palette-empty">
              {loading ? 'Loading recent items...' : 'No matches. Try a module, symbol, or keyword.'}
            </div>
          )}

          {results.map((item, index) => {
            const Icon = item.icon
            const showGroup = item.group !== lastGroup
            lastGroup = item.group

            return (
              <div key={`${item.group}-${item.label}-${index}`}>
                {showGroup && <div className="palette-group-label">{item.group}</div>}
                <button
                  type="button"
                  role="option"
                  aria-selected={index === active}
                  data-index={index}
                  className={`palette-item ${index === active ? 'active' : ''}`}
                  onMouseEnter={() => setActive(index)}
                  onClick={() => choose(item)}
                >
                  <span className="palette-icon"><Icon size={14} /></span>
                  <span className="palette-copy">
                    <b>{item.label}</b>
                    {item.hint && <small>{item.hint}</small>}
                  </span>
                  {index === active && <ArrowRight size={13} className="palette-go" />}
                </button>
              </div>
            )
          })}
        </div>

        <div className="palette-footer">
          <span><kbd>↑</kbd><kbd>↓</kbd> navigate</span>
          <span><kbd>↵</kbd> open</span>
          <span><kbd>esc</kbd> close</span>
          <span className="palette-count">
            {loading ? 'LOADING' : `${results.length} RESULT${results.length === 1 ? '' : 'S'}`}
          </span>
        </div>
      </div>
    </div>
  )
}
