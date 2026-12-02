import { useCallback, useEffect, useState } from 'react'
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

  const fail = useCallback(
    (error) => {
      if (!lostToken(error)) setMessage(error instanceof AdminError ? error.message : 'Something went wrong. Please try again.')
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
    loadCategory()
  }, [loadCategory])

  const act = async (work) => {
    setBusy(true)
    setMessage('')
    try {
      await work()
      await Promise.all([loadCategory(), loadList()])
    } catch (error) {
      fail(error)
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
    make: () => act(async () => { await api.current.makeDraft(categoryId, who) }),
    edit: (index, text) => act(async () => { await api.current.editQuestion(categoryId, index, text, revision, who) }),
    remove: (index) => act(async () => { await api.current.removeQuestion(categoryId, index, revision, who) }),
    regenerate: (index) => act(async () => { await api.current.regenerateQuestion(categoryId, index, revision, who) }),
    replace: () => act(async () => { await api.current.replaceDraft(categoryId, revision, who) }),
    approve: () => act(async () => { await api.current.approveDraft(categoryId, revision, who) }),
    discard: () => act(async () => { await api.current.discardDraft(categoryId, who) }),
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
      handlers={handlers}
    />
  )
}
