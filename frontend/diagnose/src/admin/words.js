// The plain words of the admin page. Every text a person can read here follows the rules in CLAUDE.md, so they are
// kept in one place and checked by adminText.test.js.

export const STATE_TEXT = {
  proposed: 'Waiting for a draft',
  drafted: 'Draft ready',
  awaiting_approval: 'Waiting for your decision',
  approved: 'Approved',
  executed: 'Published',
  measured: 'Measured',
  rejected: 'Rejected',
  failed: 'Failed',
}

export const KIND_TEXT = {
  'pages-for-ai': 'Pages for AI',
  'comparison-page': 'Comparison page',
  'list-inclusion': 'Best tools list',
  'article-inclusion': 'Guide or article',
  'review-site-profile': 'Review site profile',
  'community-answer-draft': 'Community answer',
  'ai-readability-fix': 'Easy to read fix',
}

export const JOB_TEXT = {
  queued: 'Waiting for a free worker',
  running: 'Working on it now',
  done: 'Finished',
  failed: 'Did not finish',
}

export const stateText = (state) => STATE_TEXT[state] ?? 'In progress'
export const kindText = (kind) => KIND_TEXT[kind] ?? 'Task'

/** A moment as a person reads it, for example "Nov 30, 2026, 2:05 PM". Empty when there is none. */
export function moment(iso) {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' })
}

/** Money as a person reads it. Small amounts keep four digits so that a cent is not hidden. */
export function dollars(amount) {
  if (amount === null || amount === undefined || amount === '') return ''
  const number = Number(amount)
  if (!Number.isFinite(number)) return ''
  return `$${number < 1 ? number.toFixed(4) : number.toFixed(2)}`
}

const LOG_TEXT = {
  created: 'The task was made.',
  step_done: 'A step finished.',
  step_skipped: 'A step was done before, so it was not repeated.',
  step_failed: 'A step did not work. It will be tried again.',
  step_stopped: 'A step was stopped.',
  draft_written: 'The draft was written.',
  draft_checked: 'The draft was checked against the facts.',
  draft_edited: 'The words were changed and saved as a new copy.',
  content_changed: 'The task was updated.',
  cap_stop: 'The work stopped because the monthly spending limit was reached.',
}

/** One plain sentence for a line of the task log. */
export function logText(line) {
  if (line.event === 'moved') return `The task is now: ${stateText(line.details?.to).toLowerCase()}.`
  if (line.event === 'decided') return line.details?.decision === 'approved' ? 'The draft was approved.' : 'The draft was rejected.'
  return LOG_TEXT[line.event] ?? 'Something happened.'
}
