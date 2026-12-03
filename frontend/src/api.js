let unauthorizedHandler = null

export function setUnauthorizedHandler(handler) {
  unauthorizedHandler = handler

  return () => {
    if (unauthorizedHandler === handler) unauthorizedHandler = null
  }
}

function requestUrl(input) {
  if (typeof input === 'string') return input
  if (input instanceof URL) return input.pathname
  return input?.url || ''
}

/**
 * fetch wrapper for NEXUS API calls.
 *
 * A 401 means the local session expired or was ended; notify the app so it can
 * drop back to the login screen instead of showing stale dashboard data.
 */
export async function apiFetch(input, init) {
  const response = await fetch(input, init)
  const url = requestUrl(input)

  if (
    response.status === 401 &&
    url.startsWith('/api/') &&
    !url.startsWith('/api/auth/')
  ) {
    unauthorizedHandler?.()
  }

  return response
}
