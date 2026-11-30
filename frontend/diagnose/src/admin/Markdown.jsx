import { blocks, marked } from './draftText'

// Text that does not come from us (a draft, a title from a plan) sits in a flat span marked data-external.
export function External({ children, kind }) {
  return (
    <span data-external="true" className={kind ? `mark mark-${kind}` : undefined}>
      {children}
    </span>
  )
}

function Words({ text, claims }) {
  return marked(text, claims).map((part, index) => (
    <External key={index} kind={part.kind}>
      {part.text}
    </External>
  ))
}

function Pieces({ pieces, claims }) {
  return pieces.map((piece, index) => {
    let content = <Words text={piece.text} claims={claims} />
    if (piece.bold) content = <strong>{content}</strong>
    if (piece.italic) content = <em>{content}</em>
    if (piece.code) content = <code>{content}</code>
    if (piece.href) {
      content = (
        <a href={piece.href} target="_blank" rel="noreferrer noopener">
          {content}
        </a>
      )
    }
    return <span key={index}>{content}</span>
  })
}

/** A draft written in Markdown, shown as a page. The claims without a fact are marked in the text. */
export default function Markdown({ text, claims = [] }) {
  return (
    <div className="draft-text">
      {blocks(text).map((block, index) => {
        if (block.type === 'heading') {
          const Tag = `h${Math.min(6, block.level + 1)}`
          return (
            <Tag key={index}>
              <Pieces pieces={block.pieces} claims={claims} />
            </Tag>
          )
        }
        if (block.type === 'list') {
          const Tag = block.ordered ? 'ol' : 'ul'
          return (
            <Tag key={index}>
              {block.items.map((pieces, at) => (
                <li key={at}>
                  <Pieces pieces={pieces} claims={claims} />
                </li>
              ))}
            </Tag>
          )
        }
        if (block.type === 'code') {
          return (
            <pre key={index}>
              <External>{block.text}</External>
            </pre>
          )
        }
        if (block.type === 'rule') return <hr key={index} />
        return (
          <p key={index}>
            <Pieces pieces={block.pieces} claims={claims} />
          </p>
        )
      })}
    </div>
  )
}
