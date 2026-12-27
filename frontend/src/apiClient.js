// Centralized in-memory CSRF & same-origin API helper.
// Never stores session tokens or passwords in localStorage or sessionStorage.

let inMemoryCsrfToken = ''
let sessionExpiredHandler = null

export function setCsrfToken(token) {
  inMemoryCsrfToken = typeof token === 'string' ? token : ''
}

export function getCsrfToken() {
  return inMemoryCsrfToken
}

export function clearAuthState() {
  inMemoryCsrfToken = ''
}

export function setSessionExpiredHandler(handler) {
  sessionExpiredHandler = typeof handler === 'function' ? handler : null
}

const STATE_CHANGING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

export async function apiFetch(url, options = {}) {
  const method = (options.method || 'GET').toUpperCase()
  const headers = new Headers(options.headers || {})

  if (STATE_CHANGING_METHODS.has(method) && inMemoryCsrfToken) {
    headers.set('X-CSRF-Token', inMemoryCsrfToken)
  }

  const response = await fetch(url, {
    ...options,
    method,
    headers,
    credentials: 'same-origin',
  })

  if (
    response.status === 401 &&
    !url.startsWith('/api/ops/auth/login') &&
    !url.startsWith('/api/ops/auth/me') &&
    !url.startsWith('/api/ops/auth/logout') &&
    sessionExpiredHandler
  ) {
    clearAuthState()
    sessionExpiredHandler()
  }

  return response
}
