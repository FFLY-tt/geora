import { PROSPECT_LINK, PROSPECT_PROBLEM, PROSPECT_STATUS, cents, moment, prospectSentence } from './words'

/**
 * The page of the prospects, without any loading: what to show comes in through the props, so a test can render every state.
 * Steps: paste the websites, pick the kind of product of each one, look at the cost, confirm. Then the list of reports.
 */
export default function ProspectsPanel({
  kinds, text, onText, rows, onRowKind, allKind, onAllKind, onNext, estimate, onCheck, onStart, onCancel,
  list, onClose, onCopy, onRetry, copied, busy, message,
}) {
  // A repeated line is only skipped by the server, so it does not stop the list.
  const problems = estimate ? estimate.rows.filter((row) => row.problem && row.problem !== 'repeated') : []
  const canStart = estimate && problems.length === 0 && (estimate.new > 0 || estimate.reused > 0)

  return (
    <section className="panel" aria-label="潜在客户">
      <h2>潜在客户</h2>
      <p className="hint">贴上要诊断的网址，一行一个，一次最多 50 个。要写公司名，就在网址后面加逗号和名字。</p>
      {message ? <p className="notice notice-bad" role="alert">{message}</p> : null}

      {rows.length === 0 ? (
        <>
          <textarea value={text} rows={6} onChange={(event) => onText(event.target.value)} placeholder="例如 example.com，加逗号再写公司名也可以" aria-label="网址清单" />
          <p>
            <button type="button" className="button button-main" disabled={busy || !text.trim() || kinds.length === 0} onClick={onNext}>
              下一步，选行业
            </button>
          </p>
          {kinds.length === 0 ? <p className="hint">现在还没有批准过问题集的行业，所以还不能用。</p> : null}
        </>
      ) : (
        <>
          <label className="inline-field">
            全部用这个行业
            <select value={allKind} onChange={(event) => onAllKind(event.target.value)}>
              {kinds.map((kind) => (
                <option key={kind.category_id} value={kind.category_id}>{kind.name}</option>
              ))}
            </select>
          </label>
          <table className="table">
            <thead>
              <tr><th>网址</th><th>行业</th><th>检查结果</th></tr>
            </thead>
            <tbody>
              {rows.map((row, index) => {
                const checked = estimate?.rows[index]
                return (
                  <tr key={`${index}-${row.line}`}>
                    <td><span data-external="true">{row.line}</span></td>
                    <td>
                      <select value={row.category_id} onChange={(event) => onRowKind(index, event.target.value)} aria-label={`第 ${index + 1} 行的行业`}>
                        {kinds.map((kind) => (
                          <option key={kind.category_id} value={kind.category_id}>{kind.name}</option>
                        ))}
                      </select>
                    </td>
                    <td>{checked ? (checked.problem ? PROSPECT_PROBLEM[checked.problem] ?? '这一行有问题' : checked.reused ? '7 天内做过，不用再花钱' : '会做新的诊断') : ''}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          {estimate ? (
            <p className="notice" role="status">
              新的诊断 {estimate.new} 个，每个大约 {cents(estimate.each_usd)}，一共大约 {cents(estimate.total_usd)}。7 天内做过的 {estimate.reused} 个不用花钱。
            </p>
          ) : null}
          <p>
            <button type="button" className="button" disabled={busy} onClick={onCancel}>重新贴</button>{' '}
            <button type="button" className="button" disabled={busy} onClick={onCheck}>检查清单和算花费</button>{' '}
            <button type="button" className="button button-main" disabled={busy || !canStart} onClick={onStart}>
              {estimate ? `确认花费 ${cents(estimate.total_usd)}，开始诊断` : '开始诊断'}
            </button>
          </p>
        </>
      )}

      <h3>已经做的</h3>
      {list.rows.length === 0 ? <p className="hint">还没有。</p> : (
        <>
          <p className="hint">今天已用约 {cents(list.spent_today_usd)}，每天上限 {cents(list.daily_budget_usd)}。</p>
          <table className="table">
            <thead>
              <tr><th>公司</th><th>状态</th><th>结果</th><th>链接</th><th>打开次数</th><th>第一次打开</th><th>最近一次打开</th><th /></tr>
            </thead>
            <tbody>
              {list.rows.map((row) => (
                <tr key={row.id}>
                  <td><span data-external="true">{row.company_name}</span> <span className="hint" data-external="true">{row.domain}</span></td>
                  <td style={{ whiteSpace: 'nowrap' }}>{PROSPECT_STATUS[row.status] ?? '进行中'}</td>
                  <td>{prospectSentence(row)}</td>
                  <td>
                    {PROSPECT_LINK[row.link_status]}{' '}
                    {row.link_status === 'working' && row.status === 'done' ? (
                      <button type="button" className="button" onClick={() => onCopy(row)}>{copied === row.id ? '已复制' : '复制链接'}</button>
                    ) : null}
                  </td>
                  <td>{row.open_count}</td>
                  <td>{moment(row.first_opened_at) || '还没有'}</td>
                  <td>{moment(row.last_opened_at) || '还没有'}</td>
                  <td style={{ whiteSpace: 'nowrap' }}>
                    {row.link_status === 'working' ? <button type="button" className="button" disabled={busy} onClick={() => onClose(row)}>关闭链接</button> : null}
                    {row.status === 'failed' ? <button type="button" className="button" disabled={busy} onClick={() => onRetry(row)}>重新诊断</button> : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </section>
  )
}
