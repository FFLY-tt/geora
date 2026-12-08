import { useCallback, useEffect, useRef, useState } from 'react'
import ProspectsPanel from './ProspectsPanel'
import { AdminError } from './api'
import { PROSPECT_PROBLEM } from './words'

const POLL_MS = 5000
const MAX_LINES = 50
const EMPTY_LIST = { rows: [], spent_today_usd: 0, daily_budget_usd: 0 }

const working = (row) => row.status === 'queued' || row.status === 'running'

/** Loads and changes the prospects. The words of the server for a refused change are plain sentences, already in Chinese. */
export default function ProspectsPage({ api, lostToken }) {
  const [kinds, setKinds] = useState([])
  const [text, setText] = useState('')
  const [allKind, setAllKind] = useState('')
  const [rows, setRows] = useState([])
  const [estimate, setEstimate] = useState(null)
  const [list, setList] = useState(EMPTY_LIST)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [copied, setCopied] = useState(0)
  const timer = useRef(null)

  const fail = useCallback(
    (error) => {
      if (!lostToken(error)) setMessage(error instanceof AdminError ? error.message : '出错了。请再试一次。')
    },
    [lostToken],
  )

  const loadList = useCallback(async () => {
    try {
      setList(await api.current.prospects())
    } catch (error) {
      fail(error)
    }
  }, [api, fail])

  useEffect(() => {
    api.current.prospectKinds().then((found) => {
      setKinds(found.kinds)
      setAllKind((current) => current || found.kinds[0]?.category_id || '')
    }, fail)
    loadList()
  }, [api, fail, loadList])

  // Ask again while a report is still being made, so its row changes by itself.
  useEffect(() => {
    clearTimeout(timer.current)
    if (list.rows.some(working)) timer.current = setTimeout(loadList, POLL_MS)
    return () => clearTimeout(timer.current)
  }, [list, loadList])

  const body = () => ({ rows: rows.map((row) => ({ line: row.line, category_id: row.category_id })) })

  function next() {
    const lines = text.split('\n').map((line) => line.trim()).filter(Boolean)
    if (lines.length > MAX_LINES) {
      setMessage('一次最多贴 50 个网址。')
      return
    }
    setMessage('')
    setEstimate(null)
    setRows(lines.map((line) => ({ line, category_id: allKind })))
  }

  async function check() {
    setBusy(true)
    setMessage('')
    try {
      setEstimate(await api.current.estimateProspects(body()))
    } catch (error) {
      fail(error)
    } finally {
      setBusy(false)
    }
  }

  async function start() {
    setBusy(true)
    setMessage('')
    try {
      const answer = await api.current.startProspects({ ...body(), confirmed_usd: estimate.total_usd })
      // A line the server could not queue stays in the box, with the reason, so nothing is lost without a word.
      const refused = (answer?.rows ?? []).filter((row) => row.problem)
      setRows([])
      setEstimate(null)
      setText(refused.map((row) => row.domain).join('\n'))
      if (refused.length > 0) setMessage(`有 ${refused.length} 行没有排上，已经留在清单里。原因：${PROSPECT_PROBLEM[refused[0].problem] ?? '这一行有问题'}。`)
      await loadList()
    } catch (error) {
      fail(error)
    } finally {
      setBusy(false)
    }
  }

  // A failed row goes back to the list step with its own line and kind, so it passes the same cost check before anything is spent.
  function retry(row) {
    setMessage('')
    setEstimate(null)
    setRows([{ line: `${row.domain}, ${row.company_name}`, category_id: row.category_id }])
  }

  async function close(row) {
    setBusy(true)
    try {
      await api.current.closeProspect(row.id)
      await loadList()
    } catch (error) {
      fail(error)
    } finally {
      setBusy(false)
    }
  }

  async function copy(row) {
    try {
      await navigator.clipboard.writeText(`${window.location.origin}${row.link}`)
      setCopied(row.id)
    } catch {
      setMessage('没能复制。请自己选中链接复制。')
    }
  }

  return (
    <ProspectsPanel
      kinds={kinds}
      text={text}
      onText={setText}
      rows={rows}
      onRowKind={(index, category) => {
        setEstimate(null)
        setRows((current) => current.map((row, i) => (i === index ? { ...row, category_id: category } : row)))
      }}
      allKind={allKind}
      onAllKind={(category) => {
        setAllKind(category)
        setEstimate(null)
        setRows((current) => current.map((row) => ({ ...row, category_id: category })))
      }}
      onNext={next}
      estimate={estimate}
      onCheck={check}
      onStart={start}
      onCancel={() => {
        setRows([])
        setEstimate(null)
      }}
      list={list}
      onClose={close}
      onCopy={copy}
      onRetry={retry}
      copied={copied}
      busy={busy}
      message={message}
    />
  )
}
