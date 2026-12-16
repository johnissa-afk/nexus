import { apiFetch } from './api'

export async function confirmAndExecute(item, onResult) {
  let target = item.target || ''

  if (item.action === 'qa_scan' && !target) {
    target = window.prompt('Enter the http:// or https:// URL you are authorized to test:', '') || ''

    if (!target.trim()) return null
  }

  const previewResponse = await apiFetch('/api/jarvis/actions/preview', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      action: item.action,
      automation_id: item.automation_id || null,
      target: target || null
    })
  })
  const previewData = await previewResponse.json()

  if (!previewResponse.ok) {
    throw new Error(previewData.detail || 'Could not prepare that action.')
  }

  const preview = previewData.preview
  const answer = window.prompt(
    `${preview.title}\n\n${preview.description}\n\n` +
    `Type ${preview.confirm} to confirm.`,
    ''
  )

  if (answer === null) return null

  const response = await apiFetch('/api/jarvis/execute', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      action: preview.action,
      automation_id: preview.automation_id,
      target: preview.target || target || null,
      confirm: answer
    })
  })
  const data = await response.json()

  if (!response.ok) {
    throw new Error(data.detail || 'The action did not run.')
  }

  onResult?.(`JARVIS action completed — ${data.title}\n\n${data.output}`)
  return data
}
