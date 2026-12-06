import Markdown, { External } from './Markdown'
import { dollars, moment } from './words'

const TONE_TEXT = { positive: '正面', neutral: '中性', negative: '负面' }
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

/** Every claim of a check, with the question it came from. */
const allClaims = (check) => check.answers.flatMap((answer) => answer.claims.map((claim) => ({ ...claim, question: answer.question })))

/** How many claims have each verdict. */
function counts(claims) {
  const found = { consistent: 0, contradicts: 0, not_in_library: 0 }
  for (const claim of claims) if (claim.verdict in found) found[claim.verdict] += 1
  return found
}

/** The things the fact library does not cover, once each, as one sentence with a way to fill them in. */
function Missing({ claims, onFacts }) {
  const names = [...new Set(claims.map((claim) => claim.claim))]
  if (names.length === 0) return null
  return (
    <p className="notice">
      事实库里缺这些：
      {names.map((name, index) => (
        <span key={name}>
          {index > 0 ? '、' : ''}
          <External>{name}</External>
        </span>
      ))}
      。{' '}
      {onFacts ? (
        <button type="button" className="link-button" onClick={onFacts}>
          去补事实
        </button>
      ) : null}
    </p>
  )
}

function Result({ check, onFacts }) {
  const claims = allClaims(check)
  const found = counts(claims)
  const wrong = claims.filter((claim) => claim.verdict === 'contradicts')
  return (
    <div>
      <p>
        <strong>
          整体语气{TONE_TEXT[check.tone] ?? '没有判断出来'}。和事实库一致 {found.consistent} 条，矛盾 {found.contradicts} 条，事实库里没有 {found.not_in_library} 条。花费 {dollars(check.cost_usd) || '不知道'}。
        </strong>
      </p>
      {check.tone_reason ? (
        <p>
          <External>{check.tone_reason}</External>
        </p>
      ) : null}
      {wrong.length > 0 ? (
        <div className="notice notice-bad" role="alert">
          <strong>和事实库矛盾</strong>
          <ul className="plain-list">
            {wrong.map((claim, index) => (
              <li key={index}>
                <External>{claim.claim}</External>
                {claim.reason ? (
                  <span className="hint">
                    {' '}
                    <External>{claim.reason}</External>
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <Missing claims={claims.filter((claim) => claim.verdict === 'not_in_library')} onFacts={onFacts} />
      <p className="hint">
        问了 {check.calls ?? 0} 次。
        {check.answers[0]?.model_version ? (
          <>
            {' '}回答的模型是 <External>{check.answers[0].model_version}</External>。
          </>
        ) : null}
      </p>
      {check.answers.map((answer) => {
        const agreed = answer.claims.filter((claim) => claim.verdict === 'consistent')
        return (
          <details key={answer.question} className="log">
            <summary>
              <External>{answer.question}</External>
            </summary>
            <details className="log">
              <summary>看 AI 的原话</summary>
              <Markdown text={answer.answer_text ?? ''} />
            </details>
            {agreed.length > 0 ? (
              <>
                <h4>和事实库一致的说法</h4>
                <ul className="plain-list">
                  {agreed.map((claim, index) => (
                    <li key={index} className="notice notice-good">
                      <External>{claim.claim}</External>
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
            <h4>用到的网页</h4>
            <Pages pages={answer.citations} />
          </details>
        )
      })}
    </div>
  )
}

/** One check in the history: its day, its state and, when it is done, what it found. */
function Check({ check, open, onFacts }) {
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
        {check.status === 'done' ? <Result check={check} onFacts={onFacts} /> : null}
      </details>
    </li>
  )
}

/** The brand check of a customer: how AI describes and judges the company, and whether it is right. It is never counted in the trend. */
export default function BrandCheckPanel({ brand, busy, onStart, onFacts }) {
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
            <Check key={check.id} check={check} open={index === 0} onFacts={onFacts} />
          ))}
        </ul>
      )}
    </section>
  )
}
