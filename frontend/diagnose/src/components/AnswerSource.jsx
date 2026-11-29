// One short line that says which AI wrote the answers the result is built from. Shown only for an engine
// we have a plain name for. The backend sends the engine as a code.
const ENGINE_NAMES = {
  perplexity: 'Perplexity',
  vertex_gemini: 'Google Gemini',
}

export default function AnswerSource({ engine }) {
  const name = ENGINE_NAMES[engine]
  if (!name) return null
  return <p className="cache-notice">Answers from {name}</p>
}
