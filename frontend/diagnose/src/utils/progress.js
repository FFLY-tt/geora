// The number shown next to the progress bar.
//
// The backend sends a whole number from 0 to 99 while the check runs, and 100 only when the result is saved.
// It sends it every 2 or 3 seconds. Between two answers the number creeps forward at a slow, steady speed, so the
// page does not look stuck. The creeping follows these rules:
//   - the number only goes up, never down
//   - it never passes the start of the next step, so it cannot promise more than the backend has said
//   - it shows 100 only when the check is really done
//   - when the check fails it stops where it is

// Where each step of the check starts, in percent. These match the weights in backend/diagnosis/progress.py.
export const STEP_STARTS = [0, 40, 85, 99]
// How fast the number creeps between two answers, in percent per second.
export const CREEP_PER_SECOND = 0.25

/** The highest number the page may show for a server number: one below the start of the next step. */
export function ceilingFor(serverPercent) {
  const next = STEP_STARTS.find((start) => start > serverPercent)
  return next === undefined ? 99 : Math.min(99, next - 1)
}

/** A new tracker. `shown` has decimals inside and is rounded down when it is displayed. */
export function startTracker() {
  return { shown: 0, server: 0, finished: false, failed: false }
}

/**
 * What the backend just said. Returns a new tracker. `status` is queued, running, done or failed.
 * A server number below the one already shown is ignored.
 */
export function receive(tracker, status, serverPercent) {
  if (tracker.finished) return tracker
  if (status === 'done') return { ...tracker, shown: 100, server: 100, finished: true }
  if (status === 'failed') return { ...tracker, failed: true }
  const server = Math.max(tracker.server, Math.min(99, Math.max(0, Math.floor(serverPercent) || 0)))
  return { ...tracker, server, failed: false, shown: Math.max(tracker.shown, server) }
}

/** `seconds` have passed with no new answer. Returns a new tracker. Reduced motion means no creeping. */
export function advance(tracker, seconds, reducedMotion = false) {
  if (tracker.finished || tracker.failed || reducedMotion || seconds <= 0) return tracker
  const limit = ceilingFor(tracker.server)
  if (tracker.shown >= limit) return tracker
  return { ...tracker, shown: Math.min(limit, tracker.shown + CREEP_PER_SECOND * seconds) }
}

/** The whole number to show. 100 only for a finished check. */
export function displayed(tracker) {
  if (tracker.finished) return 100
  return Math.min(99, Math.floor(tracker.shown))
}
