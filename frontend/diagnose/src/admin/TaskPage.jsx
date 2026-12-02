import { useState } from 'react'
import Markdown, { External } from './Markdown'
import { JOB_TEXT, dollars, kindText, logText, moment, stateText } from './words'

const MARKER = /\[FACT NEEDED:/i

function List({ items }) {
  return (
    <ul className="plain-list">
      {items.map((item, index) => (
        <li key={index}>
          <External>{item}</External>
        </li>
      ))}
    </ul>
  )
}

/** One task: what it is, the draft with its problems marked, the words to change, and the decision. */
export default function TaskPage({ detail, onBack, onWrite, onRetry, onPublish, onSave, onApprove, onReject, busy, message }) {
  const { task, draft, approval, job, cost, published, wordpress, publish_job: publishJob } = detail
  const waiting = task.status === 'awaiting_approval'
  const [editing, setEditing] = useState(false)
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const [name, setName] = useState('admin')
  const [checked, setChecked] = useState(false)
  const [parts, setParts] = useState({ title: draft?.title ?? '', description: draft?.description ?? '', body: draft?.body ?? '' })
  const claims = draft?.unsupported_claims ?? []
  const needed = draft?.facts_needed ?? []
  const hasMarker = Boolean(draft) && ['title', 'description', 'body', 'schema'].some((key) => typeof draft[key] === 'string' && MARKER.test(draft[key]))
  const copies = detail.versions.length || 1
  const canEdit = draft && (task.status === 'drafted' || waiting)

  const startEditing = () => {
    setParts({ title: draft.title ?? '', description: draft.description ?? '', body: draft.body ?? '' })
    setEditing(true)
  }
  const save = async () => {
    if (await onSave(name, parts)) setEditing(false)
  }

  return (
    <article className="panel">
      <button type="button" className="link-button" onClick={onBack}>
        Back to the tasks
      </button>
      <h2>
        <External>{task.title || kindText(task.kind)}</External>
      </h2>
      <p className="task-meta">
        {kindText(task.kind)}. {stateText(task.status)}. Cost so far {dollars(cost.spent_usd) || '$0.00'} in {cost.model_calls} calls.
      </p>
      {message ? (
        <p className="notice notice-bad" role="alert">
          {message}
        </p>
      ) : null}
      {task.failure_reason ? (
        <p className="notice notice-bad" role="alert">
          <External>{task.failure_reason}</External>
        </p>
      ) : null}
      {task.plan?.reason ? (
        <p className="reason">
          <External>{task.plan.reason}</External>
        </p>
      ) : null}
      {task.plan?.main_question ? (
        <p className="reason">
          Main question: <External>{task.plan.main_question}</External>
        </p>
      ) : null}

      {!draft ? (
        <div className="empty">
          {job && (job.status === 'queued' || job.status === 'running') ? (
            <p role="status">Writing the draft. {JOB_TEXT[job.status]}. This page updates by itself.</p>
          ) : (
            <>
              {job?.status === 'failed' ? <p role="alert">The last try did not finish. {job.error}</p> : null}
              {task.can_retry ? (
                <button type="button" className="button button-main" disabled={busy} onClick={onRetry}>
                  Try again
                </button>
              ) : null}
              {task.write_blocked ? <p role="status">{task.write_blocked}</p> : null}
              {task.can_write ? (
                <button type="button" className="button button-main" disabled={busy} onClick={onWrite}>
                  Write a draft
                </button>
              ) : task.can_retry || task.write_blocked ? null : (
                <p>There is no draft for this task.</p>
              )}
            </>
          )}
        </div>
      ) : (
        <>
          {needed.length > 0 ? (
            <section className="callout callout-needed" aria-label="Facts we still need">
              <h3>Facts we still need</h3>
              <p className="hint">The writer left a marker for each one. Add the facts to the fact library, or take the marker out of the text.</p>
              <List items={needed} />
            </section>
          ) : null}
          {claims.length > 0 ? (
            <section className="callout callout-claims" aria-label="Claims with no fact behind them">
              <h3>Claims with no fact behind them</h3>
              <p className="hint">They are marked in the text below. Change them or add the fact before you approve.</p>
              <ul className="plain-list">
                {claims.map((claim, index) => (
                  <li key={index}>
                    <External>{claim.claim}</External> <span className="hint">Reason: </span>
                    <External>{claim.reason}</External>
                  </li>
                ))}
              </ul>
            </section>
          ) : (
            <p className="notice notice-good">Every claim in the text has a fact behind it.</p>
          )}

          <div className="panel-head">
            <h3>The draft</h3>
            <span className="hint">
              Copy {detail.version} of {Math.max(copies, detail.version)}
            </span>
            {canEdit && !editing ? (
              <button type="button" className="button" onClick={startEditing}>
                Edit the text
              </button>
            ) : null}
          </div>

          {editing ? (
            <form
              className="edit-form"
              onSubmit={(event) => {
                event.preventDefault()
                save()
              }}
            >
              <label>
                Title
                <input value={parts.title} onChange={(event) => setParts({ ...parts, title: event.target.value })} />
              </label>
              <label>
                Short description
                <textarea rows={2} value={parts.description} onChange={(event) => setParts({ ...parts, description: event.target.value })} />
              </label>
              <label>
                Text
                <textarea rows={22} value={parts.body} onChange={(event) => setParts({ ...parts, body: event.target.value })} />
              </label>
              <label>
                Your name
                <input value={name} onChange={(event) => setName(event.target.value)} />
              </label>
              <div className="actions">
                <button type="submit" className="button button-main" disabled={busy}>
                  Save a new copy
                </button>
                <button type="button" className="button" onClick={() => setEditing(false)}>
                  Cancel
                </button>
              </div>
              <p className="hint">The earlier copy is kept.</p>
            </form>
          ) : (
            <div className="draft-view">
              <p className="draft-title">
                <External>{draft.title}</External>
              </p>
              <p className="hint">
                <External>{draft.description}</External>
              </p>
              <Markdown text={draft.body} claims={claims} />
              {draft.internal_links?.length ? (
                <>
                  <h4>Links to other pages of the site</h4>
                  <List items={draft.internal_links} />
                </>
              ) : null}
              {draft.schema ? (
                <details>
                  <summary>Data for search tools</summary>
                  <pre>
                    <External>{draft.schema}</External>
                  </pre>
                </details>
              ) : null}
            </div>
          )}

          {approval ? (
            <p className={`notice ${approval.decision === 'approved' ? 'notice-good' : 'notice-bad'}`} role="status">
              {approval.decision === 'approved' ? 'Approved' : 'Rejected'} by <External>{approval.approver}</External> on {moment(approval.decided_at)}.
              {approval.reason ? (
                <>
                  {' '}
                  Reason: <External>{approval.reason}</External>
                </>
              ) : null}
            </p>
          ) : null}

          {task.status === 'approved' ? (
            <div className="decision">
              {publishJob && (publishJob.status === 'queued' || publishJob.status === 'running') ? (
                <p role="status">Publishing. {JOB_TEXT[publishJob.status]}. This page updates by itself.</p>
              ) : wordpress ? (
                <>
                  {publishJob?.status === 'failed' ? (
                    <p className="notice notice-bad" role="alert">
                      The last try did not work. <External>{publishJob.error}</External>
                    </p>
                  ) : null}
                  <div className="actions">
                    <button type="button" className="button button-main" disabled={busy} onClick={onPublish}>
                      Publish to WordPress
                    </button>
                    <span className="hint">
                      {wordpress.publish_status === 'publish' ? 'The post goes live at once.' : 'The post is saved as a draft in WordPress.'}
                    </span>
                  </div>
                </>
              ) : (
                <p className="hint">Connect a WordPress site for this company on the first page, then come back to publish.</p>
              )}
            </div>
          ) : null}
          {task.status === 'executed' && published ? (
            <div className="notice notice-good" role="status">
              <p>
                {published.status === 'publish' ? 'The post is live.' : 'The post is saved as a draft in WordPress.'}{' '}
                {published.link ? (
                  <a href={published.link} target="_blank" rel="noreferrer noopener">
                    <External>Open the post</External>
                  </a>
                ) : null}
              </p>
              {published.schema_note ? <p className="hint">{published.schema_note}</p> : null}
            </div>
          ) : null}

          {waiting && !editing ? (
            <div className="decision">
              {rejecting ? (
                <form
                  className="edit-form"
                  onSubmit={(event) => {
                    event.preventDefault()
                    onReject(name, reason)
                  }}
                >
                  <label>
                    Why do you reject it? Say it in a few words.
                    <textarea rows={3} value={reason} onChange={(event) => setReason(event.target.value)} required />
                  </label>
                  <div className="actions">
                    <button type="submit" className="button button-bad" disabled={busy || !reason.trim()}>
                      Reject this draft
                    </button>
                    <button type="button" className="button" onClick={() => setRejecting(false)}>
                      Cancel
                    </button>
                  </div>
                </form>
              ) : (
                <div className="actions">
                  {claims.length > 0 ? (
                    <label className="check">
                      <input type="checkbox" checked={checked} onChange={(event) => setChecked(event.target.checked)} />I checked every highlighted claim
                    </label>
                  ) : null}
                  {hasMarker ? <span className="notice notice-bad">Fill in or remove every missing fact before approving.</span> : null}
                  <button type="button" className="button button-main" disabled={busy || hasMarker || (claims.length > 0 && !checked)} onClick={() => onApprove(name, claims.length > 0 && checked)}>
                    Approve this draft
                  </button>
                  <button type="button" className="button" disabled={busy} onClick={() => setRejecting(true)}>
                    Reject
                  </button>
                  <span className="hint">Nothing is published when you approve. It only marks the draft as ready.</span>
                </div>
              )}
            </div>
          ) : null}
        </>
      )}

      <details className="log">
        <summary>What happened to this task</summary>
        <ul className="plain-list">
          {detail.log.map((line, index) => (
            <li key={index}>{logText(line)}</li>
          ))}
        </ul>
      </details>
    </article>
  )
}
