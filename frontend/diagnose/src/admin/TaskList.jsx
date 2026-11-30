import { External } from './Markdown'
import { JOB_TEXT, dollars, kindText, moment, stateText } from './words'

const JOB_NAME = { plan: 'Making tasks', write_draft: 'Writing a draft' }

/** The tasks of one company, with a filter by state and the jobs that are running now. */
export default function TaskList({ tasks, jobs, states, filter, onFilter, onOpen, onWrite, onRetry, busyId }) {
  const active = jobs.filter((job) => job.status === 'queued' || job.status === 'running')
  const failed = jobs.filter((job) => job.status === 'failed').slice(0, 2)
  return (
    <section className="panel" aria-label="Tasks">
      <div className="panel-head">
        <h2>Tasks</h2>
        <label className="inline-field">
          Show
          <select value={filter} onChange={(event) => onFilter(event.target.value)}>
            <option value="">All tasks</option>
            {states.map((state) => (
              <option key={state} value={state}>
                {stateText(state)}
              </option>
            ))}
          </select>
        </label>
      </div>
      {active.map((job) => (
        <p key={job.id} className="notice" role="status">
          {JOB_NAME[job.kind] ?? 'Working'}. {JOB_TEXT[job.status]}.
        </p>
      ))}
      {failed.map((job) => (
        <p key={job.id} className="notice notice-bad" role="alert">
          {JOB_NAME[job.kind] ?? 'The work'} did not finish. {job.error}
        </p>
      ))}
      {tasks.length === 0 ? (
        <p className="empty">There are no tasks here yet. Pick a check above and make tasks from it.</p>
      ) : (
        <ul className="task-list">
          {tasks.map((task) => (
            <li key={task.id} className="task-row">
              <button type="button" className="task-open" onClick={() => onOpen(task.id)}>
                <span className="task-title">
                  <External>{task.title || kindText(task.kind)}</External>
                </span>
                <span className="task-meta">
                  {kindText(task.kind)}. {stateText(task.status)}.
                  {task.priority ? ` Priority ${task.priority}.` : ''}
                  {task.cost_estimate_usd ? ` About ${dollars(task.cost_estimate_usd)} to write.` : ''}
                </span>
              </button>
              {task.write_blocked ? <span className="hint">{task.write_blocked}</span> : null}
              {task.can_retry ? (
                <button type="button" className="button" disabled={busyId === task.id} onClick={() => onRetry(task.id)}>
                  Try again
                </button>
              ) : null}
              {task.can_write ? (
                <button type="button" className="button" disabled={busyId === task.id} onClick={() => onWrite(task.id)}>
                  Write a draft
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {jobs[0] ? <p className="hint">Last job started {moment(jobs[0].created_at)}.</p> : null}
    </section>
  )
}
