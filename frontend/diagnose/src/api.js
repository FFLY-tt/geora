// Backend base URL, from the environment (VITE_API_BASE_URL). Empty means the same address as the page, which is
// what the dev server does too: it passes /api on to the backend (see vite.config.js).
const API_BASE_URL = (import.meta.env?.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')

const SERVER_TROUBLE = 'Something went wrong while running the check. Please try again in a few minutes.'
const NO_CONNECTION = "We couldn't reach our servers. Check your internet connection and try again."

/** The one sentence the backend wrote for a 422, or undefined. */
function plainDetail(errorBody) {
  try {
    const detail = JSON.parse(errorBody).detail
    return typeof detail === 'string' ? detail : undefined
  } catch {
    return undefined
  }
}

/**
 * Start a diagnosis for a company and domain. The backend answers at once with an id, and with the result when one
 * from the last 7 days exists. Returns { id, status, progress_percent, progress_text, error, result }.
 * Throws an Error with a plain message on network failure or a failed request.
 */
export async function startDiagnosis(companyName, domain, competitors = '', turnstileToken = '') {
  let response
  try {
    response = await fetch(`${API_BASE_URL}/api/diagnoses`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        company_name: companyName,
        domain,
        ...(competitors ? { competitors } : {}),
        ...(turnstileToken ? { turnstile_token: turnstileToken } : {}),
      }),
    })
  } catch (error) {
    console.error('Diagnosis request could not be sent:', error)
    throw new Error(NO_CONNECTION)
  }

  if (!response.ok) {
    const errorBody = await response.text()
    console.error(`Diagnosis request failed (${response.status}):`, errorBody)
    // The one input problem the backend explains in plain words (e.g. too many competitors).
    // 403: the person check failed. 429: the checks for today are used up. 503: the person check could not be asked.
    if ([403, 422, 429, 503].includes(response.status)) {
      const detail = plainDetail(errorBody)
      if (detail) throw new Error(detail)
    }
    throw new Error(SERVER_TROUBLE)
  }

  return response.json()
}

/** The error thrown when the id is not known. The page then goes back to the form. */
export class DiagnosisNotFound extends Error {}

/**
 * Ask how a diagnosis is doing. Returns { id, status, progress_percent, progress_text, error, result }.
 * Throws DiagnosisNotFound for an unknown id, and an Error with a plain message when the servers cannot be reached.
 */
export async function fetchDiagnosis(id, competitors = '') {
  let response
  const query = competitors ? `?competitors=${encodeURIComponent(competitors)}` : ''
  try {
    response = await fetch(`${API_BASE_URL}/api/diagnoses/${encodeURIComponent(id)}${query}`)
  } catch (error) {
    console.error('Diagnosis status could not be read:', error)
    throw new Error(NO_CONNECTION)
  }

  if (response.status === 404) {
    throw new DiagnosisNotFound(plainDetail(await response.text()) ?? 'We could not find this check. Please start a new one.')
  }
  if (!response.ok) {
    console.error(`Diagnosis status failed (${response.status}):`, await response.text())
    throw new Error(SERVER_TROUBLE)
  }

  return response.json()
}

/**
 * Capture a lead's email together with the diagnosis dimensions they were
 * viewing when they submitted it.
 * Throws an Error with a clear message on network failure or non-200 response.
 */
export async function captureLead(email, companyName, domain, dimensions) {
  let response
  try {
    response = await fetch(`${API_BASE_URL}/api/capture-lead`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        email,
        company_name: companyName,
        domain,
        dimensions,
      }),
    })
  } catch (error) {
    console.error('Lead capture request could not be sent:', error)
    throw new Error("We couldn't save your email. Check your internet connection and try again.")
  }

  if (!response.ok) {
    const errorBody = await response.text()
    console.error(`Lead capture request failed (${response.status}):`, errorBody)
    throw new Error("We couldn't save your email. Please try again in a few minutes.")
  }

  return response.json()
}

/**
 * Leave an email for a check that waits for its questions. The result is sent to it when it is ready.
 * Throws an Error with a plain message when it could not be saved.
 */
export async function notifyWhenReady(id, email) {
  let response
  try {
    response = await fetch(`${API_BASE_URL}/api/diagnoses/${encodeURIComponent(id)}/notify`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email }),
    })
  } catch (error) {
    console.error('Email for a waiting check could not be sent:', error)
    throw new Error("We couldn't save your email. Check your internet connection and try again.")
  }

  if (!response.ok) {
    console.error(`Email for a waiting check failed (${response.status}):`, await response.text())
    throw new Error("We couldn't save your email. Please try again in a few minutes.")
  }

  return response.json()
}

/**
 * Open the result page of a share link. Returns { status, company_name, contact_url, result }: status is ready, preparing or expired.
 * A link that ended answers expired, not an error. Throws an Error with a plain message when the servers cannot be reached.
 */
export async function fetchReport(token, id) {
  let response
  try {
    response = await fetch(`${API_BASE_URL}/api/reports/${encodeURIComponent(token)}?d=${encodeURIComponent(id)}`)
  } catch (error) {
    console.error('Report could not be read:', error)
    throw new Error(NO_CONNECTION)
  }
  if (!response.ok) {
    console.error(`Report failed (${response.status}):`, await response.text())
    throw new Error(SERVER_TROUBLE)
  }
  return response.json()
}
