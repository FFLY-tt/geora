import { useEffect, useRef, useState } from 'react'
import Hero from './components/Hero'
import SearchForm from './components/SearchForm'
import ResultPage from './components/ResultPage'
import DiagnosisProgress from './components/DiagnosisProgress'
import ReviewWait from './components/ReviewWait'
import SharedReport from './components/SharedReport'
import { readAddress, withAddress } from './utils/address'
import { startDiagnosis, fetchDiagnosis, captureLead, notifyWhenReady, DiagnosisNotFound } from './api'
import { advance, displayed, receive, startTracker } from './utils/progress'
import { LOST_TOUCH, RETRY_LABEL, WAITING_TEXT } from './utils/progressText'

// How long the one-time post-unlock scan-sweep highlight plays for. Must
// match the .scan-sweep-once animation duration in index.html.
const SWEEP_DURATION_MS = 800

// How often the page asks how the check is going, and how often the number creeps between two answers.
const POLL_MS = 2500
const CREEP_MS = 250
// After this many answers in a row that did not arrive, the page says it lost touch.
const MAX_MISSED_POLLS = 5

// The id of the check and the competitors typed live in the address (?d=...&c=...), so a reload picks the same check
// up again and still shows the same competitors.
function idFromAddress() {
  return readAddress(window.location.search).id
}

function competitorsFromAddress() {
  return readAddress(window.location.search).competitors
}

function putIdInAddress(id, competitors = '') {
  window.history.replaceState(null, '', withAddress(window.location.href, id, competitors))
}

function prefersReducedMotion() {
  return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false
}

// App only manages state and wires components together. No business
// logic or styling detail lives here — that belongs in api.js / the
// components themselves.
export default function App() {
  // A share link carries a token: that page is the report prepared for one company, not the free check.
  const shared = readAddress(window.location.search)
  if (shared.token && shared.id) return <SharedReport id={shared.id} token={shared.token} />
  return <FreeCheck />
}

function FreeCheck() {
  const [companyName, setCompanyName] = useState('')
  const [domain, setDomain] = useState('')
  const [result, setResult] = useState(null)
  const [diagnosisId, setDiagnosisId] = useState(idFromAddress)
  const [working, setWorking] = useState(() => Boolean(idFromAddress()))
  const [progressText, setProgressText] = useState(WAITING_TEXT)
  const [tracker, setTracker] = useState(startTracker)
  // { text, canResume }: canResume means the check itself is fine and only the connection was lost.
  const [failure, setFailure] = useState(null)
  const [pollRound, setPollRound] = useState(0)
  // True when the check is for a new kind of product and waits until its questions are ready.
  const [waitingForQuestions, setWaitingForQuestions] = useState(false)
  const lastInputs = useRef(null)
  const [runError, setRunError] = useState('')
  const [unlocked, setUnlocked] = useState(false)
  // Not in the original state list, but required to surface a failed
  // unlock attempt without pretending it succeeded (see handleUnlock).
  const [unlockError, setUnlockError] = useState('')
  // Briefly true right after a successful unlock, to trigger the
  // one-time scan-sweep highlight over the conclusion / citation card.
  // Never reused for any other transition in the app.
  const [justUnlocked, setJustUnlocked] = useState(false)

  // Ask how the check is going until it is done or failed.
  useEffect(() => {
    if (!diagnosisId || !working) return undefined
    let cancelled = false
    let timer
    let missed = 0

    async function poll() {
      try {
        const body = await fetchDiagnosis(diagnosisId, lastInputs.current?.[2] ?? competitorsFromAddress())
        if (cancelled) return
        missed = 0
        setTracker((current) => receive(current, body.status, body.progress_percent))
        setProgressText(body.progress_text || WAITING_TEXT)
        if (body.status === 'done') {
          setCompanyName(body.result.company_name)
          setDomain(body.result.domain)
          setResult(body.result)
          setWorking(false)
          return
        }
        if (body.status === 'waiting_review') {
          setWaitingForQuestions(true)
          setWorking(false)
          return
        }
        if (body.status === 'failed') {
          setFailure({ text: body.error || LOST_TOUCH, canResume: false })
          setWorking(false)
          return
        }
      } catch (error) {
        if (cancelled) return
        if (error instanceof DiagnosisNotFound) {
          putIdInAddress('')
          setDiagnosisId('')
          setRunError(error.message)
          setWorking(false)
          return
        }
        missed += 1
        if (missed >= MAX_MISSED_POLLS) {
          setFailure({ text: LOST_TOUCH, canResume: true })
          setWorking(false)
          return
        }
      }
      timer = setTimeout(poll, POLL_MS)
    }

    poll()
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [diagnosisId, working, pollRound])

  // Between two answers the number creeps forward, never past the next step.
  useEffect(() => {
    if (!working) return undefined
    const reduced = prefersReducedMotion()
    const timer = setInterval(() => setTracker((current) => advance(current, CREEP_MS / 1000, reduced)), CREEP_MS)
    return () => clearInterval(timer)
  }, [working])

  async function handleRunDiagnosis(submittedCompanyName, submittedDomain, submittedCompetitors, submittedToken = '') {
    // The token is not kept: it works once.
    lastInputs.current = [submittedCompanyName, submittedDomain, submittedCompetitors]
    setCompanyName(submittedCompanyName)
    setDomain(submittedDomain)
    setRunError('')
    setFailure(null)
    setWaitingForQuestions(false)
    setResult(null)
    setUnlocked(false)
    setUnlockError('')
    setTracker(startTracker())
    setProgressText(WAITING_TEXT)
    setWorking(true)

    try {
      const started = await startDiagnosis(submittedCompanyName, submittedDomain, submittedCompetitors, submittedToken)
      putIdInAddress(started.id, submittedCompetitors)
      setDiagnosisId(started.id)
      setPollRound((round) => round + 1)
    } catch (error) {
      setRunError(error.message)
      setWorking(false)
    }
  }

  // The button under a failure. A lost connection picks the same check up again. A failed check starts a new one,
  // or goes back to the form when the page was reloaded and the words typed are gone.
  function handleRetry() {
    if (failure?.canResume) {
      setFailure(null)
      setWorking(true)
      setPollRound((round) => round + 1)
      return
    }
    putIdInAddress('')
    setDiagnosisId('')
    setFailure(null)
    setTracker(startTracker())
    if (lastInputs.current) handleRunDiagnosis(...lastInputs.current)
  }

  async function handleUnlock(email) {
    if (!result) return

    setUnlockError('')

    try {
      await captureLead(email, result.company_name, result.domain, result.dimensions)
      setUnlocked(true)
      setJustUnlocked(true)
      setTimeout(() => setJustUnlocked(false), SWEEP_DURATION_MS)
    } catch (error) {
      // Lead was not actually stored, so do not pretend the report unlocked.
      setUnlockError(error.message)
    }
  }

  return (
    <div className="page">
      <section className="section">
        <Hero />
      </section>

      <section className="section">
        <SearchForm onSubmit={handleRunDiagnosis} loading={working} />
        {runError && <p className="form-error">{runError}</p>}
        {(working || failure) && (
          <DiagnosisProgress text={failure ? failure.text : progressText} percent={displayed(tracker)} failed={Boolean(failure)} />
        )}
        {waitingForQuestions && <ReviewWait onLeaveEmail={(email) => notifyWhenReady(diagnosisId, email)} />}
        {failure && (
          <button type="button" className="btn-mechanical" onClick={handleRetry}>
            {RETRY_LABEL}
          </button>
        )}
      </section>

      {result && (
        <ResultPage
          result={result}
          unlocked={unlocked}
          onUnlock={handleUnlock}
          unlockError={unlockError}
          justUnlocked={justUnlocked}
        />
      )}
    </div>
  )
}
