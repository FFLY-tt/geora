// The words of the result page: the headline, the normal range, the snapshot line, the date of the next check and the lines at the bottom. Everything is
// built from numbers the backend already sent.

function percent(value) {
  return `${Math.round(value * 100)}%`
}

/** The mentions and answers behind the headline, from the citation dimension's details. */
export function mentionCounts(details) {
  if (details && Number.isFinite(details.mentions) && Number.isFinite(details.total) && details.total > 0) {
    return { mentions: details.mentions, total: details.total }
  }
  let mentions = 0
  let total = 0
  for (const entry of details?.per_query_results || []) {
    for (const run of entry.runs || []) {
      if (run.status === 'ok') {
        total += 1
        if (run.is_hit) mentions += 1
      }
    }
  }
  return { mentions, total }
}

/** "AI mentioned you in 5 of 15 answers." */
export function headlineText(details) {
  const { mentions, total } = mentionCounts(details)
  return `AI mentioned you in ${mentions} of ${total} answers.`
}

/** "Normal range: 2 to 8 of 15." or null when the result has no range to give. */
export function normalRangeText(normalRange) {
  if (!normalRange || !Number.isFinite(normalRange.low) || !Number.isFinite(normalRange.high) || !(normalRange.total > 0)) return null
  return `Normal range: ${normalRange.low} to ${normalRange.high} of ${normalRange.total}.`
}

/** What one check is: one day, next to the weekly tracking. The owner confirmed these words on December 7. */
export const SNAPSHOT_TEXT =
  'AI answers change from day to day. This is one check on one day. Weekly tracking checks again every week, so you see the real trend.'

/** The words around the steps and the button at the bottom of the page. */
export const FIRST_STEPS_TITLE = 'What we would do first'
export const FIRST_STEPS_PROMISE = 'Nothing goes live without your approval.'
export const CONTACT_BUTTON_TEXT = 'Talk to us about weekly tracking'
export const PREPARED_FOR = 'Prepared for'
export const REPORT_EXPIRED_TEXT = 'This report has expired. Contact us for a fresh one.'
export const REPORT_PREPARING_TEXT = 'We are still getting this report ready. Please check again in a minute.'
export const REPORT_LOST_TEXT = 'We could not load this report. Please try again in a minute.'

/**
 * "December 8": the day in the reader's own place, in plain English. `timeZone` is only for tests.
 * Returns null when there is no date to give.
 */
export function dayText(isoTime, timeZone) {
  const time = isoTime ? new Date(isoTime) : null
  if (!time || Number.isNaN(time.getTime())) return null
  return time.toLocaleDateString('en-US', { month: 'long', day: 'numeric', ...(timeZone ? { timeZone } : {}) })
}

/** "You can run a fresh check on December 8." or null when the result does not say. */
export function freshCheckText(freshUntil, timeZone) {
  const day = dayText(freshUntil, timeZone)
  return day ? `You can run a fresh check on ${day}.` : null
}
