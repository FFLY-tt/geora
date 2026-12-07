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
export default function TaskPage({ detail, onBack, onWrite, onRetry, onPublish, onRecheck, onSave, onApprove, onReject, busy, message }) {
  const { task, draft, approval, job, cost, published, wordpress, publish_job: publishJob, recheck_job: recheckJob } = detail
  const asked = (detail.change_requests ?? []).find((request) => !request.resolved)
  const rechecking = recheckJob && (recheckJob.status === 'queued' || recheckJob.status === 'running')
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
        回到任务列表
      </button>
      <h2>
        <External>{task.title || kindText(task.kind)}</External>
      </h2>
      <p className="task-meta">
        {kindText(task.kind)}。{stateText(task.status)}。到现在花了 {dollars(cost.spent_usd) || '$0.00'}，调用了 {cost.model_calls} 次。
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
          主要问题：<External>{task.plan.main_question}</External>
        </p>
      ) : null}

      {!draft ? (
        <div className="empty">
          {job && (job.status === 'queued' || job.status === 'running') ? (
            <p role="status">正在写稿，{JOB_TEXT[job.status]}。这个页面会自己更新。</p>
          ) : (
            <>
              {job?.status === 'failed' ? <p role="alert">上一次没做成。{job.error}</p> : null}
              {task.can_retry ? (
                <button type="button" className="button button-main" disabled={busy} onClick={onRetry}>
                  再试一次
                </button>
              ) : null}
              {task.write_blocked ? <p role="status">{task.write_blocked}</p> : null}
              {task.can_write ? (
                <button type="button" className="button button-main" disabled={busy} onClick={onWrite}>
                  写稿
                </button>
              ) : task.can_retry || task.write_blocked ? null : (
                <p>这个任务还没有稿子。</p>
              )}
            </>
          )}
        </div>
      ) : (
        <>
          {asked ? (
            <section className="callout callout-claims" aria-label="客户要求修改">
              <h3>客户要求修改</h3>
              <p>
                <External>{asked.requested_by}</External> 在 {moment(asked.created_at)} 写了：
              </p>
              <p>
                <External>{asked.reason}</External>
              </p>
              <p className="hint">先改稿，再点下面的按钮重新核对事实。核对完，稿子会自动回到客户那里。核对要花一点模型费用。</p>
              {rechecking ? (
                <p role="status">正在核对，{JOB_TEXT[recheckJob.status]}。这个页面会自己更新。</p>
              ) : (
                <>
                  {recheckJob?.status === 'failed' ? (
                    <p className="notice notice-bad" role="alert">
                      上一次没成功。<External>{recheckJob.error}</External>
                    </p>
                  ) : null}
                  <div className="actions">
                    <button type="button" className="button button-main" disabled={busy || editing} onClick={onRecheck}>
                      重新核对事实
                    </button>
                  </div>
                </>
              )}
            </section>
          ) : null}
          {needed.length > 0 ? (
            <section className="callout callout-needed" aria-label="还缺的事实">
              <h3>还缺这些事实</h3>
              <p className="hint">写稿的人在文中留了标记。请把事实补进事实库，或者把标记从文字里删掉。</p>
              <List items={needed} />
            </section>
          ) : null}
          {claims.length > 0 ? (
            <section className="callout callout-claims" aria-label="没有事实支持的说法">
              <h3>没有事实支持的说法</h3>
              <p className="hint">下面的文字里已经标出来了。批准以前，请改掉它们，或者补上事实。</p>
              <ul className="plain-list">
                {claims.map((claim, index) => (
                  <li key={index}>
                    <External>{claim.claim}</External> <span className="hint">原因：</span>
                    <External>{claim.reason}</External>
                  </li>
                ))}
              </ul>
            </section>
          ) : (
            <p className="notice notice-good">文字里的每个说法都有事实支持。</p>
          )}

          <div className="panel-head">
            <h3>稿子</h3>
            <span className="hint">
              第 {detail.version} 份，共 {Math.max(copies, detail.version)} 份
            </span>
            {canEdit && !editing ? (
              <button type="button" className="button" onClick={startEditing}>
                改文字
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
                标题
                <input value={parts.title} onChange={(event) => setParts({ ...parts, title: event.target.value })} />
              </label>
              <label>
                简短说明
                <textarea rows={2} value={parts.description} onChange={(event) => setParts({ ...parts, description: event.target.value })} />
              </label>
              <label>
                正文
                <textarea rows={22} value={parts.body} onChange={(event) => setParts({ ...parts, body: event.target.value })} />
              </label>
              <label>
                你的名字
                <input value={name} onChange={(event) => setName(event.target.value)} />
              </label>
              <div className="actions">
                <button type="submit" className="button button-main" disabled={busy}>
                  存成新的一份
                </button>
                <button type="button" className="button" onClick={() => setEditing(false)}>
                  取消
                </button>
              </div>
              <p className="hint">以前的那份会留着。</p>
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
                  <h4>指向网站其他页面的链接</h4>
                  <List items={draft.internal_links} />
                </>
              ) : null}
              {draft.schema ? (
                <details>
                  <summary>给搜索工具看的数据</summary>
                  <pre>
                    <External>{draft.schema}</External>
                  </pre>
                </details>
              ) : null}
            </div>
          )}

          {approval ? (
            <p className={`notice ${approval.decision === 'approved' ? 'notice-good' : 'notice-bad'}`} role="status">
              {approval.decision === 'approved' ? '已批准' : '已退回'}，批准人是 <External>{approval.approver}</External>，时间是 {moment(approval.decided_at)}。
              {approval.reason ? (
                <>
                  {' '}
                  原因：<External>{approval.reason}</External>
                </>
              ) : null}
            </p>
          ) : null}

          {task.status === 'approved' ? (
            <div className="decision">
              {publishJob && (publishJob.status === 'queued' || publishJob.status === 'running') ? (
                <p role="status">正在发布，{JOB_TEXT[publishJob.status]}。这个页面会自己更新。</p>
              ) : wordpress ? (
                <>
                  {publishJob?.status === 'failed' ? (
                    <p className="notice notice-bad" role="alert">
                      上一次没成功。<External>{publishJob.error}</External>
                    </p>
                  ) : null}
                  <div className="actions">
                    <button type="button" className="button button-main" disabled={busy} onClick={onPublish}>
                      发布到 WordPress
                    </button>
                    <span className="hint">
                      {wordpress.publish_status === 'publish' ? '文章会马上上线。' : '文章会在 WordPress 里存成草稿。'}
                    </span>
                  </div>
                </>
              ) : (
                <p className="hint">请先在第一页给这家公司连上 WordPress 网站，再回来发布。</p>
              )}
            </div>
          ) : null}
          {task.status === 'executed' && published ? (
            <div className="notice notice-good" role="status">
              <p>
                {published.status === 'publish' ? '文章已上线。' : '文章已在 WordPress 里存成草稿。'}{' '}
                {published.link ? (
                  <a href={published.link} target="_blank" rel="noreferrer noopener">
                    <External>打开文章</External>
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
                    为什么退回？用几句话说一下。
                    <textarea rows={3} value={reason} onChange={(event) => setReason(event.target.value)} required />
                  </label>
                  <div className="actions">
                    <button type="submit" className="button button-bad" disabled={busy || !reason.trim()}>
                      退回这份稿子
                    </button>
                    <button type="button" className="button" onClick={() => setRejecting(false)}>
                      取消
                    </button>
                  </div>
                </form>
              ) : (
                <div className="actions">
                  {claims.length > 0 ? (
                    <label className="check">
                      <input type="checkbox" checked={checked} onChange={(event) => setChecked(event.target.checked)} />标出的说法我都看过了
                    </label>
                  ) : null}
                  {hasMarker ? <span className="notice notice-bad">批准以前，请把缺的事实补上，或者把标记删掉。</span> : null}
                  <button type="button" className="button button-main" disabled={busy || hasMarker || (claims.length > 0 && !checked)} onClick={() => onApprove(name, claims.length > 0 && checked)}>
                    批准这份稿子
                  </button>
                  <button type="button" className="button" disabled={busy} onClick={() => setRejecting(true)}>
                    退回
                  </button>
                  <span className="hint">批准不会发布任何东西，只是把稿子标成可以用。</span>
                </div>
              )}
            </div>
          ) : null}
        </>
      )}

      <details className="log">
        <summary>这个任务的经过</summary>
        <ul className="plain-list">
          {detail.log.map((line, index) => (
            <li key={index}>{logText(line)}</li>
          ))}
        </ul>
      </details>
    </article>
  )
}
