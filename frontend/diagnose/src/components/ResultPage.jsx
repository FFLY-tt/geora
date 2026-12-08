import { useState } from 'react'
import AnswerSource from './AnswerSource'
import CitationResultCard from './CitationResultCard'
import CompetitorList from './CompetitorList'
import SourceBars from './SourceBars'
import SiteReadiness from './SiteReadiness'
import BreakdownAccordion from './BreakdownAccordion'
import FirstSteps from './FirstSteps'
import ContactButton from './ContactButton'

// The whole result page for one diagnosis, top to bottom, and nothing else: the
// headline, its normal range, the snapshot line and the day of the next fresh check, the competitor list (only when competitors were entered), the bars
// of where AI looked, the bars of how ready the website is, "What we would do first", and a "Show details" button. The contact button closes the page. The
// details behind the button stay locked until an email is entered.
//
// Props: result (the API response), unlocked, onUnlock(email), unlockError, justUnlocked.
// detailsOpen and startOpen only set the starting state: the page text test renders it with
// the details open and every row expanded, so it can read all of it.
export default function ResultPage({
  result,
  unlocked,
  onUnlock,
  unlockError = '',
  justUnlocked = false,
  detailsOpen: startDetailsOpen = false,
  startOpen = false,
}) {
  const [detailsOpen, setDetailsOpen] = useState(startDetailsOpen)
  const citation = result.dimensions.find((dim) => dim.dimension === 'citation_visibility')

  return (
    <>
      <section className="section">
        <AnswerSource engine={result.answer_engine} />
        <div className={justUnlocked ? 'scan-sweep-once' : ''}>
          <CitationResultCard citation={citation} normalRange={result.normal_range} freshUntil={result.fresh_until} />
          <CompetitorList comparison={result.competitor_comparison} />
          <SourceBars sourceBars={result.source_bars} />
          <SiteReadiness readiness={result.site_readiness} />
        </div>
        <FirstSteps steps={result.first_steps} />
        <button type="button" className="btn-mechanical details-toggle" onClick={() => setDetailsOpen((open) => !open)} aria-expanded={detailsOpen}>
          {detailsOpen ? 'Hide details' : 'Show details'}
        </button>
      </section>

      {detailsOpen && (
        <section className="section">
          <BreakdownAccordion
            dimensions={result.dimensions}
            sourceLayers={result.source_layers}
            sourceBars={result.source_bars}
            unlocked={unlocked}
            onUnlock={onUnlock}
            startOpen={startOpen}
          />
          {unlockError && <p className="form-error">{unlockError}</p>}
        </section>
      )}

      <section className="section">
        <ContactButton url={result.contact_url} />
      </section>
    </>
  )
}
