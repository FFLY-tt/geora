// Calls of the admin page. The token lives only in this browser session and goes in the header of every call.
const API_BASE_URL = (import.meta.env?.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')
const TOKEN_KEY = 'geora-admin-token'

export class AdminError extends Error {
  constructor(message, status) {
    super(message)
    this.status = status
  }
}

export function savedToken() {
  try {
    return window.sessionStorage.getItem(TOKEN_KEY) ?? ''
  } catch {
    return ''
  }
}

export function saveToken(token) {
  try {
    if (token) window.sessionStorage.setItem(TOKEN_KEY, token)
    else window.sessionStorage.removeItem(TOKEN_KEY)
  } catch {
    // The page still works for this visit without a saved token.
  }
}

// A signed in browser has no token: the cookie of the login does the work. This word stands in for it.
export const SESSION = 'session'

/** Who is signed in, and whether the login is set up at all. */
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

async function call(token, method, path, body) {
  let response
  try {
    response = await fetch(`${API_BASE_URL}/api/admin${path}`, {
      method,
      headers: { 'Content-Type': 'application/json', ...(token === SESSION ? {} : { 'X-Admin-Token': token }) },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    })
  } catch {
    throw new AdminError("连不上服务器。请看看它有没有在运行。", 0)
  }
  let data = null
  try {
    data = await response.json()
  } catch {
    // An answer with no body is fine for some errors.
  }
  if (!response.ok) {
    const detail = typeof data?.detail === 'string' ? data.detail : '出错了。请再试一次。'
    throw new AdminError(response.status === 401 ? (token === SESSION ? '登录已经过期。请再登录一次。' : '口令不对。') : response.status === 403 ? '这个账号不能用后台。' : detail, response.status)
  }
  return data
}

export const adminApi = (token) => ({
  workspaces: () => call(token, 'GET', '/workspaces'),
  diagnoses: () => call(token, 'GET', '/diagnoses?limit=20'),
  tasks: (workspaceId, state) => call(token, 'GET', `/workspaces/${workspaceId}/tasks${state ? `?status=${encodeURIComponent(state)}` : ''}`),
  plan: (workspaceId, diagnosisId) => call(token, 'POST', `/workspaces/${workspaceId}/plan`, { diagnosis_id: diagnosisId }),
  makeFixTickets: (workspaceId) => call(token, 'POST', `/workspaces/${workspaceId}/fix-tickets`),
  task: (taskId) => call(token, 'GET', `/tasks/${encodeURIComponent(taskId)}`),
  retry: (taskId) => call(token, 'POST', `/tasks/${encodeURIComponent(taskId)}/retry`),
  write: (taskId) => call(token, 'POST', `/tasks/${encodeURIComponent(taskId)}/write`),
  edit: (taskId, baseVersion, parts) =>
    call(token, 'PUT', `/tasks/${encodeURIComponent(taskId)}/draft`, { base_version: baseVersion, ...parts }),
  approve: (taskId, version, confirmed) =>
    call(token, 'POST', `/tasks/${encodeURIComponent(taskId)}/approve`, { version, confirmed_unsupported_claims: Boolean(confirmed) }),
  facts: (workspaceId) => call(token, 'GET', `/workspaces/${workspaceId}/facts`),
  saveFact: (workspaceId, field, value, source, addedBy) =>
    call(token, 'PUT', `/workspaces/${workspaceId}/facts/${encodeURIComponent(field)}`, { value, source, added_by: addedBy }),
  removeFact: (workspaceId, field) => call(token, 'DELETE', `/workspaces/${workspaceId}/facts/${encodeURIComponent(field)}`),
  voice: async (workspaceId) => {
    try {
      return await call(token, 'GET', `/workspaces/${workspaceId}/brand-voice`)
    } catch (error) {
      if (error instanceof AdminError && error.status === 404) return null
      throw error
    }
  },
  saveVoice: (workspaceId, voice) => call(token, 'PUT', `/workspaces/${workspaceId}/brand-voice`, voice),
  wordpress: (workspaceId) => call(token, 'GET', `/workspaces/${workspaceId}/wordpress`),
  connectWordpress: (workspaceId, parts) => call(token, 'PUT', `/workspaces/${workspaceId}/wordpress`, parts),
  disconnectWordpress: (workspaceId) => call(token, 'DELETE', `/workspaces/${workspaceId}/wordpress`),
  recheck: (taskId) => call(token, 'POST', `/tasks/${encodeURIComponent(taskId)}/recheck`),
  publish: (taskId) => call(token, 'POST', `/tasks/${encodeURIComponent(taskId)}/publish`),
  tracking: (workspaceId) => call(token, 'GET', `/workspaces/${workspaceId}/tracking`),
  brandChecks: (workspaceId) => call(token, 'GET', `/workspaces/${workspaceId}/tracking/brand-checks`),
  startBrandCheck: (workspaceId, actor) => call(token, 'POST', `/workspaces/${workspaceId}/tracking/brand-check`, { actor }),
  startTrackingCompetitors: (workspaceId) => call(token, 'POST', `/workspaces/${workspaceId}/tracking/competitors/start`),
  saveTrackingCompetitors: (workspaceId, parts) => call(token, 'PUT', `/workspaces/${workspaceId}/tracking/competitors`, parts),
  makeTrackingDraft: (workspaceId, actor) => call(token, 'POST', `/workspaces/${workspaceId}/tracking/draft`, { actor }),
  editTrackingQuestion: (workspaceId, index, text, revision, actor) =>
    call(token, 'PUT', `/workspaces/${workspaceId}/tracking/draft/questions/${index}`, { text, revision, actor }),
  removeTrackingQuestion: (workspaceId, index, revision, actor) =>
    call(token, 'POST', `/workspaces/${workspaceId}/tracking/draft/questions/${index}/remove`, { revision, actor }),
  regenerateTrackingQuestion: (workspaceId, index, revision, actor) =>
    call(token, 'POST', `/workspaces/${workspaceId}/tracking/draft/questions/${index}/regenerate`, { revision, actor }),
  approveTrackingDraft: (workspaceId, revision, actor) => call(token, 'POST', `/workspaces/${workspaceId}/tracking/draft/approve`, { revision, actor }),
  discardTrackingDraft: (workspaceId, actor) =>
    call(token, 'DELETE', `/workspaces/${workspaceId}/tracking/draft?actor=${encodeURIComponent(actor)}`),
  startTrackingRound: (workspaceId) => call(token, 'POST', `/workspaces/${workspaceId}/tracking/baseline/next`),
  retryTrackingRound: (workspaceId, roundId) => call(token, 'POST', `/workspaces/${workspaceId}/tracking/rounds/${encodeURIComponent(roundId)}/retry`),
  trackingAnswers: (workspaceId, roundId) => call(token, 'GET', `/workspaces/${workspaceId}/tracking/rounds/${encodeURIComponent(roundId)}/answers`),
  startWeekly: (workspaceId, parts) => call(token, 'POST', `/workspaces/${workspaceId}/tracking/weekly/start`, parts),
  saveWeeklySchedule: (workspaceId, parts) => call(token, 'PUT', `/workspaces/${workspaceId}/tracking/weekly/schedule`, parts),
  pauseWeekly: (workspaceId) => call(token, 'POST', `/workspaces/${workspaceId}/tracking/weekly/pause`),
  resumeWeekly: (workspaceId) => call(token, 'POST', `/workspaces/${workspaceId}/tracking/weekly/resume`),
  runWeekly: (workspaceId) => call(token, 'POST', `/workspaces/${workspaceId}/tracking/weekly/run`),
  prospectKinds: () => call(token, 'GET', '/prospects/kinds'),
  prospects: () => call(token, 'GET', '/prospects'),
  estimateProspects: (parts) => call(token, 'POST', '/prospects/estimate', parts),
  startProspects: (parts) => call(token, 'POST', '/prospects', parts),
  closeProspect: (id) => call(token, 'POST', `/prospects/${encodeURIComponent(id)}/close`),
  questionSets: () => call(token, 'GET', '/question-sets/categories'),
  competitors: (categoryId) => call(token, 'GET', `/question-sets/categories/${encodeURIComponent(categoryId)}/competitors`),
  findCompetitors: (categoryId) => call(token, 'POST', `/question-sets/categories/${encodeURIComponent(categoryId)}/competitors/find`),
  saveCompetitors: (categoryId, parts) => call(token, 'PUT', `/question-sets/categories/${encodeURIComponent(categoryId)}/competitors`, parts),
  saveCategoryTerms: (categoryId, text, actor) => call(token, 'PUT', `/question-sets/categories/${encodeURIComponent(categoryId)}/terms`, { text, actor }),
  draft: (categoryId) => call(token, 'GET', `/question-sets/categories/${encodeURIComponent(categoryId)}/draft`),
  makeDraft: (categoryId, actor) => call(token, 'POST', `/question-sets/categories/${encodeURIComponent(categoryId)}/draft`, { actor }),
  pasteDraft: (categoryId, text, revision, actor) =>
    call(token, 'POST', `/question-sets/categories/${encodeURIComponent(categoryId)}/draft/paste`, { text, revision, actor }),
  replaceDraft: (categoryId, revision, actor) =>
    call(token, 'POST', `/question-sets/categories/${encodeURIComponent(categoryId)}/draft/replace`, { revision, actor }),
  discardDraft: (categoryId, actor) =>
    call(token, 'DELETE', `/question-sets/categories/${encodeURIComponent(categoryId)}/draft?actor=${encodeURIComponent(actor)}`),
  editQuestion: (categoryId, index, text, revision, actor) =>
    call(token, 'PUT', `/question-sets/categories/${encodeURIComponent(categoryId)}/draft/questions/${index}`, { text, revision, actor }),
  removeQuestion: (categoryId, index, revision, actor) =>
    call(token, 'POST', `/question-sets/categories/${encodeURIComponent(categoryId)}/draft/questions/${index}/remove`, { revision, actor }),
  regenerateQuestion: (categoryId, index, revision, actor) =>
    call(token, 'POST', `/question-sets/categories/${encodeURIComponent(categoryId)}/draft/questions/${index}/regenerate`, { revision, actor }),
  approveDraft: (categoryId, revision, actor) =>
    call(token, 'POST', `/question-sets/categories/${encodeURIComponent(categoryId)}/draft/approve`, { revision, actor }),
  reject: (taskId, version, reason) =>
    call(token, 'POST', `/tasks/${encodeURIComponent(taskId)}/reject`, { version, reason }),
})
