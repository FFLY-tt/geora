// A small, safe Markdown reader for drafts. It makes plain data (blocks and pieces of text), never HTML, so a draft can
// not put a script in the page. It knows headings, paragraphs, lists, code blocks, bold, italic, code and links.

const SAFE_ADDRESS = /^(https?:\/\/|\/)/i

/** Pieces of one line of text: { text, bold, italic, code, href }. */
export function inline(source) {
  const pieces = []
  let plain = ''
  const flush = () => {
    if (plain) pieces.push({ text: plain })
    plain = ''
  }
  let index = 0
  while (index < source.length) {
    const rest = source.slice(index)
    let match
    if ((match = /^\*\*([^*]+)\*\*/.exec(rest)) || (match = /^__([^_]+)__/.exec(rest))) {
      flush()
      pieces.push({ text: match[1], bold: true })
    } else if ((match = /^`([^`]+)`/.exec(rest))) {
      flush()
      pieces.push({ text: match[1], code: true })
    } else if ((match = /^\*([^*\s][^*]*)\*/.exec(rest))) {
      flush()
      pieces.push({ text: match[1], italic: true })
    } else if ((match = /^\[([^\]]+)\]\(([^)\s]+)\)/.exec(rest))) {
      flush()
      pieces.push({ text: match[1], href: SAFE_ADDRESS.test(match[2]) ? match[2] : undefined })
    }
    if (match) {
      index += match[0].length
    } else {
      plain += source[index]
      index += 1
    }
  }
  flush()
  return pieces
}

/** Blocks of a draft: heading, paragraph, list, code or rule. */
export function blocks(markdown) {
  const lines = String(markdown ?? '').replace(/\r\n?/g, '\n').split('\n')
  const out = []
  let paragraph = []
  let list = null
  let code = null
  const endParagraph = () => {
    if (paragraph.length) out.push({ type: 'paragraph', pieces: inline(paragraph.join(' ')) })
    paragraph = []
  }
  const endList = () => {
    if (list) out.push(list)
    list = null
  }
  for (const line of lines) {
    if (code) {
      if (line.startsWith('```')) {
        out.push({ type: 'code', text: code.join('\n') })
        code = null
      } else {
        code.push(line)
      }
      continue
    }
    if (line.startsWith('```')) {
      endParagraph()
      endList()
      code = []
      continue
    }
    const heading = /^(#{1,6})\s+(.*)$/.exec(line)
    const item = /^\s*(?:[-*•]|(\d+)[.)])\s+(.*)$/.exec(line)
    if (heading) {
      endParagraph()
      endList()
      out.push({ type: 'heading', level: heading[1].length, pieces: inline(heading[2].trim()) })
    } else if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
      endParagraph()
      endList()
      out.push({ type: 'rule' })
    } else if (item) {
      endParagraph()
      const ordered = item[1] !== undefined
      if (!list || list.ordered !== ordered) {
        endList()
        list = { type: 'list', ordered, items: [] }
      }
      list.items.push(inline(item[2].trim()))
    } else if (!line.trim()) {
      endParagraph()
      endList()
    } else {
      endList()
      paragraph.push(line.trim())
    }
  }
  if (code) out.push({ type: 'code', text: code.join('\n') })
  endParagraph()
  endList()
  return out
}

const escapeRegex = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/**
 * Cut `text` into flat parts, marking the words of the claims that have no fact behind them (kind 'claim') and the
 * places where the writer asked for a fact (kind 'needed'). A quote is found whatever the spaces between its words.
 */
export function marked(text, claims = []) {
  const quotes = claims
    .map((claim) => String(claim.quote ?? '').trim().split(/\s+/).filter(Boolean).map(escapeRegex).join('\\s+'))
    .filter(Boolean)
  const found = new RegExp([...quotes, '\\[FACT NEEDED:[^\\]]*\\]'].join('|'), 'gi')
  const parts = []
  let last = 0
  for (const match of text.matchAll(found)) {
    if (match.index > last) parts.push({ text: text.slice(last, match.index) })
    parts.push({ text: match[0], kind: /^\[FACT NEEDED:/i.test(match[0]) ? 'needed' : 'claim' })
    last = match.index + match[0].length
  }
  if (last < text.length) parts.push({ text: text.slice(last) })
  return parts.length ? parts : [{ text }]
}
