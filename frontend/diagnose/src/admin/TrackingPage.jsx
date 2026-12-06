import { useCallback, useEffect, useState } from 'react'
import TrackingPanel from './TrackingPanel'
import { AdminError } from './api'

const POLL_MS = 5000

/** Loads and changes the tracking of one customer. The words of the server for a refused change are plain sentences and are shown as they are. */
export default function TrackingPage({ api, lostToken, workspaceId, onFacts }) {
  const [state, setState] = useState(null)
  const [shown, setShown] = useState(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [brand, setBrand] = useState(null)

  const fail = useCallback(
    (error) => {
      if (!lostToken(error)) setMessage(error instanceof AdminError ? error.message : '出错了。请再试一次。')
    },
    [lostToken],
  )

  const load = useCallback(async () => {
    if (!workspaceId) return
    try {
      setState(await api.current.tracking(workspaceId))
    } catch (error) {
      fail(error)
    }
    // The brand check has its own try: when it fails, the rest of the page still works.
    try {
      setBrand(await api.current.brandChecks(workspaceId))
    } catch (error) {
      if (lostToken(error)) fail(error)
    }
  }, [api, workspaceId, fail, lostToken])

  useEffect(() => {
    setState(null)
    setShown(null)
    setBrand(null)
    setMessage('')
    load()
  }, [load])

  // While a round runs the page asks again by itself.
  const running = [...(state?.rounds ?? []), ...(state?.previous?.rounds ?? [])].some((round) => round.status === 'queued' || round.status === 'running')
  const checking = (brand?.checks ?? []).some((check) => check.status === 'queued' || check.status === 'running')
  useEffect(() => {
    if (!running && !checking) return undefined
    const timer = window.setInterval(load, POLL_MS)
    return () => window.clearInterval(timer)
  }, [running, checking, load])

  const act = async (work) => {
    setBusy(true)
    setMessage('')
    try {
      await work()
      await load()
    } catch (error) {
      fail(error)
      if (error instanceof AdminError && error.status === 409) load()
    } finally {
      setBusy(false)
    }
  }
  const who = 'admin'
  const revision = state?.draft?.revision ?? 0
  const handlers = {
    startCompetitors: () => act(async () => { await api.current.startTrackingCompetitors(workspaceId) }),
    saveCompetitors: (parts) => act(async () => { await api.current.saveTrackingCompetitors(workspaceId, { ...parts, reviewer: who }) }),
    make: () => act(async () => { await api.current.makeTrackingDraft(workspaceId, who) }),
    edit: (index, text) => act(async () => { await api.current.editTrackingQuestion(workspaceId, index, text, revision, who) }),
    remove: (index) => act(async () => { await api.current.removeTrackingQuestion(workspaceId, index, revision, who) }),
    regenerate: (index) => act(async () => { await api.current.regenerateTrackingQuestion(workspaceId, index, revision, who) }),
    approve: () => act(async () => { await api.current.approveTrackingDraft(workspaceId, revision, who) }),
    discard: () => act(async () => { await api.current.discardTrackingDraft(workspaceId, who) }),
    next: () => act(async () => { await api.current.startTrackingRound(workspaceId) }),
    retry: (roundId) => act(async () => { await api.current.retryTrackingRound(workspaceId, roundId) }),
    startWeekly: (parts) => act(async () => { await api.current.startWeekly(workspaceId, parts) }),
    saveSchedule: (parts) => act(async () => { await api.current.saveWeeklySchedule(workspaceId, parts) }),
    pauseWeekly: () => act(async () => { await api.current.pauseWeekly(workspaceId) }),
    resumeWeekly: () => act(async () => { await api.current.resumeWeekly(workspaceId) }),
    goFacts: onFacts,
    startBrandCheck: () => act(async () => { await api.current.startBrandCheck(workspaceId, who) }),
    runWeekly: () => act(async () => { await api.current.runWeekly(workspaceId) }),
    show: (roundId) =>
      act(async () => {
        setShown(shown?.round.id === roundId ? null : await api.current.trackingAnswers(workspaceId, roundId))
      }),
  }
  return <TrackingPanel state={state} busy={busy} message={message} shown={shown} handlers={handlers} brand={brand} />
}
