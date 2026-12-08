import { useEffect, useState } from 'react'
import ResultPage from './ResultPage'
import ContactButton from './ContactButton'
import { fetchReport } from '../api'
import { PREPARED_FOR, REPORT_EXPIRED_TEXT, REPORT_LOST_TEXT, REPORT_PREPARING_TEXT } from '../utils/resultPage.js'

const POLL_MS = 5000

// The result page opened from a share link. It is the same result page as the free one, with no email box, a line that says who it is for,
// and the contact button. A link that ended says so and offers the contact button. The page asks again while the report is not ready.
export default function SharedReport({ id, token }) {
  const [answer, setAnswer] = useState(null)
  const [lost, setLost] = useState(false)

  useEffect(() => {
    let cancelled = false
    let timer
    async function load() {
      try {
        const body = await fetchReport(token, id)
        if (cancelled) return
        setLost(false)
        setAnswer(body)
        if (body.status === 'preparing') timer = setTimeout(load, POLL_MS)
      } catch {
        if (cancelled) return
        setLost(true)
      }
    }
    load()
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [id, token])

  if (lost) return <div className="page"><section className="section"><p className="form-error">{REPORT_LOST_TEXT}</p></section></div>
  if (!answer) return <div className="page" />

  if (answer.status === 'expired') {
    return (
      <div className="page">
        <section className="section">
          <p className="report-expired">{REPORT_EXPIRED_TEXT}</p>
          <ContactButton url={answer.contact_url} />
        </section>
      </div>
    )
  }

  return (
    <div className="page">
      <section className="section">
        <p className="prepared-for">
          {PREPARED_FOR} <span data-external="true">{answer.company_name}</span>
        </p>
        {answer.status === 'preparing' && <p>{REPORT_PREPARING_TEXT}</p>}
      </section>
      {answer.status === 'ready' && <ResultPage result={answer.result} unlocked onUnlock={() => {}} />}
    </div>
  )
}
