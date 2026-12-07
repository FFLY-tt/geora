// The words of the customer's pages that depend on data. They are plain functions so a test can read every sentence.
// The rules of CLAUDE.md apply: short sentences, no brackets, no dashes, no slashes, none of the internal words,
// and no promise about rank or about what AI tools will say.
import { cleanPageTitle, plainText, siteName } from '../utils/text'

export const REFUSALS = {
  not_invited: 'This email has not been invited yet. Please ask us for an invite.',
  again: 'Sign in did not work. Please try again.',
}

/** "2026-12-01T09:00:00+00:00" becomes "December 1, 2026". Empty when the date is not readable. */
export function dateText(value) {
  const date = new Date(value)
  if (!value || Number.isNaN(date.getTime())) return ''
  return date.toLocaleDateString('en-US', { year: 'numeric', month: 'long', day: 'numeric', timeZone: 'UTC' })
}

export const pagesText = (count) => (count === 1 ? '1 page delivered' : `${count} pages delivered`)

/** The title of a page of ours, cleaned of what the rules do not allow. The site name stands in for an empty title. */
export function titleText(title, link = '') {
  return cleanPageTitle(title) || (link ? `A page on ${siteName(link)}` : 'Untitled page')
}

export const clean = plainText

/**
 * What to say about the latest check. `name` is the company. Returns { state, direction, lines } where each line is
 * an array of pieces: a string is ours, { external } is the company name or another outside word.
 */
export function thisWeek(week, name) {
  if (!week) {
    return { state: null, direction: null, lines: [['We have no result for you yet. Your first check will show up here.']] }
  }
  const when = dateText(week.checked_at)
  if (!week.mentioned) {
    const lines = [['In our latest check, AI tools did not mention ', { external: name }, '. That is where we start.']]
    if (week.first_signs?.includes('Seen again')) lines.push(['An early sign: ', { external: name }, ' was seen again in a later check.'])
    else if (week.first_signs?.includes('First seen, watching')) lines.push(['An early sign: ', { external: name }, ' was seen once. We are watching to see if it comes back.'])
    if (when) lines.push([`Checked on ${when}.`])
    return { state: 'Not yet mentioned', direction: null, lines }
  }
  const lines = [['In our latest check, AI tools mentioned ', { external: name }, ` in ${week.percent}% of answers.`]]
  if (week.range_low !== null && week.range_high !== null) lines.push([`A normal wobble puts this between ${week.range_low}% and ${week.range_high}%.`])
  const start = week.start_percent === null || week.start_percent === undefined ? '' : ` You started at ${week.start_percent}%.`
  if (week.direction === 'up') lines.push([`This is up from where you started, by more than normal wobble.${start}`])
  else if (week.direction === 'down') lines.push([`This is down from where you started, by more than normal wobble.${start}`])
  else if (week.direction === 'within') lines.push([`This is within normal wobble of where you started.${start}`])
  if (when) lines.push([`Checked on ${when}.`])
  const direction = { up: 'Up', down: 'Down', within: 'Within normal wobble' }[week.direction] ?? null
  return { state: 'Mentioned', direction, lines }
}
