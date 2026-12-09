// Calls of the customer's own pages. The browser is signed in by the cookie of the login, so no token is sent.
const API_BASE_URL = (import.meta.env?.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')

/** A path of the api as an address the browser can open, for a link. */
export const apiAddress = (path) => `${API_BASE_URL}${path}`

export class CustomerError extends Error {
  constructor(message, status) {
    super(message)
    this.status = status
  }
}

const OFFLINE = 'We could not reach the server. Please try again in a moment.'
const FAILED = 'Something went wrong. Please try again.'

/** Whether the login is set up, and whether this browser is signed in. */
export async function authStatus() {
  try {
    const response = await fetch(`${API_BASE_URL}/api/auth/status`)
    if (!response.ok) return { configured: false, signed_in: false }
    return await response.json()
  } catch {
    return { configured: false, signed_in: false }
  }
}

export async function signOut() {
  try {
    await fetch(`${API_BASE_URL}/api/auth/logout`, { method: 'POST' })
  } catch {
    // The cookie ends by itself when it is old.
  }
}

async function call(method, path, body) {
  let response
  try {
    response = await fetch(`${API_BASE_URL}/api${path}`, {
      method,
      headers: { 'Content-Type': 'application/json' },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    })
  } catch {
    throw new CustomerError(OFFLINE, 0)
  }
  let data = null
  try {
    data = await response.json()
  } catch {
    // An answer with no body is fine for some errors.
  }
  if (!response.ok) {
    throw new CustomerError(typeof data?.detail === 'string' ? data.detail : FAILED, response.status)
  }
  return data
}

const draft = (workspaceId, taskId) => `/workspaces/${workspaceId}/drafts/${encodeURIComponent(taskId)}`

export const customerApi = {
  me: () => call('GET', '/me'),
  home: (workspaceId) => call('GET', `/workspaces/${workspaceId}/home`),
  draft: (workspaceId, taskId) => call('GET', draft(workspaceId, taskId)),
  approve: (workspaceId, taskId, version) => call('POST', `${draft(workspaceId, taskId)}/approve`, { version }),
  reject: (workspaceId, taskId, version, reason) => call('POST', `${draft(workspaceId, taskId)}/reject`, { version, reason }),
  done: (workspaceId, taskId) => call('POST', `/workspaces/${workspaceId}/tickets/${encodeURIComponent(taskId)}/done`),
  addFact: (workspaceId, taskId, version, need, value) => call('POST', `${draft(workspaceId, taskId)}/facts`, { version, need, value }),
  askForChanges: (workspaceId, taskId, version, reason) => call('POST', `${draft(workspaceId, taskId)}/changes`, { version, reason }),
}

export const MESSAGES = { OFFLINE, FAILED }
