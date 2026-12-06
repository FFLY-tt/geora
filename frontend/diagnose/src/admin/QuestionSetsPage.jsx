import { useCallback, useEffect, useRef, useState } from 'react'
import QuestionSetsPanel from './QuestionSetsPanel'
import { AdminError } from './api'

/** Loads and changes the question sets. The words of the server for a refused change are shown as they are: they are plain sentences. */
export default function QuestionSetsPage({ api, lostToken }) {
  const [categories, setCategories] = useState([])
  const [categoryId, setCategoryId] = useState('')
  const [competitors, setCompetitors] = useState(null)
  const [draft, setDraft] = useState(null)
  const [reviews, setReviews] = useState([])
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  // The work of making a draft runs in the background. Its errors are shown in the block of step two, not at the top of the page.
  const [job, setJob] = useState(null)
  const [draftMessage, setDraftMessage] = useState('')
  const wasWorking = useRef(false)
  const working = job?.status === 'queued' || job?.status === 'running'

  const fail = useCallback(
    (error) => {
      if (!lostToken(error)) setMessage(error instanceof AdminError ? error.message : '出错了。请再试一次。')
    },
    [lostToken],
  )

  const loadList = useCallback(async () => {
    try {
      const found = (await api.current.questionSets()).categories
      setCategories(found)
      setCategoryId((current) => current || found[0]?.category_id || '')
    } catch (error) {
      fail(error)
    }
  }, [api, fail])

  const loadCategory = useCallback(async () => {
    if (!categoryId) return
    try {
      const [list, found] = await Promise.all([api.current.competitors(categoryId), api.current.draft(categoryId)])
      setCompetitors(list.competitors)
      setDraft(found.draft)
      setReviews(found.reviews)
      setJob(found.job)
    } catch (error) {
      fail(error)
    }
  }, [api, categoryId, fail])

  useEffect(() => {
    loadList()
  }, [loadList])
  useEffect(() => {
    setCompetitors(null)
    setDraft(null)
    setReviews([])
    setMessage('')
    setDraftMessage('')
    setJob(null)
    wasWorking.current = false
    loadCategory()
  }, [loadCategory])

  // While the work runs, ask how far it is every two seconds.
  useEffect(() => {
    if (!working) return undefined
    const timer = setInterval(loadCategory, 2000)
    return () => clearInterval(timer)
  }, [working, loadCategory])

  // When the work ends, say how it went in the block of step two.
  useEffect(() => {
    if (working) {
      wasWorking.current = true
      return
    }
    if (!job) return
    const missing = job.result?.missing ?? 0
    if (job.status === 'failed' && (wasWorking.current || !draft)) {
      setDraftMessage(job.error || '没能生成题目。请再试一次。')
    } else if (job.status === 'done' && wasWorking.current && missing > 0) {
      setDraftMessage(
        job.result.timed_out
          ? `时间用完了。有 ${missing} 道题还空着，请点“换一道”补上。`
          : `有 ${missing} 道题没能通过检查，还空着。请点“换一道”补上。`,
      )
    }
    wasWorking.current = false
  }, [working, job, draft])

  const act = async (work, where = 'top') => {
    setBusy(true)
    setMessage('')
    if (where === 'draft') setDraftMessage('')
    try {
      await work()
      await Promise.all([loadCategory(), loadList()])
    } catch (error) {
      const text = lostToken(error) ? '' : error instanceof AdminError ? error.message : '出错了。请再试一次。'
      if (where === 'draft' && text) setDraftMessage(text)
      else fail(error)
      if (error instanceof AdminError && error.status === 409) loadCategory()
    } finally {
      setBusy(false)
    }
  }
  const who = 'admin'
  const revision = draft?.revision ?? 0
  const handlers = {
    find: () => act(async () => { await api.current.findCompetitors(categoryId) }),
    saveCompetitors: (parts) => act(async () => { await api.current.saveCompetitors(categoryId, { ...parts, reviewer: who }) }),
    saveTerms: (text) => act(async () => { await api.current.saveCategoryTerms(categoryId, text, who) }, 'draft'),
    make: () => act(async () => { await api.current.makeDraft(categoryId, who) }, 'draft'),
    paste: (text) => act(async () => { await api.current.pasteDraft(categoryId, text, draft?.revision ?? null, who) }, 'draft'),
    edit: (index, text) => act(async () => { await api.current.editQuestion(categoryId, index, text, revision, who) }, 'draft'),
    remove: (index) => act(async () => { await api.current.removeQuestion(categoryId, index, revision, who) }, 'draft'),
    regenerate: (index) => act(async () => { await api.current.regenerateQuestion(categoryId, index, revision, who) }, 'draft'),
    replace: () => act(async () => { await api.current.replaceDraft(categoryId, revision, who) }, 'draft'),
    approve: () => act(async () => { await api.current.approveDraft(categoryId, revision, who) }, 'draft'),
    discard: () => act(async () => { await api.current.discardDraft(categoryId, who) }, 'draft'),
  }
  return (
    <QuestionSetsPanel
      categories={categories}
      categoryId={categoryId}
      onPick={setCategoryId}
      competitors={competitors}
      draft={draft}
      reviews={reviews}
      busy={busy}
      message={message}
      job={job}
      draftMessage={draftMessage}
      handlers={handlers}
    />
  )
}
