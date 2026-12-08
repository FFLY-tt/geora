import { useState } from 'react'
import { External } from '../admin/Markdown'
import { Decision } from './DraftPage'
import { TicketFacts } from './Home'
import { dateText } from './words'

/** The code of a ticket. It is not drawn until the person asks for it, so a page that only lists the work stays plain. */
function Code({ ticket }) {
  const [shown, setShown] = useState(false)
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(ticket.code)
      setCopied(true)
    } catch {
      setShown(true) // the browser did not allow it, so show the text to copy by hand
    }
  }
  return (
    <div className="callout" aria-label="The code">
      <div className="actions">
        <button type="button" className="button" aria-expanded={shown} onClick={() => setShown(!shown)}>
          {shown ? 'Hide the code' : 'Show the code'}
        </button>
        <button type="button" className="button" onClick={copy}>
          Copy the code
        </button>
        {copied ? <span className="hint">Copied.</span> : null}
      </div>
      {shown ? (
        <pre>
          <External>{ticket.code}</External>
        </pre>
      ) : null}
    </div>
  )
}

function Next({ draft, busy, onDone }) {
  const ticket = draft.ticket
  const verification = ticket.verification
  if (ticket.stage === 'apply' && ticket.auto === 'queued') {
    return (
      <section className="callout" aria-label="We are changing your page">
        <h3>We are changing your page</h3>
        <p className="hint">Our plugin on your WordPress site is making this change. Please come back in a moment. You do not need to do anything.</p>
      </section>
    )
  }
  if (ticket.stage === 'apply') {
    return (
      <section className="callout" aria-label="Your next step">
        <h3>Your next step</h3>
        {ticket.note ? <p className="notice">{ticket.note}</p> : null}
        <p>{ticket.how_to_apply}</p>
        {ticket.address ? (
          <p className="hint">
            When it is done, it should open at <External>{ticket.address}</External>.
          </p>
        ) : null}
        <Code ticket={ticket} />
        <div className="actions">
          <button type="button" className="button button-main" disabled={busy || !ticket.can_mark_done} onClick={onDone}>
            I made this change
          </button>
        </div>
      </section>
    )
  }
  if (ticket.stage === 'checking') {
    return (
      <section className="callout" aria-label="Checking">
        <h3>We are checking your page</h3>
        {verification && !verification.passed ? (
          <p className="notice notice-bad" role="status">
            {ticket.problem}
          </p>
        ) : (
          <p className="hint">{ticket.applied_by ? 'We changed your page. We are looking at it now. Please come back in a moment.' : 'You told us the change is done. We are looking at your page now. Please come back in a moment.'}</p>
        )}
        {ticket.can_mark_done ? (
          <div className="actions">
            <button type="button" className="button button-main" disabled={busy} onClick={onDone}>
              Check again
            </button>
            <span className="hint">You can check {ticket.checks_left === 1 ? 'one more time' : `${ticket.checks_left} more times`}.</span>
          </div>
        ) : (
          <p className="hint">We have checked this several times. Please ask our team to look at it.</p>
        )}
      </section>
    )
  }
  if (ticket.stage === 'done' && verification?.passed) {
    return (
      <p className="notice notice-good" role="status">
        We found the change on your page on {dateText(verification.checked_at)}. {verification.after}
      </p>
    )
  }
  return null
}

/** One fix ticket: where, what changes, why, what we found before, the code on request, and the answers. */
export default function TicketPage({ draft, busy, message, onBack, onApprove, onReject, onDone }) {
  const ticket = draft.ticket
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
      <section className="panel" aria-label="Fix">
        <h1 className="draft-title">{draft.title}</h1>
        <TicketFacts ticket={ticket} />
        {ticket.left_out.map((line) => (
          <p key={line} className="hint">
            {line}
          </p>
        ))}
        {ticket.stage === 'decide' ? (
          <>
            <Code ticket={ticket} />
            <p className="hint">If you approve, you or your developer make the change. Then you tell us, and we look at your page.</p>
          </>
        ) : null}
        <Next draft={draft} busy={busy} onDone={onDone} />
        <div className="decision">
          <Decision draft={draft} busy={busy} onApprove={onApprove} onReject={onReject} onAsk={null} />
        </div>
      </section>
    </>
  )
}
