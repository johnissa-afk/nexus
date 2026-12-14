import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import QAComparison from '../QAComparison'

const REPORT = {
  url: 'https://example.com',
  score: 85,
  started_at: '2026-12-08T10:00:00+00:00'
}

const HISTORY = [
  { id: 'new1', url: 'https://example.com', status: 'done', score: 85, started_at: '2026-12-08T10:00:00+00:00' },
  { id: 'old1', url: 'https://example.com', status: 'done', score: 70, started_at: '2026-12-01T10:00:00+00:00' },
  { id: 'other', url: 'https://other.example', status: 'done', score: 90, started_at: '2026-11-01T10:00:00+00:00' },
  { id: 'run1', url: 'https://example.com', status: 'running', score: null, started_at: '2026-12-09T10:00:00+00:00' }
]

const COMPARISON = {
  previous_scan_id: 'old1',
  previous_started_at: '2026-12-01T10:00:00+00:00',
  previous_score: 70,
  current_score: 85,
  delta: 15,
  new: [
    { id: 'sec_hsts', title: 'HSTS header missing', severity: 'high', category: 'security', count: 1 }
  ],
  fixed: [
    { id: 'perf_gzip', title: 'HTML is not compressed', severity: 'low', category: 'performance', count: 2 }
  ]
}

function setup(overrides = {}) {
  const props = {
    scan: { id: 'new1', report: REPORT },
    comparison: COMPARISON,
    baseline: '',
    history: HISTORY,
    onBaselineChange: vi.fn(),
    onOpenScan: vi.fn(),
    busy: false,
    ...overrides
  }

  render(<QAComparison {...props} />)
  return props
}

describe('QAComparison', () => {
  it('lists new and fixed findings with severity and category', () => {
    setup()

    expect(screen.getByText('HSTS header missing')).toBeTruthy()
    expect(screen.getByText(/security · 1 item/)).toBeTruthy()
    expect(screen.getByText('HTML is not compressed')).toBeTruthy()
    expect(screen.getByText(/performance · 2 item/)).toBeTruthy()
    expect(screen.getByText('+15')).toBeTruthy()
  })

  it('offers only completed scans of the same site as baselines', () => {
    setup()

    const options = screen.getAllByRole('option').map(option => option.textContent)

    expect(options).toHaveLength(2)
    expect(options[0]).toMatch(/Previous scan/)
    expect(options[1]).toMatch(/score 70/)
    expect(options.join(' ')).not.toMatch(/score 85|score 90|RUNNING/)
  })

  it('opens the baseline scan and reports baseline changes', async () => {
    const user = userEvent.setup()
    const props = setup()

    await user.click(screen.getByRole('button', { name: /OPEN BASELINE/ }))
    expect(props.onOpenScan).toHaveBeenCalledWith('old1')

    await user.selectOptions(screen.getByLabelText('Baseline scan'), 'old1')
    expect(props.onBaselineChange).toHaveBeenCalledWith('old1')
  })

  it('renders legacy comparisons that only stored finding IDs', () => {
    setup({
      comparison: {
        ...COMPARISON,
        new: ['legacy_new'],
        fixed: ['legacy_fixed']
      }
    })

    expect(screen.getByText('legacy_new')).toBeTruthy()
    expect(screen.getByText('legacy_fixed')).toBeTruthy()
  })

  it('explains when no earlier scan exists', () => {
    setup({ comparison: null })

    expect(screen.getByText(/nothing to compare/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /OPEN BASELINE/ })).toBeNull()
  })
})
