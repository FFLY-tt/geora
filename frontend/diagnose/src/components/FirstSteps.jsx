import { FIRST_STEPS_PROMISE, FIRST_STEPS_TITLE } from '../utils/resultPage.js'

// "What we would do first": up to three one sentence steps from the planning rules, and the promise that nothing goes live without an
// approval. The steps name other companies and websites, so each one is marked as text that is not ours. No steps, no block.
export default function FirstSteps({ steps }) {
  const lines = (Array.isArray(steps) ? steps : []).filter((line) => typeof line === 'string' && line.trim())
  if (lines.length === 0) return null

  return (
    <div className="first-steps">
      <h3 className="first-steps-title">{FIRST_STEPS_TITLE}</h3>
      <ol>
        {lines.slice(0, 3).map((line) => (
          <li key={line}>
            <span data-external="true">{line}</span>
          </li>
        ))}
      </ol>
      <p className="first-steps-promise">{FIRST_STEPS_PROMISE}</p>
    </div>
  )
}
