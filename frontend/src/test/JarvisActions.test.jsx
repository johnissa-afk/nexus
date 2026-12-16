import { afterEach, describe, expect, it, vi } from 'vitest'

import { confirmAndExecute } from '../jarvisConfirm'

function preview(body) {
  return {
    ok: true,
    status: 200,
    json: async () => ({ preview: body, confirmation_required: true })
  }
}

function executed(body) {
  return { ok: true, status: 200, json: async () => body }
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('JARVIS action confirmation', () => {
  it('previews first and sends the typed phrase only after confirmation', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(preview({
        action: 'backup_verify',
        automation_id: null,
        title: 'Verify the newest backup',
        description: 'Integrity-check and test-restore.',
        confirm: 'VERIFY',
        target: ''
      }))
      .mockResolvedValueOnce(executed({
        title: 'Verify the newest backup',
        output: 'Backup verified.'
      }))
    vi.stubGlobal('fetch', fetchMock)
    const prompt = vi.spyOn(window, 'prompt').mockReturnValue('VERIFY')
    const onResult = vi.fn()

    const result = await confirmAndExecute({ action: 'backup_verify' }, onResult)

    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(fetchMock.mock.calls[0][0]).toContain('/api/jarvis/actions/preview')
    expect(fetchMock.mock.calls[1][0]).toContain('/api/jarvis/execute')
    expect(prompt.mock.calls[0][0]).toContain('Type VERIFY to confirm')

    const body = JSON.parse(fetchMock.mock.calls[1][1].body)
    expect(body.confirm).toBe('VERIFY')
    expect(body.action).toBe('backup_verify')

    expect(result.output).toBe('Backup verified.')
    expect(onResult).toHaveBeenCalledWith(expect.stringContaining('Backup verified.'))
  })

  it('does nothing when the confirmation prompt is cancelled', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(preview({
      action: 'backup',
      automation_id: null,
      title: 'Save a local backup',
      description: 'Write a snapshot.',
      confirm: 'BACKUP',
      target: ''
    }))
    vi.stubGlobal('fetch', fetchMock)
    vi.spyOn(window, 'prompt').mockReturnValue(null)

    const result = await confirmAndExecute({ action: 'backup' })

    expect(result).toBeNull()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('asks for an authorized URL before previewing a QA scan', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(preview({
        action: 'qa_scan',
        automation_id: null,
        title: 'Run an authorized QA scan',
        description: 'Passive scan.',
        confirm: 'SCAN',
        target: 'https://example.com'
      }))
      .mockResolvedValueOnce(executed({
        title: 'Run an authorized QA scan',
        output: 'Scan started.'
      }))
    vi.stubGlobal('fetch', fetchMock)
    const prompt = vi.spyOn(window, 'prompt')
      .mockReturnValueOnce('https://example.com')
      .mockReturnValueOnce('SCAN')

    await confirmAndExecute({ action: 'qa_scan' })

    const previewBody = JSON.parse(fetchMock.mock.calls[0][1].body)
    expect(previewBody.target).toBe('https://example.com')
    expect(prompt.mock.calls[0][0]).toContain('authorized to test')
  })
})
