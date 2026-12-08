import { useCallback, useEffect, useRef, useState } from 'react'
import { AdminError, SESSION, adminApi, authStatus, saveToken, savedToken, signOut } from './api'
import TaskList from './TaskList'
import TaskPage from './TaskPage'
import QuestionSetsPage from './QuestionSetsPage'
import TrackingPage from './TrackingPage'
import ProspectsPage from './ProspectsPage'
import TokenGate from './TokenGate'
import FactsPanel from './FactsPanel'
import WordpressPanel from './WordpressPanel'
import { External } from './Markdown'
import { factError, moment } from './words'

const POLL_MS = 3000

const taskIdFromAddress = () => new URLSearchParams(window.location.hash.slice(1)).get('task') ?? ''

function putTaskInAddress(id) {
  window.history.replaceState(null, '', id ? `#task=${encodeURIComponent(id)}` : window.location.pathname)
}

const LOGIN_REFUSALS = {
  not_invited: '这个邮箱还没有被邀请。请找团队要邀请。',
  again: '登录没有成功。请再试一次。',
}

const isActive = (job) => job && (job.status === 'queued' || job.status === 'running')

export default function AdminApp() {
  const [token, setToken] = useState(savedToken)
  const [gateError, setGateError] = useState('')
  const [checking, setChecking] = useState(false)
  const [workspaces, setWorkspaces] = useState([])
  const [diagnoses, setDiagnoses] = useState([])
  const [workspaceId, setWorkspaceId] = useState('')
  const [diagnosisId, setDiagnosisId] = useState('')
  const [filter, setFilter] = useState('')
  const [list, setList] = useState({ tasks: [], jobs: [], states: [] })
  const [openId, setOpenId] = useState(taskIdFromAddress)
  const [detail, setDetail] = useState(null)
  const [site, setSite] = useState(null)
  const [facts, setFacts] = useState(null)
  const [voice, setVoice] = useState(null)
  const [message, setMessage] = useState('')
  const [page, setPage] = useState('tasks')
  const [busy, setBusy] = useState(false)
  // How many new kinds of product have a diagnosis that waits for approved questions.
  const [waitingKinds, setWaitingKinds] = useState(0)
  // What the server says about the login: whether it is set up, and whether this browser is signed in.
  const [login, setLogin] = useState(null)
  const api = useRef(adminApi(token))
  api.current = adminApi(token)

  // A refused sign in (401) or an account that may not use this page (403) goes back to the sign in page. A 403 ends the session first, so
  // the page does not sign the same account in again at once.
  const lostToken = useCallback((error) => {
    if (!(error instanceof AdminError) || (error.status !== 401 && error.status !== 403)) return false
    const back = () => {
      saveToken('')
      setToken('')
      setGateError(error.message)
    }
    if (error.status === 403 && token === SESSION) signOut().then(back)
    else back()
    return true
  }, [token])

  // Without a token, ask who is signed in. An owner goes straight in. The page also explains a refused login.
  useEffect(() => {
    if (token) return
    let stale = false
    const reason = new URLSearchParams(window.location.hash.slice(1)).get('login')
    authStatus().then((status) => {
      if (stale) return
      setLogin(status)
      if (reason) {
        setGateError(LOGIN_REFUSALS[reason] ?? LOGIN_REFUSALS.again)
        window.history.replaceState(null, '', window.location.pathname)
      } else if (status.signed_in && status.role === 'owner') setToken(SESSION)
      else if (status.signed_in) setGateError('这个账号不能用后台。')
    })
    return () => {
      stale = true
    }
  }, [token])

  const enter = async (value) => {
    setChecking(true)
    setGateError('')
    try {
      await adminApi(value).workspaces()
      saveToken(value)
      setToken(value)
    } catch (error) {
      setGateError(error instanceof AdminError ? (error.status === 503 ? '这个页面还没有打开。' : error.message) : '出错了。')
    } finally {
      setChecking(false)
    }
  }

  // Companies and saved diagnoses to pick from.
  useEffect(() => {
    if (!token) return
    let stale = false
    Promise.all([api.current.workspaces(), api.current.diagnoses()])
      .then(([found, recent]) => {
        if (stale) return
        setWorkspaces(found.workspaces)
        setDiagnoses(recent.diagnoses)
        setWorkspaceId((current) => current || String(found.workspaces[0]?.id ?? ''))
        setDiagnosisId((current) => current || recent.diagnoses[0]?.diagnosis_id || '')
      })
      .catch((error) => {
        if (!lostToken(error)) setMessage(error.message)
      })
    return () => {
      stale = true
    }
  }, [token, lostToken])

  // The number is read again each time the page is opened, so it is right after a set was approved.
  useEffect(() => {
    if (!token) return
    api.current
      .questionSets()
      .then((found) => setWaitingKinds(found.waiting_new_categories ?? 0))
      .catch(() => setWaitingKinds(0))
  }, [token, page])

  const loadList = useCallback(async () => {
    if (!workspaceId) return
    try {
      setList(await api.current.tasks(workspaceId, filter))
    } catch (error) {
      if (!lostToken(error)) setMessage(error.message)
    }
  }, [workspaceId, filter, lostToken])

  const loadDetail = useCallback(async () => {
    if (!openId) return
    try {
      setDetail(await api.current.task(openId))
    } catch (error) {
      if (!lostToken(error)) setMessage(error.message)
    }
  }, [openId, lostToken])

  useEffect(() => {
    if (token) loadList()
  }, [token, loadList])

  useEffect(() => {
    if (!token || !workspaceId) return
    api.current.wordpress(workspaceId).then((found) => setSite(found.wordpress)).catch(() => setSite(null))
  }, [token, workspaceId])

  useEffect(() => {
    setFacts(null)
    setVoice(null)
    if (!token || !workspaceId) return
    let stale = false
    Promise.all([api.current.facts(workspaceId), api.current.voice(workspaceId)])
      .then(([found, saved]) => {
        if (stale) return
        setFacts(found.facts)
        setVoice(saved)
      })
      .catch((error) => {
        if (!stale && !lostToken(error)) setMessage(error.message)
      })
    return () => {
      stale = true
    }
  }, [token, workspaceId, lostToken])

  useEffect(() => {
    setDetail(null)
    if (token && openId) loadDetail()
  }, [token, openId, loadDetail])

  // While a job is running the page asks again by itself.
  const working = list.jobs.some(isActive) || isActive(detail?.job) || isActive(detail?.publish_job) || isActive(detail?.recheck_job)
  useEffect(() => {
    if (!token || !working) return
    const timer = window.setInterval(() => {
      loadList()
      if (openId) loadDetail()
    }, POLL_MS)
    return () => window.clearInterval(timer)
  }, [token, working, openId, loadList, loadDetail])

  const act = async (work, explain = (text) => text) => {
    setBusy(true)
    setMessage('')
    try {
      await work()
      return true
    } catch (error) {
      if (!lostToken(error)) {
        setMessage(explain(error.message))
        if (error instanceof AdminError && error.status === 409) loadDetail()
      }
      return false
    } finally {
      setBusy(false)
    }
  }

  const open = (id) => {
    setMessage('')
    putTaskInAddress(id)
    setOpenId(id)
  }

  if (!token) return <TokenGate onToken={enter} error={gateError} checking={checking} login={login} />

  const workspace = workspaces.find((item) => String(item.id) === String(workspaceId))
  return (
    <main className="page">
      <header className="top">
        <h1>后台</h1>
        <button
          type="button"
          className="link-button"
          onClick={async () => {
            if (token === SESSION) await signOut()
            saveToken('')
            setToken('')
          }}
        >
          退出
        </button>
      </header>
      <nav className="tabs" aria-label="页面">
        <button type="button" className={page === 'tasks' ? 'button button-main' : 'button'} onClick={() => setPage('tasks')}>
          任务
        </button>
        <button type="button" className={page === 'questions' ? 'button button-main' : 'button'} onClick={() => setPage('questions')}>
          问题集
        </button>
        <button type="button" className={page === 'tracking' ? 'button button-main' : 'button'} onClick={() => setPage('tracking')}>
          追踪
        </button>
        <button type="button" className={page === 'prospects' ? 'button button-main' : 'button'} onClick={() => setPage('prospects')}>
          潜在客户
        </button>
      </nav>
      {page === 'tasks' && waitingKinds > 0 ? (
        <p className="notice" role="status">
          有 {waitingKinds} 个新行业在等你审核。{' '}
          <button type="button" className="link-button" onClick={() => setPage('questions')}>
            去看问题集
          </button>
        </p>
      ) : null}
      {page === 'questions' ? <QuestionSetsPage api={api} lostToken={lostToken} /> : null}
      {page === 'prospects' ? <ProspectsPage api={api} lostToken={lostToken} /> : null}
      {page === 'tracking' ? (
        <>
          <label className="inline-field">
            客户
            <select value={workspaceId} onChange={(event) => setWorkspaceId(event.target.value)}>
              {workspaces.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </label>
          <TrackingPage api={api} lostToken={lostToken} workspaceId={workspaceId} onFacts={() => setPage('tasks')} />
        </>
      ) : null}
      {page !== 'tasks' ? null : message && !openId ? (
        <p className="notice notice-bad" role="alert">
          {message}
        </p>
      ) : null}

      {page !== 'tasks' ? null : openId && detail ? (
        <TaskPage
          detail={detail}
          busy={busy}
          message={message}
          onBack={() => {
            open('')
            loadList()
          }}
          onWrite={() => act(async () => { await api.current.write(openId); await loadDetail() })}
          onRetry={() => act(async () => setDetail(await api.current.retry(openId)))}
          onPublish={() => act(async () => setDetail(await api.current.publish(openId)))}
          onRecheck={() => act(async () => setDetail(await api.current.recheck(openId)))}
          onSave={(parts) => act(async () => setDetail(await api.current.edit(openId, detail.version, parts)))}
          onApprove={(confirmed) => act(async () => setDetail(await api.current.approve(openId, detail.version, confirmed)))}
          onReject={(reason) => act(async () => setDetail(await api.current.reject(openId, detail.version, reason)))}
        />
      ) : openId ? (
        <p className="hint" role="status">
          正在打开任务。
        </p>
      ) : (
        <>
          <section className="panel" aria-label="生成任务">
            <h2>根据一次诊断生成任务</h2>
            <div className="row">
              <label className="inline-field">
                公司
                <select value={workspaceId} onChange={(event) => setWorkspaceId(event.target.value)}>
                  {workspaces.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="inline-field grow">
                诊断
                <select value={diagnosisId} onChange={(event) => setDiagnosisId(event.target.value)}>
                  {diagnoses.map((item) => (
                    <option key={item.diagnosis_id} value={item.diagnosis_id}>
                      {item.company_name}，{moment(item.created_at)}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                className="button button-main"
                disabled={busy || !workspaceId || !diagnosisId}
                onClick={() => act(async () => { await api.current.plan(workspaceId, diagnosisId); await loadList() })}
              >
                生成任务
              </button>
              <button
                type="button"
                className="button"
                disabled={busy || !workspaceId}
                onClick={() => act(async () => { await api.current.makeFixTickets(workspaceId); await loadList() })}
              >
                生成修复单
              </button>
            </div>
            {workspace ? (
              <p className="hint">
                任务会生成给 <External>{workspace.name}</External>。同一次诊断再生成一遍，不会多出任务。修复单会去读这家公司的网站，已经有的不会重复生成，每次用掉一个每日名额。
              </p>
            ) : (
              <p className="hint">还没有公司。请先在事实库里建一家。</p>
            )}
          </section>
          <WordpressPanel
            key={`${workspaceId}-${site?.site_url ?? ''}`}
            site={site}
            busy={busy}
            onSave={(parts) => act(async () => setSite((await api.current.connectWordpress(workspaceId, parts)).wordpress))}
            onRemove={() => act(async () => { await api.current.disconnectWordpress(workspaceId); setSite(null) })}
          />
          {facts ? (
            <FactsPanel
              key={`${workspaceId}-${voice?.tone ?? ''}-${facts.length}`}
              facts={facts}
              voice={voice}
              busy={busy}
              onSaveFact={(fact) =>
                act(async () => {
                  await api.current.saveFact(workspaceId, fact.field.trim(), fact.value, fact.source, 'admin')
                  setFacts((await api.current.facts(workspaceId)).facts)
                  await loadList()
                }, factError)
              }
              onRemoveFact={(field) =>
                act(async () => {
                  await api.current.removeFact(workspaceId, field)
                  setFacts((await api.current.facts(workspaceId)).facts)
                  await loadList()
                }, factError)
              }
              onSaveVoice={(saved) => act(async () => setVoice(await api.current.saveVoice(workspaceId, saved)), factError)}
            />
          ) : null}
          <TaskList
            tasks={list.tasks}
            jobs={list.jobs}
            states={list.states}
            filter={filter}
            onFilter={setFilter}
            onOpen={open}
            onWrite={(id) => act(async () => { await api.current.write(id); await loadList() })}
            onRetry={(id) => act(async () => { await api.current.retry(id); await loadList() })}
            busyId={busy ? 'all' : ''}
          />
        </>
      )}
    </main>
  )
}
