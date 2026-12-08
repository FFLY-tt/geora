import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  CONTACT_BUTTON_TEXT,
  dayText,
  FIRST_STEPS_PROMISE,
  FIRST_STEPS_TITLE,
  freshCheckText,
  headlineText,
  mentionCounts,
  normalRangeText,
  REPORT_EXPIRED_TEXT,
  SNAPSHOT_TEXT,
} from './resultPage.js'

test('the headline counts the answers that mention you', () => {
  assert.equal(headlineText({ mentions: 5, total: 15 }), 'AI mentioned you in 5 of 15 answers.')
  assert.equal(headlineText({ mentions: 0, total: 15 }), 'AI mentioned you in 0 of 15 answers.')
})

test('an older result without counts is added up from the answers', () => {
  const details = { per_query_results: [{ runs: [{ status: 'ok', is_hit: true }, { status: 'error' }] }, { runs: [{ status: 'ok', is_hit: false }] }] }
  assert.deepEqual(mentionCounts(details), { mentions: 1, total: 2 })
  assert.equal(normalRangeText(null), null)
})

test('the normal range is written in plain words with no dash', () => {
  assert.equal(normalRangeText({ low: 2, high: 8, total: 15 }), 'Normal range: 2 to 8 of 15.')
  assert.equal(normalRangeText({ low: 0, high: 2, total: 15 }), 'Normal range: 0 to 2 of 15.')
  assert.equal(normalRangeText({ low: 13, high: 15, total: 15 }), 'Normal range: 13 to 15 of 15.')
  assert.equal(normalRangeText({ low: 2, high: 8 }), null)
  assert.equal(normalRangeText({ low: 2, high: 8, total: 0 }), null)
  assert.equal(normalRangeText(undefined), null)
})

test('the snapshot line is the one the owner confirmed on December 7, and it cannot change by accident', () => {
  assert.equal(
    SNAPSHOT_TEXT,
    'AI answers change from day to day. This is one check on one day. Weekly tracking checks again every week, so you see the real trend.',
  )
  assert.doesNotMatch(SNAPSHOT_TEXT, /snapshot|90 answers/i)
})

test('the words at the bottom of the page are the ones the owner wrote', () => {
  assert.equal(FIRST_STEPS_TITLE, 'What we would do first')
  assert.equal(FIRST_STEPS_PROMISE, 'Nothing goes live without your approval.')
  assert.equal(CONTACT_BUTTON_TEXT, 'Talk to us about weekly tracking')
  assert.equal(REPORT_EXPIRED_TEXT, 'This report has expired. Contact us for a fresh one.')
})

test('the day of the next check is written the way a person says it', () => {
  assert.equal(dayText('2026-12-08T10:00:00+00:00', 'UTC'), 'December 8')
  assert.equal(dayText('2026-01-02T10:00:00+00:00', 'UTC'), 'January 2')
  assert.equal(freshCheckText('2026-12-08T10:00:00+00:00', 'UTC'), 'You can run a fresh check on December 8.')
  // Where the reader lives decides the day: 23:30 in UTC is already the next day in Tokyo.
  assert.equal(dayText('2026-12-07T23:30:00+00:00', 'Asia/Tokyo'), 'December 8')
})

test('no date, no line', () => {
  assert.equal(freshCheckText(null), null)
  assert.equal(freshCheckText(undefined), null)
  assert.equal(freshCheckText('not a date'), null)
})
