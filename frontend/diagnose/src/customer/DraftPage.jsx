import { useState } from 'react'
import Markdown, { External } from '../admin/Markdown'
import { clean, dateText } from './words'

function Decision({ draft, busy, onApprove, onReject, onAsk }) {
  const [mode, setMode] = useState('')
  const [reason, setReason] = useState('')
  const submit = (event, action) => {
    event.preventDefault()
    if (reason.trim()) action(reason.trim())
  }
  if (draft.decision) {
    const approved = draft.decision.decision === 'approved'
    return (
      <p className={`notice ${approved ? 'notice-good' : 'notice-bad'}`} role="status">
        {approved ? 'Approved' : 'Rejected'} by <External>{draft.decision.by}</External> on {dateText(draft.decision.at)}.
        {draft.decision.reason ? (
          <>
            {' '}
            The reason was: <External>{clean(draft.decision.reason)}</External>
          </>
        ) : null}
      </p>
    )
  }
  if (draft.asked_for_changes) {
    return (
      <div className="notice" role="status">
        <p>You asked for changes on {dateText(draft.asked_for_changes.at)}. We will bring this draft back to you after we change it and check the facts again.</p>
        <p>
          You wrote: <External>{clean(draft.asked_for_changes.reason)}</External>
        </p>
      </div>
    )
  }
  if (draft.status !== 'awaiting_approval') {
    return <p className="hint">This draft is not waiting for you.</p>
  }
  if (mode) {
    const rejecting = mode === 'reject'
    return (
      <form className="edit-form" onSubmit={(event) => submit(event, rejecting ? onReject : onAsk)}>
        <label>
          {rejecting ? 'Why do you reject this draft? Please write one or two sentences.' : 'What should we change? Please write one or two sentences.'}
          <textarea rows={4} value={reason} maxLength={2000} onChange={(event) => setReason(event.target.value)} required />
        </label>
        <div className="actions">
          <button type="submit" className={`button ${rejecting ? 'button-bad' : 'button-main'}`} disabled={busy || !reason.trim()}>
            {rejecting ? 'Reject this draft' : 'Send my request'}
          </button>
          <button type="button" className="button" disabled={busy} onClick={() => setMode('')}>
            Go back
          </button>
        </div>
      </form>
    )
  }
  return (
    <>
      <div className="actions">
        <button type="button" className="button button-main" disabled={busy || !draft.can_decide} onClick={onApprove}>
          Approve
        </button>
        <button type="button" className="button" disabled={busy || !draft.can_ask_for_changes} onClick={() => setMode('changes')}>
          Request changes
        </button>
        <button type="button" className="button button-bad" disabled={busy || !draft.can_reject} onClick={() => setMode('reject')}>
          Reject
        </button>
      </div>
      {!draft.can_decide && draft.blocked_reason ? <p className="hint">You cannot approve yet. {draft.blocked_reason}</p> : null}
    </>
  )
}

/** One draft: the words of the page, the result of the fact check, and the three ways to answer. */
export default function DraftPage({ draft, busy, message, onBack, onApprove, onReject, onAsk }) {
  const marks = draft.unsupported_claims.map((claim) => ({ quote: claim.quote, claim: claim.quote }))
  return (
    <>
      <div className="top">
        <button type="button" className="link-button" onClick={onBack}>
          Back to your work
        </button>
      </div>
      {message ? (
        <p className="notice notice-bad" role="alert">
          {message}
        </p>
      ) : null}
      <section className="panel" aria-label="Draft">
        <h1 className="draft-title">
          <External>{clean(draft.title)}</External>
        </h1>
        {draft.description ? (
          <p className="hint">
            <External>{clean(draft.description)}</External>
          </p>
        ) : null}

        {draft.facts_needed.length > 0 ? (
          <section className="callout callout-needed" aria-label="Missing facts">
            <h3>Facts we still need</h3>
            <p className="hint">The writer marked these places in the text. We will not publish a page with a missing fact.</p>
            <ul className="plain-list">
              {draft.facts_needed.map((item, index) => (
                <li key={index}>
                  <External>{clean(item)}</External>
                </li>
              ))}
            </ul>
          </section>
        ) : null}
        {draft.unsupported_claims.length > 0 ? (
          <section className="callout callout-claims" aria-label="Claims without a fact">
            <h3>Claims with no fact behind them</h3>
            <p className="hint">These claims are marked in the text.</p>
            <ul className="plain-list">
              {draft.unsupported_claims.map((claim, index) => (
                <li key={index}>
                  <External>{clean(claim.quote)}</External> <span className="hint">Why: </span>
                  <External>{clean(claim.reason)}</External>
                </li>
              ))}
            </ul>
          </section>
        ) : draft.facts_needed.length === 0 ? (
          <p className="notice notice-good">
            {draft.claims_checked ? `We checked ${draft.claims_checked} claims. Each one has a fact behind it.` : 'Each claim in this draft has a fact behind it.'}
          </p>
        ) : null}

        <Markdown text={draft.body} claims={marks} />

        <div className="decision">
          <Decision draft={draft} busy={busy} onApprove={onApprove} onReject={onReject} onAsk={onAsk} />
        </div>
      </section>
    </>
  )
}
