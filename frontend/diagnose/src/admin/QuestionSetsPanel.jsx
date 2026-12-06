import { useState } from 'react'
import { External } from './Markdown'
import { moment } from './words'

const GROUPS = {
  1: { title: '第一档：问整个行业', hint: '像真人对 AI 说话，一句完整的话。5 道题从不同角度问：最好的、价格和免费版、最容易上手、业内人推荐什么、最大的痛点。题里不写任何产品名。' },
  2: { title: '第二档：具体场景', hint: '每道题只写一个买家场景，比如小团队、远程团队或代理公司。其中 2 道是“怎么做”的问题。题里不写任何产品名。' },
  3: { title: '第三档：找替代品', hint: '每道题找一个竞品的替代品，5 道题用 5 个不同的竞品。不用“A 和 B 哪个好”的写法。竞品名取自你勾上的名单。' },
}

const PASTE_LABEL = '自己写的题，一行一道，按第一档 5 道、第二档 5 道、第三档 5 道的顺序'

const ACTION_TEXT = {
  draft_created: '生成了草稿',
  question_edited: '改了一道题',
  question_removed: '删掉了一道题',
  question_regenerated: '换了一道题',
  approved: '批准并锁定了这套题',
  discarded: '不要这份草稿了',
  competitors_suggested: 'AI 的建议：预先选好了竞品名单',
  competitors_decided: '你的决定：保存了竞品名单',
  draft_replaced: '丢掉旧草稿，换了一份新的',
  diagnoses_released: '放行了在等的诊断',
}

const SHOWN_AT_FIRST = 20

/** What the AI suggested for a name that nobody has decided on yet. A decided name starts from what was saved. */
const undecided = (item) => Boolean(item.suggestion) && !item.decided

export function Competitors({ list, busy, onFind, onSave }) {
  const candidates = list?.candidates ?? []
  const saved = list?.status === 'approved'
  const [kept, setKept] = useState(() => {
    const start = new Set(list?.selected ?? [])
    for (const item of candidates) if (undecided(item) && item.suggestion.direct && !item.suggestion.same_as) start.add(item.name)
    return start
  })
  const [removed, setRemoved] = useState([])
  const [added, setAdded] = useState('')
  const [shown, setShown] = useState(SHOWN_AT_FIRST)
  // sameAs: a name that is another way of writing a main name, {alias: main name}. It starts from what was saved, then from the AI.
  const [sameAs, setSameAs] = useState(() => {
    const start = {}
    for (const [main, aliases] of Object.entries(list?.aliases ?? {})) for (const alias of aliases) start[alias] = main
    for (const item of candidates) {
      const target = item.suggestion?.same_as
      if (undecided(item) && target && !start[item.name]) start[item.name] = target
    }
    // A name that is the main name of a group is never an alias itself.
    for (const main of new Set(Object.values(start))) delete start[main]
    return start
  })
  const all = [...candidates].filter((item) => !removed.includes(item.name)).sort((x, y) => (y.mentions_total ?? y.mentions) - (x.mentions_total ?? x.mentions) || x.name.localeCompare(y.name))
  const names = all.slice(0, shown)
  const hidden = all.length - names.length
  const mainsWithAliases = new Set(Object.values(sameAs))
  const groups = Object.entries(sameAs).reduce((found, [alias, main]) => ({ ...found, [main]: [...(found[main] ?? []), alias] }), {})
  const merged = Object.entries(groups).map(([name, aliases]) => ({ name, aliases }))
  const aliasesOf = (name) => groups[name] ?? []
  const pickSame = (name, main) => {
    const next = { ...sameAs }
    if (main) next[name] = main
    else delete next[name]
    setSameAs(next)
  }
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
  const suggested = candidates.some(undecided)
  return (
    <section className="panel" aria-label="竞品">
      <h3>第一步：挑出真正的竞品</h3>
      <p className="hint">下面是 AI 回答里提到过的产品。勾上真正的竞品。只有勾上的，才会出现在对比题里。</p>
      {suggested ? <p className="notice">AI 已经帮你预先选好了，你只需要检查一遍，然后保存。</p> : null}
      <div className="actions">
        <button type="button" className="button" disabled={busy} onClick={onFind}>
          重新从 AI 回答里找
        </button>
        {list ? <span className="hint">{saved ? `已保存，${moment(list.reviewed_at)}。` : '还没保存过。'}</span> : null}
      </div>
      {list ? (
        <>
          {all.length === 0 ? <p className="hint">还没有找到名字。</p> : null}
          <ul className="plain-list">
            {names.map((item) => {
              const isAlias = Boolean(sameAs[item.name])
              const savedTogether = JSON.stringify(list?.aliases?.[item.name] ?? []) === JSON.stringify(aliasesOf(item.name))
              const count = savedTogether && item.mentions_total !== undefined ? item.mentions_total : item.mentions
              return (
                <li key={item.name} style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '0.25rem 0.75rem' }}>
                  {isAlias ? (
                    <span>
                      <External>{item.name}</External>
                    </span>
                  ) : (
                    <label className="check">
                      <input type="checkbox" checked={kept.has(item.name)} onChange={() => toggle(item.name)} />
                      <External>{item.name}</External>
                    </label>
                  )}
                  <span className="hint">
                    {isAlias ? (
                      <>
                        和 <External>{sameAs[item.name]}</External> 算同一个。
                      </>
                    ) : (
                      <>{item.source === 'manual' ? '手动添加' : `AI 提到 ${count} 次`}</>
                    )}
                  </span>
                  {undecided(item) && !item.suggestion.direct && item.suggestion.reason ? <span className="hint">{item.suggestion.reason}</span> : null}
                  {mainsWithAliases.has(item.name) ? null : (
                    <label className="inline-field">
                      是不是别的名字的另一种写法？
                      <select value={sameAs[item.name] ?? ''} onChange={(event) => pickSame(item.name, event.target.value)}>
                        <option value="">不是，它是独立的产品</option>
                        {all
                          .filter((other) => other.name !== item.name && !sameAs[other.name])
                          .map((other) => (
                            <option key={other.name} value={other.name}>
                              {other.name}
                            </option>
                          ))}
                      </select>
                    </label>
                  )}
                  <button type="button" className="link-button" onClick={() => setRemoved([...removed, item.name])}>
                    删掉
                  </button>
                </li>
              )
            })}
          </ul>
          {hidden > 0 ? (
            <div className="actions">
              <button type="button" className="button" onClick={() => setShown(shown + SHOWN_AT_FIRST)}>
                再显示 {Math.min(hidden, SHOWN_AT_FIRST)} 个
              </button>
            </div>
          ) : null}
          <label>
            漏了的竞品，写在这里，用逗号分开
            <input value={added} onChange={(event) => setAdded(event.target.value)} />
          </label>
          <div className="actions">
            <button
              type="button"
              className="button button-main"
              disabled={busy}
              onClick={() => onSave({ selected: [...kept, ...extra].filter((name) => !removed.includes(name) && !sameAs[name]), added: extra, removed, merged })}
            >
              保存竞品名单
            </button>
          </div>
        </>
      ) : null}
    </section>
  )
}

export function QuestionRow({ item, busy, onEdit, onRemove, onNew }) {
  const [text, setText] = useState(item.question)
  const changed = text.trim() !== item.question
  return (
    <li className="question-row">
      <label>
        <span className="hint">第 {item.index + 1} 题</span>
        <textarea rows={2} value={text} onChange={(event) => setText(event.target.value)} />
      </label>
      {!item.question.trim() ? (
        <p className="notice notice-bad">这里还空着。点“换一道”补上，或者自己写一道。</p>
      ) : item.issues.length > 0 ? (
        <p className="notice notice-bad">
          这道题有问题：<External>{item.issues[0]}</External>
        </p>
      ) : null}
      {item.notes?.length > 0 ? (
        <p className="notice">
          提醒：<External>{item.notes[0]}</External>
        </p>
      ) : null}
      <div className="actions">
        <button type="button" className="button" disabled={busy || !changed || !text.trim()} onClick={() => onEdit(item.index, text)}>
          保存修改
        </button>
        <button type="button" className="button" disabled={busy} onClick={() => onNew(item.index)}>
          换一道
        </button>
        <button type="button" className="button" disabled={busy || !item.question.trim()} onClick={() => onRemove(item.index)}>
          删掉
        </button>
      </div>
    </li>
  )
}

/** The words of the category, like CRM. Every question needs one of them, so a set cannot be approved without them. */
function TermsBox({ busy, onSave }) {
  const [text, setText] = useState('')
  return (
    <div className="notice notice-bad" role="alert">
      <p>这个行业还没有品类词，请先填。</p>
      <label>
        品类词，用逗号分开
        <input value={text} onChange={(event) => setText(event.target.value)} />
      </label>
      <p className="hint">例如：CRM, CRM software。每道题里至少要有一个。</p>
      <div className="actions">
        <button type="button" className="button button-main" disabled={busy || !text.trim()} onClick={() => onSave(text)}>
          保存品类词
        </button>
      </div>
    </div>
  )
}

/** The box to paste 15 questions that a person wrote. With a draft in place, the new draft takes its place after a second click. */
function PasteBox({ hasDraft, busy, onPaste }) {
  const [text, setText] = useState('')
  const [sure, setSure] = useState(false)
  const lines = text.split('\n').filter((line) => line.trim()).length
  const send = () => {
    setSure(false)
    onPaste(text)
  }
  return (
    <details className="log" open={!hasDraft}>
      <summary>自己写 15 道题</summary>
      <label>
        {PASTE_LABEL}
        <textarea rows={10} value={text} onChange={(event) => setText(event.target.value)} />
      </label>
      <p className="hint">现在写了 {lines} 道。要正好 15 道。保存成草稿以后，会照常检查每一道题。</p>
      <div className="actions">
        {hasDraft && sure ? (
          <>
            <button type="button" className="button button-bad" disabled={busy || lines === 0} onClick={send}>
              确定，换掉现在的草稿
            </button>
            <button type="button" className="button" onClick={() => setSure(false)}>
              先不换
            </button>
          </>
        ) : (
          <button type="button" className="button" disabled={busy || lines === 0} onClick={hasDraft ? () => setSure(true) : send}>
            用我写的题做草稿
          </button>
        )}
      </div>
    </details>
  )
}

/** What the work in the background is doing, in plain words. */
function Progress({ job }) {
  return (
    <p className="notice" role="status">
      正在生成，已经有 {job.done} 道，共 {job.total} 道。可以先去做别的事，回来再看。
    </p>
  )
}

function Draft({ draft, reviews, competitors, busy, job, message, onTerms, onMake, onReplace, onEdit, onRemove, onNew, onApprove, onDiscard, onPaste }) {
  const [sure, setSure] = useState(false)
  const [sureNew, setSureNew] = useState(false)
  const working = job?.status === 'queued' || job?.status === 'running'
  const stuck = busy || working
  const problem = message ? (
    <p className="notice notice-bad" role="alert">
      {message}
    </p>
  ) : null
  if (!draft) {
    return (
      <section className="panel" aria-label="草稿">
        <h3>第二步：生成 15 道题</h3>
        <p className="hint">还没有草稿。你检查并批准以后，免费诊断才会用这套题。</p>
        {problem}
        {working ? <Progress job={job} /> : null}
        <div className="actions">
          <button type="button" className="button button-main" disabled={stuck || competitors?.status !== 'approved'} onClick={onMake}>
            生成题目，大约 1 到 2 分钟
          </button>
          {competitors?.status !== 'approved' ? <span className="hint">请先保存竞品名单。</span> : null}
        </div>
        <PasteBox hasDraft={false} busy={stuck} onPaste={onPaste} />
      </section>
    )
  }
  return (
    <section className="panel" aria-label="草稿">
      <h3>第二步：生成 15 道题</h3>
      <p className="hint">这是第 {draft.version} 份草稿。你批准以前，免费诊断不会用它。批准以后它就锁死，不能再改。</p>
      {problem}
      {working ? <Progress job={job} /> : null}
      <PasteBox hasDraft busy={stuck} onPaste={onPaste} />
      <h3>第三步：检查题目</h3>
      {draft.needs_category_terms ? <TermsBox busy={stuck} onSave={onTerms} /> : null}
      {draft.problems.length > 0 ? (
        <div className="notice notice-bad" role="alert">
          <p>还有 {draft.problems.length} 道题没通过。</p>
          <ul className="plain-list">
            {draft.problems.map((problemLine, index) => (
              <li key={index}>
                <External>{problemLine}</External>
              </li>
            ))}
          </ul>
        </div>
      ) : draft.needs_category_terms ? null : (
        <p className="notice notice-good">全部通过，可以批准</p>
      )}
      {[1, 2, 3].map((group) => (
        <div key={group}>
          <h4>
            {GROUPS[group].title}。已有 {draft.counts[String(group)]} 道，共 5 道。
          </h4>
          <p className="hint">{GROUPS[group].hint}</p>
          <ul className="plain-list question-list">
            {draft.questions
              .filter((item) => item.tier === group)
              .map((item) => (
                <QuestionRow key={`${item.index}-${item.question}`} item={item} busy={stuck} onEdit={onEdit} onRemove={onRemove} onNew={onNew} />
              ))}
          </ul>
        </div>
      ))}
      <div className="actions">
        <button type="button" className="button button-main" disabled={stuck || !draft.ready} onClick={onApprove}>
          批准并锁定
        </button>
        {sureNew ? (
          <>
            <button type="button" className="button button-bad" disabled={stuck || competitors?.status !== 'approved'} onClick={() => { setSureNew(false); onReplace() }}>
              确定，重新生成
            </button>
            <button type="button" className="button" onClick={() => setSureNew(false)}>
              留着这份草稿
            </button>
          </>
        ) : (
          <button type="button" className="button" disabled={stuck || competitors?.status !== 'approved'} onClick={() => setSureNew(true)}>
            按新的竞品名单重新生成
          </button>
        )}
        {sure ? (
          <>
            <button type="button" className="button button-bad" disabled={stuck} onClick={() => { setSure(false); onDiscard() }}>
              确定，不要了
            </button>
            <button type="button" className="button" onClick={() => setSure(false)}>
              留着
            </button>
          </>
        ) : (
          <button type="button" className="button" disabled={stuck} onClick={() => setSure(true)}>
            不要这份草稿
          </button>
        )}
      </div>
      {reviews.length > 0 ? (
        <details className="log">
          <summary>修改记录</summary>
          <ul className="plain-list">
            {reviews.map((line, index) => (
              <li key={index}>
                {moment(line.at)}，<External>{line.actor}</External>：{ACTION_TEXT[line.action] ?? '改了草稿'}。
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  )
}

/** The review of question sets: pick a kind of product, keep its competitors, then check the questions of the next set. */
export default function QuestionSetsPanel({ categories, categoryId, onPick, competitors, draft, reviews, busy, message, handlers, job = null, draftMessage = '' }) {
  const chosen = categories.find((item) => item.category_id === categoryId)
  return (
    <section className="panel" aria-label="问题集">
      <h2>问题集</h2>
      <p className="hint">
        这里决定免费诊断在每个行业问 AI 哪 15 道题。批准以后就锁死，以后的测量都用这套题。
      </p>
      {message ? (
        <p className="notice notice-bad" role="alert">
          {message}
        </p>
      ) : null}
      {categories.length === 0 ? (
        <p className="hint">还没有行业。</p>
      ) : (
        <label className="inline-field">
          选行业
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
          现在免费诊断用的是第 {chosen.current_version} 套题。{chosen.tiered ? '' : '这套题还没分档。'}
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
            job={job}
            message={draftMessage}
            onPaste={handlers.paste}
            onTerms={handlers.saveTerms}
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
