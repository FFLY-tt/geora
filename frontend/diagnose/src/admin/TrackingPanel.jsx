import { useState } from 'react'
import { Competitors, QuestionRow } from './QuestionSetsPanel'
import BrandCheckPanel from './BrandCheckPanel'
import { External } from './Markdown'
import { dollars, moment } from './words'

const GROUPS = {
  1: '第一档：大词',
  2: '第二档：具体场景',
  3: '第三档：对比和替代品',
}

const ROUND_TEXT = {
  queued: '排队中',
  running: '正在做',
  done: '做完了',
  failed: '没做成',
  skipped: '这周没做',
}

const DAYS = ['星期一', '星期二', '星期三', '星期四', '星期五', '星期六', '星期日']
const hourText = (hour) => `${hour} 点`

const ACTION_TEXT = {
  draft_created: '生成了草稿',
  question_edited: '改了一道题',
  question_removed: '删掉了一道题',
  question_regenerated: '换了一道题',
  approved: '批准并锁定了题目',
  discarded: '不要这份草稿了',
}

const percent = (fraction) => (fraction === null || fraction === undefined ? '' : `${Math.round(fraction * 1000) / 10}%`)

/** The range is written as two numbers joined by a word. */
const rangeText = (summary) =>
  summary && summary.low !== null && summary.low !== undefined ? `${percent(summary.low)} 到 ${percent(summary.high)}` : ''

function Minutes({ seconds }) {
  if (seconds === null || seconds === undefined) return null
  return <>{seconds < 90 ? `${seconds} 秒` : `${Math.round(seconds / 60)} 分钟`}</>
}

/** The two groups of questions, counted apart. The first is the same set of questions as the free check, so it can be set next to the free page. */
function GroupLines({ groups }) {
  const rows = [
    ['和免费诊断相同的 15 道题', groups?.free_check],
    ['为这个客户写的 15 道题', groups?.customer],
  ].filter(([, group]) => group)
  if (rows.length === 0) return null
  return (
    <ul className="plain-list">
      {rows.map(([label, group]) => (
        <li key={label}>
          {label}：{group.answers} 个回答里有 {group.mentions} 个提到了公司，占 {percent(group.rate)}。正常范围是 {rangeText(group)}。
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
      {summary.answers} 个回答里有 {summary.mentions} 个提到了公司，占 {percent(summary.rate)}。正常范围是 {rangeText(summary)}。
      {' '}用了 <Minutes seconds={summary.seconds} />，花了 {dollars(summary.cost_usd)}。
      {summary.model_versions?.length ? (
        <>
          {' '}回答的模型是 <External>{summary.model_versions.join(', ')}</External>。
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
            第 {item.question_index + 1} 题，第 {item.sample} 个回答。{item.is_hit === true ? '提到了公司。' : item.is_hit === false ? '没提到公司。' : '判断不了。'}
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
    <section className="panel" aria-label="基线">
      <h3>基线</h3>
      <p className="hint">
        动手以前先测两轮，两轮至少隔 {state.gap_days} 天。每轮把每道题问 3 遍。两轮都做完，就合在一起锁定。
      </p>
      {!state.active ? <p className="hint">请先批准题目。</p> : null}
      {rounds.map((round) => (
        <div key={round.id}>
          <h4>
            第 {round.seq} 轮：{ROUND_TEXT[round.status] ?? '进行中'}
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
                这一轮再试一次
              </button>
            ) : null}
            {round.status === 'done' ? (
              <button type="button" className="button" disabled={busy} onClick={() => onShow(round.id)}>
                {shown?.round.id === round.id ? '收起回答' : '看回答'}
              </button>
            ) : null}
          </div>
          {shown?.round.id === round.id ? <Answers shown={shown} /> : null}
        </div>
      ))}
      {state.active && !baseline ? (
        <div className="actions">
          <button type="button" className="button button-main" disabled={busy || !next.can_start} onClick={onNext}>
            {rounds.length === 0 ? '开始第一轮' : '开始第二轮'}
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
        {label}：{ROUND_TEXT[round.status] ?? '进行中'}
      </h5>
      {round.status === 'skipped' || round.status === 'failed' ? (
        <p className="notice notice-bad">
          <External>{round.error_reason ?? ''}</External>
        </p>
      ) : null}
      {round.summary?.model_changed ? (
        <p className="notice notice-bad">
          这一轮 AI 用的模型和基线时不一样，看数字时要小心。这一轮照样算数。
        </p>
      ) : null}
      <RoundSummary round={round} />
      {round.status === 'failed' ? (
        <button type="button" className="button" disabled={busy} onClick={() => onRetry(round.id)}>
          这一轮再试一次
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
        星期几
        <select value={day} onChange={(event) => setDay(event.target.value)}>
          {DAYS.map((name, index) => (
            <option key={name} value={index}>
              {name}
            </option>
          ))}
        </select>
      </label>
      <label>
        几点
        <select value={hour} onChange={(event) => setHour(event.target.value)}>
          {Array.from({ length: 24 }, (_, value) => (
            <option key={value} value={value}>
              {hourText(value)}
            </option>
          ))}
        </select>
      </label>
      <label>
        时区
        <input value={zone} onChange={(event) => setZone(event.target.value)} />
      </label>
    </div>
  )
  return (
    <section className="panel" aria-label="每周追踪">
      <h3>每周追踪</h3>
      <p className="hint">每周用和基线同一个 AI 工具，把同样的题再问一遍，每题 3 次。</p>
      {!schedule.started ? (
        <>
          {form}
          <div className="actions">
            <button type="button" className="button button-main" disabled={busy || !schedule.can_start} onClick={() => handlers.startWeekly(parts)}>
              开始每周追踪
            </button>
          </div>
        </>
      ) : (
        <>
          <p className={schedule.state === 'active' ? 'notice notice-good' : 'notice'}>
            {schedule.state === 'active'
              ? `每周追踪开着。下一轮开始于 ${moment(schedule.next_run)}。`
              : '每周追踪暂停了。你重新开始以前，不会再做新的一轮。'}
          </p>
          {form}
          <div className="actions">
            <button type="button" className="button" disabled={busy} onClick={() => handlers.saveSchedule(parts)}>
              保存时间
            </button>
            {schedule.state === 'active' ? (
              <button type="button" className="button" disabled={busy} onClick={handlers.pauseWeekly}>
                暂停每周追踪
              </button>
            ) : (
              <button type="button" className="button button-main" disabled={busy} onClick={handlers.resumeWeekly}>
                重新开始
              </button>
            )}
            <button type="button" className="button" disabled={busy} onClick={handlers.runWeekly}>
              现在就做这一周
            </button>
          </div>
        </>
      )}
      {state.previous ? (
        <p className="notice">
          题目换过了。旧题会和新题一起再跑到 {moment(schedule.parallel_until)}。这段时间每周要做两轮，花费是平时的两倍。到期以后，新题用它最早的两轮建立自己的基线。
        </p>
      ) : null}
      {weekly.length === 0 && older.length === 0 ? <p className="hint">还没有做过每周的一轮。</p> : null}
      <ul className="plain-list">
        {weekly.map((round) => (
          <WeeklyRound key={round.id} round={round} label={`第 ${round.seq} 周，第 ${state.active.version} 套题`} busy={busy} onRetry={handlers.retry} />
        ))}
        {older.map((round) => (
          <WeeklyRound key={round.id} round={round} label={`第 ${round.seq} 周，旧的第 ${state.previous.version} 套题`} busy={busy} onRetry={handlers.retry} />
        ))}
      </ul>
    </section>
  )
}

const VERDICT_TEXT = {
  'Up, beyond normal wobble': '上升，超出了正常起伏',
  'Down, beyond normal wobble': '下降，超出了正常起伏',
  'Within normal wobble': '在正常起伏以内',
}

const MILESTONE_TEXT = {
  'First seen, watching': '第一次出现，继续观察',
  'Seen again': '又出现了',
  'Seen once only': '只出现过一次',
}

// Fewer points than this make no line worth drawing.
const MIN_POINTS = 3

const GROUP_NAMES = {
  all: '全部题目',
  free_check: '和免费诊断相同的 15 道题',
  customer: '为这个客户写的 15 道题',
}

const points = (value) => `${Math.round(Math.abs(value) * 1000) / 10}`
const signed = (value) => `${value < 0 ? '低' : '高'} ${points(value)}`
const shortDate = (iso) => (iso ? new Date(iso).toLocaleDateString('zh-CN', { month: 'long', day: 'numeric' }) : '')

/** One line: the rolling rate with its normal range as a band, the baseline as a flat line, and a mark where the questions or the model changed. */
function TrendChart({ trend }) {
  const series = trend.series.filter((point) => point.rolling)
  if (series.length === 0) return <p className="hint">图表要等第一轮每周追踪做完才有。</p>
  if (series.length < MIN_POINTS) return <p className="notice">再测 {MIN_POINTS - series.length} 周就能看到趋势线。</p>
  const width = 640
  const height = 220
  const pad = { left: 44, right: 12, top: 12, bottom: 28 }
  const top = Math.max(0.1, Math.ceil(Math.max(...series.map((p) => Math.max(p.rolling.high ?? 0, p.baseline_high ?? 0))) * 10) / 10)
  const x = (index) => pad.left + (series.length === 1 ? (width - pad.left - pad.right) / 2 : (index * (width - pad.left - pad.right)) / (series.length - 1))
  const y = (rate) => pad.top + (1 - rate / top) * (height - pad.top - pad.bottom)
  const line = series.map((p, i) => `${i === 0 ? 'M' : 'L'}${x(i)},${y(p.rolling.rate)}`).join(' ')
  const band = [...series.map((p, i) => `${x(i)},${y(p.rolling.high)}`), ...series.map((p, i) => `${x(series.length - 1 - i)},${y(series[series.length - 1 - i].rolling.low)}`)].join(' ')
  const ticks = [0, top / 2, top]
  const baselines = []
  series.forEach((p, i) => {
    if (p.baseline_rate === null || p.baseline_rate === undefined) return
    const last = baselines[baselines.length - 1]
    if (last && last.version === p.set_version) last.to = i
    else baselines.push({ version: p.set_version, from: i, to: i, rate: p.baseline_rate })
  })
  const changes = trend.set_changes
    .map((change) => ({ ...change, index: series.findIndex((p) => p.set_version === change.set_version) }))
    .filter((change) => change.index > 0)
  return (
    <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="每周的滚动提及率、它的正常范围和基线" style={{ width: '100%', maxWidth: width }}>
      {ticks.map((tick) => (
        <g key={tick}>
          <line x1={pad.left} x2={width - pad.right} y1={y(tick)} y2={y(tick)} stroke="currentColor" strokeOpacity="0.12" />
          <text x={pad.left - 6} y={y(tick) + 4} textAnchor="end" fontSize="11" fill="currentColor">{`${Math.round(tick * 100)}%`}</text>
        </g>
      ))}
      <polygon points={band} fill="var(--chart-line, #2f6fb0)" fillOpacity="0.18" />
      {baselines.map((b) => (
        <line key={b.version} x1={x(b.from) - 8} x2={x(b.to) + 8} y1={y(b.rate)} y2={y(b.rate)} stroke="currentColor" strokeOpacity="0.6" strokeDasharray="5 4" strokeWidth="1.5" />
      ))}
      {changes.map((change) => (
        <g key={change.set_version}>
          <line x1={x(change.index) - 6} x2={x(change.index) - 6} y1={pad.top} y2={height - pad.bottom} stroke="currentColor" strokeOpacity="0.5" strokeWidth="1.5" />
          <text x={x(change.index) - 10} y={pad.top + 10} textAnchor="end" fontSize="11" fill="currentColor">题目换了</text>
        </g>
      ))}
      <path d={line} fill="none" stroke="var(--chart-line, #2f6fb0)" strokeWidth="2" strokeLinejoin="round" />
      {series.map((p, i) => (
        <g key={p.round_id}>
          <circle cx={x(i)} cy={y(p.rolling.rate)} r="4" fill="var(--chart-line, #2f6fb0)" stroke="var(--surface, #fff)" strokeWidth="2" />
          {p.model_changed ? <path d={`M${x(i)},${height - pad.bottom + 3} l5,5 l-5,5 l-5,-5 z`} fill="currentColor" /> : null}
          {series.length < 9 || i % Math.ceil(series.length / 8) === 0 ? (
            <text x={x(i)} y={height - 4} textAnchor="middle" fontSize="11" fill="currentColor">{shortDate(p.finished_at)}</text>
          ) : null}
        </g>
      ))}
    </svg>
  )
}

function Verdicts({ trend }) {
  const latest = trend.latest
  if (!latest) return null
  return (
    <div>
      <h4>和基线比</h4>
      <p className="hint">滚动比例看的是最近 {latest.rounds_in_window} 轮。</p>
      <ul className="plain-list">
        {Object.keys(GROUP_NAMES).map((group) => {
          const entry = latest.groups[group]
          const comparison = entry?.comparison
          if (!entry?.rolling) return null
          return (
            <li key={group}>
              <strong>{GROUP_NAMES[group]}：</strong> {comparison ? VERDICT_TEXT[comparison.verdict] ?? comparison.verdict : '还没有结论'}。
              {comparison ? (
                <>
                  {' '}滚动比例是 {percent(comparison.rolling_rate)}，基线是 {percent(comparison.baseline_rate)}。差值在 {signed(comparison.low)} 和 {signed(comparison.high)} 个百分点之间。
                </>
              ) : (
                <> 滚动比例是 {percent(entry.rolling.rate)}。</>
              )}
            </li>
          )
        })}
      </ul>
      {trend.baseline_difference ? (
        <p className="hint">比一比大小：基线的两轮差了 {Math.abs(trend.baseline_difference.rate_points)} 个百分点。这是动手以前测到的正常起伏。</p>
      ) : null}
    </div>
  )
}

function Trend({ trend }) {
  if (!trend) return null
  const notYet = trend.state === 'not_yet_mentioned'
  return (
    <section className="panel" aria-label="趋势">
      <h3>趋势</h3>
      {trend.waiting_for_baseline ? <p className="notice">新题还在建自己的基线。基线锁定以后才会开始比较。</p> : null}
      <p className={notYet ? 'notice' : 'notice notice-good'}>
        {notYet
          ? `还没被提到。一开始 AI 提到公司的回答不到 ${Math.round(trend.threshold * 100)}%，所以第一次被提到最重要。`
          : '已被提到。一开始 AI 就提到过公司，所以重点看和基线比的趋势。'}
      </p>
      <TrendChart trend={trend} />
      {trend.series.filter((p) => p.rolling).length >= MIN_POINTS ? (
        <p className="hint">线是最近 {trend.window} 轮的滚动比例。色带是它的正常范围。虚线是基线。某一周下面有菱形，说明那周 AI 用了不一样的模型。</p>
      ) : null}
      <Verdicts trend={trend} />
      {notYet ? (
        <div>
          <h4>第一次被提到</h4>
          {trend.milestones.length === 0 ? <p className="hint">还没有哪道题被提到。</p> : null}
          <ul className="plain-list">
            {trend.milestones.map((m) => (
              <li key={m.question}>
                第 {m.question + 1} 题：{MILESTONE_TEXT[m.status] ?? m.status}。<External>{m.text}</External>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <details>
        <summary>最近 {trend.window} 轮每道题的比例。它起伏很大，只能当参考。</summary>
        <ul className="plain-list">
          {trend.per_question.map((row) => (
            <li key={row.question}>
              第 {row.question + 1} 题：{row.answers} 个回答里有 {row.mentions} 个提到了公司。
            </li>
          ))}
        </ul>
      </details>
    </section>
  )
}

function Baseline({ baseline }) {
  const { summary, meta } = baseline
  const combined = summary.combined
  return (
    <div aria-label="已锁定的基线">
      <h4>基线已锁定</h4>
      <p className="notice notice-good">
        锁定于 {moment(baseline.locked_at)}，以后不能改。两轮合起来，{combined.answers} 个回答里有 {combined.mentions} 个提到了公司，占 {percent(combined.rate)}。正常范围是 {rangeText(combined)}。
      </p>
      <p className="hint">
        第一轮是 {percent(summary.round_1.rate)}，第二轮是 {percent(summary.round_2.rate)}。两轮差了 {Math.abs(summary.difference.rate_points)} 个百分点，这就是我们测到的正常起伏。
      </p>
      <p className="hint">
        用的是第 {meta.set_version} 套题，测的工具是 <External>{meta.engine}</External>。
        {' '}回答的模型是 <External>{[...new Set([...(meta.model_versions.round_1 ?? []), ...(meta.model_versions.round_2 ?? [])])].join(', ')}</External>。
        {meta.same_model_versions ? '' : ' 两轮用的模型不一样，比较时要小心。'}
        {' '}第 1 轮结束于 {moment(meta.round_dates.round_1)}，第 2 轮结束于 {moment(meta.round_dates.round_2)}。
      </p>
      <GroupLines groups={summary.groups} />
      <details>
        <summary>每道题的比例。它起伏很大，只能当参考。</summary>
        <ul className="plain-list">
          {summary.per_question.map((row) => (
            <li key={row.question}>
              第 {row.question + 1} 题：{row.answers} 个回答里有 {row.mentions} 个提到了公司。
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
              <span className="hint">第 {item.index + 1} 题</span>
              <p>
                <External>{item.question}</External>
              </p>
              {item.skipped ? <p className="hint">这道题里有客户的名字，所以不问。</p> : null}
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
    category.ready && !confirmed ? '请先保存这个客户的竞品名单。' : '',
    category.ready && !enough ? '请先添加至少 3 条产品事实。' : '',
  ].filter(Boolean)
  return (
    <section className="panel" aria-label="题目">
      <h3>30 道题</h3>
      <p className="hint">
        前 15 道原样取自这个行业的题。后 15 道是根据这个客户的事实和竞品写的。你批准以后就锁死。
      </p>
      {active ? (
        <p className="notice notice-good">
          第 {active.version} 套题已锁定，正在使用。批准人是 <External>{active.approved_by ?? ''}</External>，时间是 {moment(active.approved_at)}。
        </p>
      ) : null}
      {!draft ? (
        <div className="actions">
          <button type="button" className="button button-main" disabled={busy || reasons.length > 0} onClick={handlers.make}>
            {active ? '生成新草稿' : '生成草稿'}
          </button>
          {reasons.map((reason) => (
            <span className="hint" key={reason}>
              {reason}
            </span>
          ))}
        </div>
      ) : (
        <>
          <p className="hint">第 {draft.version} 份草稿。你批准以前不会用它。</p>
          {draft.problems.length > 0 ? (
            <div className="notice notice-bad" role="alert">
              <p>现在还不能批准。</p>
              <ul className="plain-list">
                {draft.problems.map((problem, index) => (
                  <li key={index}>
                    <External>{problem}</External>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <p className="notice notice-good">全部通过，可以批准</p>
          )}
          <Group title="取自这个行业的题，这里不能改。" items={draft.questions.filter((q) => q.origin === 'category')} busy={busy} readOnly />
          {[1, 2, 3].map((tier) => (
            <Group
              key={tier}
              title={`为这个客户写的。${GROUPS[tier]}。已有 ${draft.counts[String(tier)]} 道，共 5 道。`}
              items={draft.questions.filter((q) => q.origin === 'customer' && q.tier === tier)}
              busy={busy}
              handlers={handlers}
            />
          ))}
          <div className="actions">
            <button type="button" className="button button-main" disabled={busy || !draft.ready} onClick={handlers.approve}>
              批准并锁定
            </button>
            {sure ? (
              <>
                <button type="button" className="button button-bad" disabled={busy} onClick={() => { setSure(false); handlers.discard() }}>
                  确定，不要了
                </button>
                <button type="button" className="button" onClick={() => setSure(false)}>
                  留着
                </button>
              </>
            ) : (
              <button type="button" className="button" disabled={busy} onClick={() => setSure(true)}>
                不要这份草稿
              </button>
            )}
          </div>
        </>
      )}
      {state.reviews.length > 0 ? (
        <details className="log">
          <summary>修改记录</summary>
          <ul className="plain-list">
            {state.reviews.map((line, index) => (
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

export default function TrackingPanel({ state, busy, message, shown, handlers, brand = null }) {
  if (!state) return <p className="hint" role="status">Loading.</p>
  return (
    <section aria-label="追踪">
      <h2>
        <External>{state.company.company_name}</External> 的追踪
      </h2>
      {message ? (
        <p className="notice notice-bad" role="alert">
          {message}
        </p>
      ) : null}
      {state.category.ready ? (
        <p className="hint">
          行业：<External>{state.category.category_name}</External>，第 {state.category.version} 套题。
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
      <Trend trend={state.trend} />
      <BrandCheckPanel brand={brand} busy={busy} onStart={handlers.startBrandCheck} onFacts={handlers.goFacts} />
    </section>
  )
}
