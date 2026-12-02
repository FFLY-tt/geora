// The top of the result: how many of the answers mention the company, the normal range of that
// count, a line that says this is one snapshot, and the day a fresh check can run. citation_visibility
// is the one number that matters to the reader, shown as a real answer count, never as a 0 to 100
// score. It never fabricates a number when the backend reports insufficient data.
import { freshCheckText, headlineText, normalRangeText, SNAPSHOT_TEXT } from '../utils/resultPage.js'
import { unavailableText } from '../utils/scoreDisplay.js'

export default function CitationResultCard({ citation, normalRange = null, freshUntil = null }) {
  const hasData = citation && citation.score !== -1
  const fresh = freshCheckText(freshUntil)

  if (!hasData) {
    // score === -1 (or citation missing entirely): never show 0 or a bar.
    // details.reason is a technical note for us (API names, errors), so
    // the customer sees the plain explanation instead.
    const reason = unavailableText(citation)
    return (
      <div>
        <p className="citation-result-headline citation-result-headline-empty">Not enough data</p>
        <p className="citation-result-subtext">{reason}</p>
        {fresh && <p className="citation-result-subtext">{fresh}</p>}
      </div>
    )
  }

  // details.mentions and details.total are the count behind the headline. Older saved results lack them:
  // the count is then added up from the answers. The normal range comes from the backend.
  const range = normalRangeText(normalRange)

  return (
    <div>
      <h2 className="citation-result-headline">{headlineText(citation.details)}</h2>
      {range && <p className="citation-result-subtext">{range}</p>}
      <p className="citation-result-subtext">{SNAPSHOT_TEXT}</p>
      {fresh && <p className="citation-result-subtext">{fresh}</p>}
    </div>
  )
}
