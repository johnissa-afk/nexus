function decodeBase64Url(value) {
  const padded = value + '='.repeat((4 - (value.length % 4)) % 4)
  const base64 = padded.replace(/-/g, '+').replace(/_/g, '/')
  const binary = atob(base64)
  return Uint8Array.from(binary, char => char.charCodeAt(0))
}

function encodeBase64Url(bytes) {
  let binary = ''
  const view = new Uint8Array(bytes)

  for (let index = 0; index < view.length; index += 1) {
    binary += String.fromCharCode(view[index])
  }

  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

export function supportsWindowsHello() {
  return Boolean(
    typeof window !== 'undefined' &&
    window.PublicKeyCredential &&
    navigator.credentials?.create &&
    navigator.credentials?.get
  )
}

function creationOptions(options) {
  return {
    ...options,
    challenge: decodeBase64Url(options.challenge),
    user: {
      ...options.user,
      id: decodeBase64Url(options.user.id)
    },
    excludeCredentials: (options.excludeCredentials || []).map(item => ({
      ...item,
      id: decodeBase64Url(item.id)
    }))
  }
}

function requestOptions(options) {
  return {
    ...options,
    challenge: decodeBase64Url(options.challenge),
    allowCredentials: (options.allowCredentials || []).map(item => ({
      ...item,
      id: decodeBase64Url(item.id)
    }))
  }
}

function serializeCreation(credential) {
  return {
    id: credential.id,
    rawId: encodeBase64Url(credential.rawId),
    type: credential.type,
    authenticatorAttachment: credential.authenticatorAttachment || undefined,
    clientExtensionResults: credential.getClientExtensionResults?.() || {},
    response: {
      clientDataJSON: encodeBase64Url(credential.response.clientDataJSON),
      attestationObject: encodeBase64Url(credential.response.attestationObject),
      transports: credential.response.getTransports?.() || []
    }
  }
}

function serializeAssertion(credential) {
  return {
    id: credential.id,
    rawId: encodeBase64Url(credential.rawId),
    type: credential.type,
    authenticatorAttachment: credential.authenticatorAttachment || undefined,
    clientExtensionResults: credential.getClientExtensionResults?.() || {},
    response: {
      clientDataJSON: encodeBase64Url(credential.response.clientDataJSON),
      authenticatorData: encodeBase64Url(credential.response.authenticatorData),
      signature: encodeBase64Url(credential.response.signature),
      userHandle: credential.response.userHandle
        ? encodeBase64Url(credential.response.userHandle)
        : null
    }
  }
}

export function helloError(error) {
  if (error?.name === 'NotAllowedError') {
    return 'Windows Hello was cancelled or timed out.'
  }

  if (error?.name === 'SecurityError') {
    return 'Windows Hello needs http://localhost:5173. Open that address instead of 127.0.0.1.'
  }

  if (error?.name === 'InvalidStateError') {
    return 'This Windows Hello credential is already registered.'
  }

  if (error?.name === 'NotSupportedError') {
    return 'This browser cannot use Windows Hello.'
  }

  return error?.message || 'Windows Hello failed. Try again.'
}

async function readJson(response) {
  return response.json().catch(() => ({}))
}

export async function registerWindowsHello(label = 'Windows Hello') {
  const started = await fetch('/api/auth/webauthn/register/options', {
    method: 'POST'
  })
  const options = await readJson(started)

  if (!started.ok) {
    throw new Error(options.detail || 'Could not start Windows Hello setup.')
  }

  let credential

  try {
    credential = await navigator.credentials.create({
      publicKey: creationOptions(options.options)
    })
  } catch (error) {
    throw new Error(helloError(error))
  }

  if (!credential) throw new Error('Windows Hello returned no credential.')

  const verified = await fetch('/api/auth/webauthn/register/verify', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      challenge_id: options.challenge_id,
      credential: serializeCreation(credential),
      label
    })
  })
  const result = await readJson(verified)

  if (!verified.ok) {
    throw new Error(result.detail || 'Windows Hello registration failed.')
  }

  return result.credentials || []
}

export async function loginWithWindowsHello() {
  const started = await fetch('/api/auth/webauthn/login/options')
  const options = await readJson(started)

  if (!started.ok) {
    throw new Error(options.detail || 'Windows Hello is not available.')
  }

  let credential

  try {
    credential = await navigator.credentials.get({
      publicKey: requestOptions(options.options)
    })
  } catch (error) {
    throw new Error(helloError(error))
  }

  if (!credential) throw new Error('Windows Hello returned no credential.')

  const verified = await fetch('/api/auth/webauthn/login/verify', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      challenge_id: options.challenge_id,
      credential: serializeAssertion(credential)
    })
  })
  const result = await readJson(verified)

  if (!verified.ok) {
    throw new Error(result.detail || 'Windows Hello sign-in failed.')
  }

  return result
}
