import { External } from './Markdown'
import { dollars, moment } from './words'

const TONE_TEXT = { positive: '正面', neutral: '中性', negative: '负面' }
const VERDICT_TEXT = { consistent: '和事实库一致', contradicts: '和事实库矛盾', not_in_library: '事实库里没有' }
const VERDICT_CLASS = { consistent: 'notice notice-good', contradicts: 'notice notice-bad', not_in_library: 'notice' }
const ACTIVE = ['queued', 'running']

/** The pages an answer used, once each. */
function Pages({ pages }) {
  const unique = [...new Set(pages)]
  if (unique.length === 0) return <p className="hint">这个回答没有列出网页。</p>
  return (
    <ul className="plain-list">
      {unique.map((page) => (
        <li key={page}>
          <External>{page}</External>
        </li>
      ))}
    </ul>
  )
}

function Result({ check }) {
  return (
    <div>
      <p>
        整体语气：<strong>{TONE_TEXT[check.tone] ?? '没有判断出来'}</strong>
        {check.tone_reason ? (
          <>
            。<External>{check.tone_reason}</External>
          </>
        ) : null}
      </p>
      <p className="hint">
        花费 {dollars(check.cost_usd) || '不知道'}，问了 {check.calls ?? 0} 次。
        {check.answers[0]?.model_version ? (
          <>
            {' '}回答的模型是 <External>{check.answers[0].model_version}</External>。
          </>
        ) : null}
      </p>
      {check.answers.map((answer) => (
        <details key={answer.question} className="log" open>
          <summary>
            <External>{answer.question}</External>
          </summary>
          <p>
            <External>{answer.answer_text}</External>
          </p>
          <h4>说法对照</h4>
          {answer.claims.length === 0 ? (
            <p className="hint">这个回答里没有可以核对的具体说法。</p>
          ) : (
            <ul className="plain-list">
              {answer.claims.map((claim, index) => (
                <li key={index} className={VERDICT_CLASS[claim.verdict] ?? 'notice'}>
                  <strong>{VERDICT_TEXT[claim.verdict] ?? '没有核对出来'}</strong>：<External>{claim.claim}</External>
                  {claim.reason ? (
                    <span className="hint">
                      {' '}
                      <External>{claim.reason}</External>
                    </span>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
          <h4>用到的网页</h4>
          <Pages pages={answer.citations} />
        </details>
      ))}
    </div>
  )
}

/** One check in the history: its day, its state and, when it is done, what it found. */
function Check({ check, open }) {
  return (
    <li>
      <details className="log" open={open}>
        <summary>
          {moment(check.created_at)}，
          {check.status === 'done' ? '做完了' : check.status === 'failed' ? '没做成' : '正在做'}
          {check.status === 'done' ? `，语气${TONE_TEXT[check.tone] ?? ''}` : ''}
        </summary>
        {ACTIVE.includes(check.status) ? <p className="hint" role="status">正在问 AI，大约要一两分钟。可以先去做别的事，回来再看。</p> : null}
        {check.status === 'failed' ? <p className="notice notice-bad">{check.error}</p> : null}
        {check.status === 'done' ? <Result check={check} /> : null}
      </details>
    </li>
  )
}

/** The brand check of a customer: how AI describes and judges the company, and whether it is right. It is never counted in the trend. */
export default function BrandCheckPanel({ brand, busy, onStart }) {
  const checks = brand?.checks ?? []
  const working = checks.some((check) => ACTIVE.includes(check.status))
  return (
    <section className="panel" aria-label="品牌体检">
      <h3>品牌体检</h3>
      <p className="hint">
        问 AI 三个关于这家公司的问题：它是什么，优点和缺点，价格。再把回答里的说法和事实库对一遍。这个结果不会算进提及率，也不会进趋势图。
      </p>
      <div className="actions">
        <button type="button" className="button button-main" disabled={busy || working} onClick={onStart}>
          做一次品牌体检
        </button>
        {brand ? <span className="hint">每个客户每天最多 {brand.limit_per_day} 次。</span> : null}
      </div>
      {checks.length === 0 ? (
        <p className="hint">还没有做过品牌体检。</p>
      ) : (
        <ul className="plain-list">
          {checks.map((check, index) => (
            <Check key={check.id} check={check} open={index === 0} />
          ))}
        </ul>
      )}
    </section>
  )
}
