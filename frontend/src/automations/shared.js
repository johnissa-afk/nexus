export const POLL_MS = 15000

export const ACTION_LABELS = {
  monitor_report: 'System report',
  chat: 'AI prompt',
  security_scan: 'Security scan',
  qa_scan: 'QA scan',
  backup: 'Local backup',
  backup_verify: 'Backup verify',
  trading_digest: 'Trading digest'
}

export const ACTION_OPTIONS = [
  { value: 'monitor_report', label: 'System report · local telemetry' },
  { value: 'chat', label: 'AI prompt · ask JARVIS' },
  { value: 'security_scan', label: 'Security scan · devices & ports' },
  { value: 'qa_scan', label: 'QA scan · authorized website' },
  { value: 'backup', label: 'Local backup · database snapshot' },
  { value: 'backup_verify', label: 'Backup verify · integrity + test restore' },
  { value: 'trading_digest', label: 'Trading digest · account summary' }
]

export const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
export const ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]

// Templates only prefill the form. The user still reviews, authorizes, and
// saves, so nothing runs without explicit approval.
export const TEMPLATES = [
  {
    key: 'daily-backup',
    name: 'Daily backup',
    description: 'Snapshot the database every night and prune old copies.',
    patch: {
      name: 'Daily backup',
      action: 'backup',
      schedule_type: 'time',
      time_of_day: '02:00',
      days_of_week: ALL_DAYS,
      prompt: '',
      target: ''
    }
  },
  {
    key: 'weekly-verify',
    name: 'Weekly backup verify',
    description: 'Verify the newest backup with a test restore each Sunday.',
    patch: {
      name: 'Weekly backup verify',
      action: 'backup_verify',
      schedule_type: 'time',
      time_of_day: '03:00',
      days_of_week: [6],
      prompt: '',
      target: ''
    }
  },
  {
    key: 'daily-security',
    name: 'Daily security scan',
    description: 'Scan ports, devices, and posture every morning and alert on changes.',
    patch: {
      name: 'Daily security scan',
      action: 'security_scan',
      schedule_type: 'time',
      time_of_day: '07:00',
      days_of_week: ALL_DAYS,
      prompt: '',
      target: ''
    }
  },
  {
    key: 'daily-report',
    name: 'Daily system report',
    description: 'Capture CPU, memory, disk, and network health every morning.',
    patch: {
      name: 'Daily system report',
      action: 'monitor_report',
      schedule_type: 'time',
      time_of_day: '08:00',
      days_of_week: ALL_DAYS,
      prompt: '',
      target: ''
    }
  },
  {
    key: 'disk-review',
    name: 'Disk cleanup review',
    description: 'Weekly disk and startup report so you can decide what to clean up.',
    patch: {
      name: 'Disk cleanup review',
      action: 'monitor_report',
      schedule_type: 'time',
      time_of_day: '09:00',
      days_of_week: [0],
      prompt: '',
      target: ''
    }
  }
]

export const INTERVALS = [
  { label: '15 min', value: 15 },
  { label: '1 hour', value: 60 },
  { label: '6 hours', value: 360 },
  { label: '1 day', value: 1440 }
]

export const CRON_PRESETS = [
  { label: 'Monthly · 1st at 09:00', value: '0 9 1 * *' },
  { label: 'Weekly · Mon 09:00', value: '0 9 * * 1' },
  { label: 'Weekdays · 08:30', value: '30 8 * * 1-5' },
  { label: 'Every 15 min', value: '*/15 * * * *' }
]

export function parseDate(value) {
  if (!value) return null

  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

export function formatWhen(value) {
  const date = parseDate(value)

  if (!date) return '—'

  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit'
  })
}

export function runDuration(run) {
  const start = parseDate(run.started_at)
  const end = parseDate(run.finished_at)

  if (!start || !end) return ''

  const ms = end.getTime() - start.getTime()

  if (!Number.isFinite(ms) || ms < 0) return ''
  if (ms < 1000) return `${ms} ms`

  return `${(ms / 1000).toFixed(1)} s`
}

export function formatRelative(value) {
  const date = parseDate(value)

  if (!date) return '—'

  const seconds = Math.round((date.getTime() - Date.now()) / 1000)
  const past = seconds < 0
  const abs = Math.abs(seconds)

  let text

  if (abs < 60) text = `${abs}s`
  else if (abs < 3600) text = `${Math.round(abs / 60)}m`
  else if (abs < 86400) text = `${Math.round(abs / 3600)}h`
  else text = `${Math.round(abs / 86400)}d`

  return past ? `${text} ago` : `in ${text}`
}

export function formatInterval(minutes) {
  if (minutes % 1440 === 0) return `${minutes / 1440}d`
  if (minutes % 60 === 0) return `${minutes / 60}h`
  return `${minutes}m`
}

export function toInputValue(date) {
  const pad = value => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function defaultRunAt() {
  const date = new Date()
  date.setDate(date.getDate() + 1)
  date.setHours(9, 0, 0, 0)
  return toInputValue(date)
}

export function formatSchedule(automation) {
  if (automation.schedule_type === 'once') {
    const when = parseDate(automation.run_at)
    const label = when
      ? when.toLocaleString(undefined, {
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
      })
      : 'no time set'

    return `once on ${label}`
  }

  if (automation.schedule_type === 'cron') {
    return `cron ${automation.cron_expression || ''}`.trim()
  }

  if (automation.schedule_type !== 'time') {
    return `every ${formatInterval(automation.interval_minutes)}`
  }

  const days = (automation.days_of_week || '0,1,2,3,4,5,6').split(',').map(Number)
  const label = days.length === 7 ? 'daily'
    : days.join() === '0,1,2,3,4' ? 'Mon–Fri'
      : days.map(day => WEEKDAYS[day]).join(', ')

  return `${label} at ${automation.time_of_day}`
}

export function statusOf(automation) {
  if (!automation.authorized) return 'draft'

  if (automation.retry_at) return 'active'

  if (
    automation.schedule_type === 'once' &&
    !automation.enabled &&
    automation.last_status === 'success'
  ) {
    const runAt = parseDate(automation.run_at)

    if (!runAt || runAt.getTime() <= Date.now()) {
      return 'done'
    }
  }

  return automation.enabled ? 'active' : 'paused'
}

export function lastRunTone(status) {
  if (status === 'success') return 'green'
  if (status === 'error') return 'red'
  if (status === 'running' || status === 'skipped') return 'amber'
  return 'muted'
}
