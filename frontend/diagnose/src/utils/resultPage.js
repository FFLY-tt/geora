// The words at the top of the result page: the headline, the normal range, the snapshot line and the date of the next check. Everything is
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

/** What one check is: a single snapshot, next to the weekly tracking. */
export const SNAPSHOT_TEXT = 'This is one snapshot. Weekly tracking measures 90 answers to show the real trend.'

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
