import { useState } from 'react'
import {
  REVIEW_EMAIL_BUTTON,
  REVIEW_EMAIL_INVALID,
  REVIEW_EMAIL_LABEL,
  REVIEW_EMAIL_THANKS,
  REVIEW_WAIT_TEXT,
} from '../utils/progressText'

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

// Shown when the check is for a new kind of product and its questions are still being prepared.
// Props: onLeaveEmail(email) returns a promise that fails with a plain message.
export default function ReviewWait({ onLeaveEmail }) {
  const [email, setEmail] = useState('')
  const [error, setError] = useState('')
  const [sent, setSent] = useState(false)
  const [busy, setBusy] = useState(false)

  async function handleSubmit(event) {
    event.preventDefault()
    if (!EMAIL_REGEX.test(email.trim())) {
      setError(REVIEW_EMAIL_INVALID)
      return
    }
    setError('')
    setBusy(true)
    try {
      await onLeaveEmail(email.trim())
      setSent(true)
    } catch (failure) {
      setError(failure.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="email-gate" onSubmit={handleSubmit}>
      <p className="email-gate-title">{REVIEW_WAIT_TEXT}</p>
      {sent ? (
        <p role="status">{REVIEW_EMAIL_THANKS}</p>
      ) : (
        <>
          <input
            type="email"
            value={email}
            aria-label={REVIEW_EMAIL_LABEL}
            onChange={(event) => setEmail(event.target.value)}
            placeholder="you@company.com"
          />
          <button type="submit" className="btn-mechanical" disabled={busy}>
            {REVIEW_EMAIL_BUTTON}
          </button>
        </>
      )}
      {error && <p className="form-error">{error}</p>}
    </form>
  )
}
