import { External } from './Markdown'
import { JOB_TEXT, SKIP_TEXT, dollars, kindText, moment, stateText } from './words'

const JOB_NAME = { plan: '生成任务', write_draft: '写稿', make_fix_tickets: '生成修复单', verify_ticket: '核验修复单' }

/** The tasks of one company, with a filter by state and the jobs that are running now. */
export default function TaskList({ tasks, jobs, states, filter, onFilter, onOpen, onWrite, onRetry, busyId }) {
  const active = jobs.filter((job) => job.status === 'queued' || job.status === 'running')
  const failed = jobs.filter((job) => job.status === 'failed').slice(0, 2)
  // Only the newest run counts. The jobs come newest first.
  const run = jobs.find((job) => job.kind === 'make_fix_tickets')
  const skipped = [...new Set((run?.status === 'done' ? run.result?.skipped ?? [] : []).map((item) => item.why))]
  return (
    <section className="panel" aria-label="任务">
      <div className="panel-head">
        <h2>任务</h2>
        <label className="inline-field">
          只看
          <select value={filter} onChange={(event) => onFilter(event.target.value)}>
            <option value="">全部任务</option>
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
          {JOB_NAME[job.kind] ?? '处理中'}：{JOB_TEXT[job.status]}。
        </p>
      ))}
      {failed.map((job) => (
        <p key={job.id} className="notice notice-bad" role="alert">
          {JOB_NAME[job.kind] ?? '这项工作'}没做成。{job.error}
        </p>
      ))}
      {skipped.map((why) => (
        <p key={why} className="notice" role="status">
          {SKIP_TEXT[why] ?? '有一张修复单这次跳过了。'}
        </p>
      ))}
      {tasks.length === 0 ? (
        <p className="empty">这里还没有任务。请在上面选一次诊断，再生成任务。</p>
      ) : (
        <ul className="task-list">
          {tasks.map((task) => (
            <li key={task.id} className="task-row">
              <button type="button" className="task-open" onClick={() => onOpen(task.id)}>
                <span className="task-title">
                  <External>{task.title || kindText(task.kind)}</External>
                </span>
                <span className="task-meta">
                  {kindText(task.kind)}。{stateText(task.status)}。
                  {task.priority ? `优先级 ${task.priority}。` : ''}
                  {task.cost_estimate_usd ? `写稿大约花 ${dollars(task.cost_estimate_usd)}。` : ''}
                  {task.line_open === false ? '这条工作线还没开通。' : ''}
                </span>
              </button>
              {task.write_blocked ? <span className="hint">{task.write_blocked}</span> : null}
              {task.can_retry ? (
                <button type="button" className="button" disabled={busyId === task.id} onClick={() => onRetry(task.id)}>
                  再试一次
                </button>
              ) : null}
              {task.can_write ? (
                <button type="button" className="button" disabled={busyId === task.id} onClick={() => onWrite(task.id)}>
                  写稿
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {jobs[0] ? <p className="hint">上一项工作开始于 {moment(jobs[0].created_at)}。</p> : null}
    </section>
  )
}
