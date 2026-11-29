import { describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { advance, ceilingFor, CREEP_PER_SECOND, displayed, receive, startTracker } from './progress.js'

const run = (steps) => steps.reduce((tracker, step) => step(tracker), startTracker())
const server = (status, percent) => (tracker) => receive(tracker, status, percent)
const wait = (seconds, reduced = false) => (tracker) => advance(tracker, seconds, reduced)

describe('the number next to the progress bar', () => {
  test('it starts at 0', () => {
    assert.equal(displayed(startTracker()), 0)
  })

  test('it follows the number from the server', () => {
    assert.equal(displayed(run([server('running', 37)])), 37)
  })

  test('it only goes up, even when the server sends a lower number', () => {
    const tracker = run([server('running', 50), server('running', 20)])
    assert.equal(displayed(tracker), 50)
    assert.equal(tracker.server, 50)
  })

  test('it creeps forward between two answers', () => {
    const tracker = run([server('running', 10), wait(4)])
    assert.equal(displayed(tracker), 10 + Math.floor(CREEP_PER_SECOND * 4))
  })

  test('it never passes the start of the next step', () => {
    assert.equal(displayed(run([server('running', 10), wait(1000)])), 39)
    assert.equal(displayed(run([server('running', 40), wait(1000)])), 84)
    assert.equal(displayed(run([server('running', 85), wait(1000)])), 98)
    assert.equal(displayed(run([server('running', 99), wait(1000)])), 99)
  })

  test('the next answer from the server lets it move on', () => {
    const tracker = run([server('running', 10), wait(1000), server('running', 40)])
    assert.equal(displayed(tracker), 40)
  })

  test('it never shows 100 until the check is done', () => {
    assert.equal(displayed(run([server('running', 100), wait(1000)])), 99)
    assert.equal(displayed(run([server('running', 99), wait(1000)])), 99)
    assert.equal(displayed(run([server('done', 100)])), 100)
  })

  test('once done it stays at 100', () => {
    const tracker = run([server('done', 100), server('running', 30), wait(10)])
    assert.equal(displayed(tracker), 100)
  })

  test('a result that was stored before shows 100 at once', () => {
    assert.equal(displayed(run([server('done', 100)])), 100)
  })

  test('a failed check stops where it is and stays there', () => {
    const tracker = run([server('running', 37), wait(2), server('failed', 37), wait(100)])
    assert.equal(displayed(tracker), 37 + Math.floor(CREEP_PER_SECOND * 2))
    assert.equal(tracker.failed, true)
  })

  test('with reduced motion the number only changes when the server answers', () => {
    const tracker = run([server('running', 25), wait(100, true)])
    assert.equal(displayed(tracker), 25)
  })

  test('odd numbers from the server do not break it', () => {
    assert.equal(displayed(run([server('running', undefined)])), 0)
    assert.equal(displayed(run([server('running', -5)])), 0)
    assert.equal(displayed(run([server('running', 250)])), 99)
    assert.equal(displayed(run([server('running', 12.9)])), 12)
  })

  test('the ceiling is one below the start of the next step', () => {
    assert.equal(ceilingFor(0), 39)
    assert.equal(ceilingFor(39), 39)
    assert.equal(ceilingFor(40), 84)
    assert.equal(ceilingFor(85), 98)
    assert.equal(ceilingFor(98), 98)
    assert.equal(ceilingFor(99), 99)
  })
})
