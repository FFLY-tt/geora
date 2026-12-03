import { useState } from 'react'
import { Competitors, QuestionRow } from './QuestionSetsPanel'
import { External } from './Markdown'
import { dollars, moment } from './words'

const GROUPS = {
  1: 'Group 1: general questions',
  2: 'Group 2: specific situations',
  3: 'Group 3: comparisons',
}

const ROUND_TEXT = {
  queued: 'Waiting to start',
  running: 'Running now',
  done: 'Finished',
  failed: 'Did not finish',
  skipped: 'Not run',
}

const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
const hourText = (hour) => `${hour % 12 === 0 ? 12 : hour % 12}:00 ${hour < 12 ? 'in the morning' : 'in the afternoon'}`

const ACTION_TEXT = {
  draft_created: 'Made the draft',
  question_edited: 'Changed a question',
  question_removed: 'Removed a question',
  question_regenerated: 'Asked for a new question',
  approved: 'Approved and locked the questions',
  discarded: 'Threw the draft away',
}

const percent = (fraction) => (fraction === null || fraction === undefined ? '' : `${Math.round(fraction * 1000) / 10}%`)

/** "between 4.1% and 20%" is not used: the range is written as two numbers joined by the word to. */
const rangeText = (summary) =>
  summary && summary.low !== null && summary.low !== undefined ? `${percent(summary.low)} to ${percent(summary.high)}` : ''

function Minutes({ seconds }) {
  if (seconds === null || seconds === undefined) return null
  return <>{seconds < 90 ? `${seconds} seconds` : `${Math.round(seconds / 60)} minutes`}</>
}

/** The two groups of questions, counted apart. The first is the same set of questions as the free check, so it can be set next to the free page. */
function GroupLines({ groups }) {
  const rows = [
    ['The same 15 questions as the free check', groups?.free_check],
    ['The 15 questions written for this customer', groups?.customer],
  ].filter(([, group]) => group)
  if (rows.length === 0) return null
  return (
    <ul className="plain-list">
      {rows.map(([label, group]) => (
        <li key={label}>
          {label}: mentioned in {group.mentions} of {group.answers} answers, which is {percent(group.rate)}. Normal range: {rangeText(group)}.
        </li>
      ))}
    </ul>
  )
}

function RoundSummary({ round }) {
  const summary = round.summary ?? {}
  if (round.status !== 'done' || summary.rate === null || summary.rate === undefined) return null
  return (
    <>
    <p className="hint">
      AI mentioned the company in {summary.mentions} of {summary.answers} answers, which is {percent(summary.rate)}. Normal range: {rangeText(summary)}.
      {' '}It took <Minutes seconds={summary.seconds} /> and cost {dollars(summary.cost_usd)}.
      {summary.model_versions?.length ? (
        <>
          {' '}Answered by <External>{summary.model_versions.join(', ')}</External>.
        </>
      ) : null}
    </p>
    <GroupLines groups={summary.groups} />
    </>
  )
}

function Answers({ shown }) {
  if (!shown) return null
  return (
    <ul className="plain-list">
      {shown.answers.map((item) => (
        <li key={`${item.question_index}-${item.sample}`}>
          <p className="hint">
            Question {item.question_index + 1}, answer {item.sample}. {item.is_hit === true ? 'Mentions the company.' : item.is_hit === false ? 'Does not mention the company.' : 'Could not be judged.'}
          </p>
          <p>
            <External>{item.question}</External>
          </p>
          <p>
            <External>{item.answer_text}</External>
          </p>
        </li>
      ))}
    </ul>
  )
}

function Rounds({ state, busy, shown, onNext, onRetry, onShow }) {
  const { baseline, next_round: next } = state
  const rounds = state.rounds.filter((round) => round.kind === 'baseline')
  return (
    <section className="panel" aria-label="Baseline">
      <h3>The baseline</h3>
      <p className="hint">
        Before any work starts we measure twice, at least {state.gap_days} days apart. Each round asks every question 3 times. When both rounds are done, they are joined and locked.
      </p>
      {!state.active ? <p className="hint">Approve the questions first.</p> : null}
      {rounds.map((round) => (
        <div key={round.id}>
          <h4>
            Round {round.seq}: {ROUND_TEXT[round.status] ?? 'In progress'}
          </h4>
          {round.status === 'failed' ? (
            <p className="notice notice-bad">
              <External>{round.error_reason ?? ''}</External>
            </p>
          ) : null}
          <RoundSummary round={round} />
          <div className="actions">
            {round.status === 'failed' ? (
              <button type="button" className="button" disabled={busy} onClick={() => onRetry(round.id)}>
                Try this round again
              </button>
            ) : null}
            {round.status === 'done' ? (
              <button type="button" className="button" disabled={busy} onClick={() => onShow(round.id)}>
                {shown?.round.id === round.id ? 'Hide the answers' : 'Show the answers'}
              </button>
            ) : null}
          </div>
          {shown?.round.id === round.id ? <Answers shown={shown} /> : null}
        </div>
      ))}
      {state.active && !baseline ? (
        <div className="actions">
          <button type="button" className="button button-main" disabled={busy || !next.can_start} onClick={onNext}>
            {rounds.length === 0 ? 'Start the first round' : 'Start the second round'}
          </button>
          {next.reason ? <span className="hint">{next.reason}</span> : null}
        </div>
      ) : null}
      {baseline ? <Baseline baseline={baseline} /> : null}
    </section>
  )
}

function WeeklyRound({ round, label, busy, onRetry }) {
  return (
    <li>
      <h5>
        {label}: {ROUND_TEXT[round.status] ?? 'In progress'}
      </h5>
      {round.status === 'skipped' || round.status === 'failed' ? (
        <p className="notice notice-bad">
          <External>{round.error_reason ?? ''}</External>
        </p>
      ) : null}
      {round.summary?.model_changed ? (
        <p className="notice notice-bad">
          The AI tool answered with a different model than the baseline had, so read this round with care. The round still counts.
        </p>
      ) : null}
      <RoundSummary round={round} />
      {round.status === 'failed' ? (
        <button type="button" className="button" disabled={busy} onClick={() => onRetry(round.id)}>
          Try this round again
        </button>
      ) : null}
    </li>
  )
}

function Weekly({ state, busy, handlers }) {
  const schedule = state.schedule
  const [day, setDay] = useState(schedule?.weekday ?? schedule?.default?.weekday ?? 0)
  const [hour, setHour] = useState(schedule?.hour ?? schedule?.default?.hour ?? 9)
  const [zone, setZone] = useState(schedule?.timezone ?? schedule?.default?.timezone ?? 'America/Toronto')
  if (!schedule || !state.baseline) return null
  const weekly = state.rounds.filter((round) => round.kind === 'weekly')
  const older = state.previous?.rounds?.filter((round) => round.kind === 'weekly') ?? []
  const parts = { weekday: Number(day), hour: Number(hour), timezone: zone.trim() }
  const form = (
    <div className="field-row">
      <label>
        Day
        <select value={day} onChange={(event) => setDay(event.target.value)}>
          {DAYS.map((name, index) => (
            <option key={name} value={index}>
              {name}
            </option>
          ))}
        </select>
      </label>
      <label>
        Hour
        <select value={hour} onChange={(event) => setHour(event.target.value)}>
          {Array.from({ length: 24 }, (_, value) => (
            <option key={value} value={value}>
              {hourText(value)}
            </option>
          ))}
        </select>
      </label>
      <label>
        Time zone
        <input value={zone} onChange={(event) => setZone(event.target.value)} />
      </label>
    </div>
  )
  return (
    <section className="panel" aria-label="Weekly tracking">
      <h3>The weekly tracking</h3>
      <p className="hint">Every week the same questions are asked again, 3 times each, with the same AI tool as the baseline.</p>
      {!schedule.started ? (
        <>
          {form}
          <div className="actions">
            <button type="button" className="button button-main" disabled={busy || !schedule.can_start} onClick={() => handlers.startWeekly(parts)}>
              Start the weekly tracking
            </button>
          </div>
        </>
      ) : (
        <>
          <p className={schedule.state === 'active' ? 'notice notice-good' : 'notice'}>
            {schedule.state === 'active'
              ? `The weekly tracking is on. The next round starts on ${moment(schedule.next_run)}.`
              : 'The weekly tracking is paused. No round is made until you start it again.'}
          </p>
          {form}
          <div className="actions">
            <button type="button" className="button" disabled={busy} onClick={() => handlers.saveSchedule(parts)}>
              Save the day and hour
            </button>
            {schedule.state === 'active' ? (
              <button type="button" className="button" disabled={busy} onClick={handlers.pauseWeekly}>
                Pause the weekly tracking
              </button>
            ) : (
              <button type="button" className="button button-main" disabled={busy} onClick={handlers.resumeWeekly}>
                Start it again
              </button>
            )}
            <button type="button" className="button" disabled={busy} onClick={handlers.runWeekly}>
              Run this week now
            </button>
          </div>
        </>
      )}
      {state.previous ? (
        <p className="notice">
          The questions were changed. The old questions keep running next to the new ones until {moment(schedule.parallel_until)}. Until then every week makes two rounds, so it costs twice as much. After that the new questions get their own baseline from their first two rounds.
        </p>
      ) : null}
      {weekly.length === 0 && older.length === 0 ? <p className="hint">No weekly round has been made yet.</p> : null}
      <ul className="plain-list">
        {weekly.map((round) => (
          <WeeklyRound key={round.id} round={round} label={`Week ${round.seq}, questions set number ${state.active.version}`} busy={busy} onRetry={handlers.retry} />
        ))}
        {older.map((round) => (
          <WeeklyRound key={round.id} round={round} label={`Week ${round.seq}, old questions set number ${state.previous.version}`} busy={busy} onRetry={handlers.retry} />
        ))}
      </ul>
    </section>
  )
}

function Baseline({ baseline }) {
  const { summary, meta } = baseline
  const combined = summary.combined
  return (
    <div aria-label="The locked baseline">
      <h4>The baseline is locked</h4>
      <p className="notice notice-good">
        Locked on {moment(baseline.locked_at)}. It cannot change. Over both rounds, AI mentioned the company in {combined.mentions} of {combined.answers} answers, which is {percent(combined.rate)}. Normal range: {rangeText(combined)}.
      </p>
      <p className="hint">
        The first round found {percent(summary.round_1.rate)} and the second found {percent(summary.round_2.rate)}. The difference of {Math.abs(summary.difference.rate_points)} points between the two rounds is the wobble we measured.
      </p>
      <p className="hint">
        Questions set number {meta.set_version}. Measured with <External>{meta.engine}</External>.
        {' '}Answered by <External>{[...new Set([...(meta.model_versions.round_1 ?? []), ...(meta.model_versions.round_2 ?? [])])].join(', ')}</External>.
        {meta.same_model_versions ? '' : ' The two rounds were answered by different models, so they may not be easy to compare.'}
        {' '}Round 1 ended {moment(meta.round_dates.round_1)} and round 2 ended {moment(meta.round_dates.round_2)}.
      </p>
      <GroupLines groups={summary.groups} />
      <details>
        <summary>The rate of each question. It changes a lot, so use it only as help.</summary>
        <ul className="plain-list">
          {summary.per_question.map((row) => (
            <li key={row.question}>
              Question {row.question + 1}: mentioned in {row.mentions} of {row.answers} answers.
            </li>
          ))}
        </ul>
      </details>
    </div>
  )
}

function Group({ title, items, busy, handlers, readOnly }) {
  return (
    <div>
      <h4>{title}</h4>
      <ul className="plain-list question-list">
        {items.map((item) =>
          readOnly ? (
            <li key={item.index} className="question-row">
              <span className="hint">Question {item.index + 1}</span>
              <p>
                <External>{item.question}</External>
              </p>
              {item.skipped ? <p className="hint">This question names the customer, so it is not asked.</p> : null}
            </li>
          ) : (
            <QuestionRow key={`${item.index}-${item.question}`} item={item} busy={busy} onEdit={handlers.edit} onRemove={handlers.remove} onNew={handlers.regenerate} />
          ),
        )}
      </ul>
    </div>
  )
}

function Questions({ state, busy, handlers }) {
  const [sure, setSure] = useState(false)
  const { draft, active, category, competitors } = state
  const confirmed = competitors?.status === 'approved'
  const enough = state.facts >= 3
  const reasons = [
    !category.ready ? category.reason : '',
    category.ready && !confirmed ? 'Confirm the competitors of this customer first.' : '',
    category.ready && !enough ? 'Add at least 3 facts about the product first.' : '',
  ].filter(Boolean)
  return (
    <section className="panel" aria-label="Questions">
      <h3>The 30 questions</h3>
      <p className="hint">
        The first 15 come from the kind of product, word for word. The other 15 are written for this customer from its facts and its competitors. After you approve them they are locked.
      </p>
      {active ? (
        <p className="notice notice-good">
          Questions set number {active.version} is locked and in use. Approved by <External>{active.approved_by ?? ''}</External> on {moment(active.approved_at)}.
        </p>
      ) : null}
      {!draft ? (
        <div className="actions">
          <button type="button" className="button button-main" disabled={busy || reasons.length > 0} onClick={handlers.make}>
            {active ? 'Make a new draft' : 'Make a draft'}
          </button>
          {reasons.map((reason) => (
            <span className="hint" key={reason}>
              {reason}
            </span>
          ))}
        </div>
      ) : (
        <>
          <p className="hint">Draft number {draft.version}. It is not used until you approve it.</p>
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
          <Group title="From the kind of product. They cannot be changed here." items={draft.questions.filter((q) => q.origin === 'category')} busy={busy} readOnly />
          {[1, 2, 3].map((tier) => (
            <Group
              key={tier}
              title={`About this customer. ${GROUPS[tier]}. ${draft.counts[String(tier)]} of 5.`}
              items={draft.questions.filter((q) => q.origin === 'customer' && q.tier === tier)}
              busy={busy}
              handlers={handlers}
            />
          ))}
          <div className="actions">
            <button type="button" className="button button-main" disabled={busy || !draft.ready} onClick={handlers.approve}>
              Approve and lock these questions
            </button>
            {sure ? (
              <>
                <button type="button" className="button button-bad" disabled={busy} onClick={() => { setSure(false); handlers.discard() }}>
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
        </>
      )}
      {state.reviews.length > 0 ? (
        <details className="log">
          <summary>Who did what</summary>
          <ul className="plain-list">
            {state.reviews.map((line, index) => (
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

export default function TrackingPanel({ state, busy, message, shown, handlers }) {
  if (!state) return <p className="hint" role="status">Loading.</p>
  return (
    <section aria-label="Tracking">
      <h2>
        Tracking for <External>{state.company.company_name}</External>
      </h2>
      {message ? (
        <p className="notice notice-bad" role="alert">
          {message}
        </p>
      ) : null}
      {state.category.ready ? (
        <p className="hint">
          Kind of product: <External>{state.category.category_name}</External>, set number {state.category.version}.
        </p>
      ) : (
        <p className="notice notice-bad">{state.category.reason}</p>
      )}
      <Competitors
        key={`${state.competitors?.reviewed_at ?? ''}-${state.competitors?.candidates?.length ?? 0}`}
        list={state.competitors}
        busy={busy}
        onFind={handlers.startCompetitors}
        onSave={handlers.saveCompetitors}
      />
      <Questions state={state} busy={busy} handlers={handlers} />
      <Rounds state={state} busy={busy} shown={shown} onNext={handlers.next} onRetry={handlers.retry} onShow={handlers.show} />
      <Weekly state={state} busy={busy} handlers={handlers} />
    </section>
  )
}
