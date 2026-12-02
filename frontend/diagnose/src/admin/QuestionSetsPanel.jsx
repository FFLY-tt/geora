import { useState } from 'react'
import { External } from './Markdown'
import { moment } from './words'

const GROUPS = {
  1: { title: 'Group 1: general questions', hint: 'Short questions about the whole kind of product. They name no product.' },
  2: { title: 'Group 2: specific situations', hint: 'Each question has one situation, such as a type of company or a need. They name no product.' },
  3: { title: 'Group 3: comparisons', hint: 'Questions that compare products or ask for an alternative. They may name a competitor from the kept list.' },
}

const ACTION_TEXT = {
  draft_created: 'Made the draft',
  question_edited: 'Changed a question',
  question_removed: 'Removed a question',
  question_regenerated: 'Asked for a new question',
  approved: 'Approved and locked the set',
  discarded: 'Threw the draft away',
  draft_replaced: 'Threw the draft away to make a new one',
  diagnoses_released: 'Started the diagnoses that were waiting',
}

function Competitors({ list, busy, onFind, onSave }) {
  const [kept, setKept] = useState(() => new Set(list?.selected ?? []))
  const [removed, setRemoved] = useState([])
  const [added, setAdded] = useState('')
  const names = (list?.candidates ?? []).filter((item) => !removed.includes(item.name))
  const toggle = (name) => {
    const next = new Set(kept)
    if (next.has(name)) next.delete(name)
    else next.add(name)
    setKept(next)
  }
  const extra = added
    .split(',')
    .map((name) => name.trim())
    .filter(Boolean)
  return (
    <section className="panel" aria-label="Competitors">
      <h3>Competitors that questions may name</h3>
      <p className="hint">
        The names come from the answers we saved for this kind of product. Keep the ones that are real competitors. Only kept names are used in group 3 questions.
      </p>
      <div className="actions">
        <button type="button" className="button" disabled={busy} onClick={onFind}>
          Find competitors
        </button>
        {list ? (
          <span className="hint">
            {list.status === 'approved' ? `Reviewed by ${list.reviewed_by} on ${moment(list.reviewed_at)}.` : 'Not reviewed yet.'}
          </span>
        ) : null}
      </div>
      {list ? (
        <>
          {names.length === 0 ? <p className="hint">No names were found yet.</p> : null}
          <ul className="plain-list">
            {names.map((item) => (
              <li key={item.name}>
                <label className="check">
                  <input type="checkbox" checked={kept.has(item.name)} onChange={() => toggle(item.name)} />
                  <External>{item.name}</External>
                </label>
                <span className="hint">
                  Named in {item.mentions} answers. Found by {item.source === 'manual' ? 'a person' : item.source === 'answers' ? 'reading the answers' : item.source === 'known list' ? 'our own list' : 'the answers and our own list'}.
                </span>{' '}
                <button type="button" className="link-button" onClick={() => setRemoved([...removed, item.name])}>
                  Take it out
                </button>
              </li>
            ))}
          </ul>
          <label>
            Add names of your own. Separate them with commas.
            <input value={added} onChange={(event) => setAdded(event.target.value)} />
          </label>
          <div className="actions">
            <button
              type="button"
              className="button button-main"
              disabled={busy}
              onClick={() => onSave({ selected: [...kept, ...extra].filter((name) => !removed.includes(name)), added: extra, removed })}
            >
              Save the kept names
            </button>
          </div>
        </>
      ) : null}
    </section>
  )
}

function QuestionRow({ item, busy, onEdit, onRemove, onNew }) {
  const [text, setText] = useState(item.question)
  const changed = text.trim() !== item.question
  return (
    <li className="question-row">
      <label>
        <span className="hint">Question {item.index + 1}</span>
        <textarea rows={2} value={text} onChange={(event) => setText(event.target.value)} />
      </label>
      {item.issues.length > 0 ? (
        <p className="notice notice-bad">
          This question has a problem: <External>{item.issues[0]}</External>
        </p>
      ) : null}
      <div className="actions">
        <button type="button" className="button" disabled={busy || !changed || !text.trim()} onClick={() => onEdit(item.index, text)}>
          Save this change
        </button>
        <button type="button" className="button" disabled={busy} onClick={() => onNew(item.index)}>
          Ask for a new question
        </button>
        <button type="button" className="button" disabled={busy || !item.question.trim()} onClick={() => onRemove(item.index)}>
          Remove
        </button>
      </div>
    </li>
  )
}

function Draft({ draft, reviews, competitors, busy, onMake, onReplace, onEdit, onRemove, onNew, onApprove, onDiscard }) {
  const [sure, setSure] = useState(false)
  const [sureNew, setSureNew] = useState(false)
  if (!draft) {
    return (
      <section className="panel" aria-label="Draft">
        <h3>The next set of questions</h3>
        <p className="hint">There is no draft. A draft is checked by you before the free check uses it.</p>
        <div className="actions">
          <button type="button" className="button button-main" disabled={busy || competitors?.status !== 'approved'} onClick={onMake}>
            Make a draft
          </button>
          {competitors?.status !== 'approved' ? <span className="hint">Review the competitors first.</span> : null}
        </div>
      </section>
    )
  }
  return (
    <section className="panel" aria-label="Draft">
      <h3>Draft number {draft.version}</h3>
      <p className="hint">The free check does not use this draft. It uses it only after you approve it. After that it is locked and cannot change.</p>
      {draft.problems.length > 0 ? (
        <div className="notice notice-bad" role="alert">
          <p>You cannot approve yet.</p>
          <ul className="plain-list">
            {draft.problems.map((problem, index) => (
              <li key={index}>
                <External>{problem}</External>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="notice notice-good">Every check passed. You can approve this draft.</p>
      )}
      {[1, 2, 3].map((group) => (
        <div key={group}>
          <h4>
            {GROUPS[group].title}. {draft.counts[String(group)]} of 5.
          </h4>
          <p className="hint">{GROUPS[group].hint}</p>
          <ul className="plain-list question-list">
            {draft.questions
              .filter((item) => item.tier === group)
              .map((item) => (
                <QuestionRow key={`${item.index}-${item.question}`} item={item} busy={busy} onEdit={onEdit} onRemove={onRemove} onNew={onNew} />
              ))}
          </ul>
        </div>
      ))}
      <div className="actions">
        <button type="button" className="button button-main" disabled={busy || !draft.ready} onClick={onApprove}>
          Approve and lock this set
        </button>
        {sureNew ? (
          <>
            <button type="button" className="button button-bad" disabled={busy || competitors?.status !== 'approved'} onClick={() => { setSureNew(false); onReplace() }}>
              Yes, make a new draft
            </button>
            <button type="button" className="button" onClick={() => setSureNew(false)}>
              Keep this draft
            </button>
          </>
        ) : (
          <button type="button" className="button" disabled={busy || competitors?.status !== 'approved'} onClick={() => setSureNew(true)}>
            Make a new draft
          </button>
        )}
        {sure ? (
          <>
            <button type="button" className="button button-bad" disabled={busy} onClick={() => { setSure(false); onDiscard() }}>
              Yes, throw it away
            </button>
            <button type="button" className="button" onClick={() => setSure(false)}>
              Keep it
            </button>
          </>
        ) : (
          <button type="button" className="button" disabled={busy} onClick={() => setSure(true)}>
            Throw the draft away
          </button>
        )}
      </div>
      {reviews.length > 0 ? (
        <details className="log">
          <summary>Who did what</summary>
          <ul className="plain-list">
            {reviews.map((line, index) => (
              <li key={index}>
                {ACTION_TEXT[line.action] ?? 'Changed the draft'} by <External>{line.actor}</External> on {moment(line.at)}.
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  )
}

/** The review of question sets: pick a kind of product, keep its competitors, then check the questions of the next set. */
export default function QuestionSetsPanel({ categories, categoryId, onPick, competitors, draft, reviews, busy, message, handlers }) {
  const chosen = categories.find((item) => item.category_id === categoryId)
  return (
    <section className="panel" aria-label="Question sets">
      <h2>Question sets</h2>
      <p className="hint">
        Every free check asks the same questions for the same kind of product. You check the questions here before they are used. A set that is approved never changes. A change makes a new set.
      </p>
      {message ? (
        <p className="notice notice-bad" role="alert">
          {message}
        </p>
      ) : null}
      {categories.length === 0 ? (
        <p className="hint">There is no kind of product yet.</p>
      ) : (
        <label className="inline-field">
          Kind of product
          <select value={categoryId} onChange={(event) => onPick(event.target.value)}>
            {categories.map((item) => (
              <option key={item.category_id} value={item.category_id}>
                {item.category_name}
              </option>
            ))}
          </select>
        </label>
      )}
      {chosen ? (
        <p className="hint">
          The free check uses set number {chosen.current_version}. {chosen.tiered ? 'It has three groups of questions.' : 'It has no groups yet.'}
        </p>
      ) : null}
      {chosen ? (
        <>
          <Competitors key={`${categoryId}-${competitors?.reviewed_at ?? ''}-${competitors?.candidates?.length ?? 0}`} list={competitors} busy={busy} onFind={handlers.find} onSave={handlers.saveCompetitors} />
          <Draft
            key={`${categoryId}-${draft?.version ?? 'none'}`}
            draft={draft}
            reviews={reviews}
            competitors={competitors}
            busy={busy}
            onMake={handlers.make}
            onReplace={handlers.replace}
            onEdit={handlers.edit}
            onRemove={handlers.remove}
            onNew={handlers.regenerate}
            onApprove={handlers.approve}
            onDiscard={handlers.discard}
          />
        </>
      ) : null}
    </section>
  )
}
