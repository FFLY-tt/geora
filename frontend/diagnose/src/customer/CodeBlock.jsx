/**
 * Code a person copies into their website. It is the one exception to the text rules (CLAUDE.md, Customer-facing UI): code needs
 * brackets, slashes and bars. The mark data-code tells the text test to leave it out, so only code goes in here, never our words.
 */
export default function CodeBlock({ code }) {
  return (
    <pre data-code="true">
      <code>{code}</code>
    </pre>
  )
}
