import { describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { blocks, inline, marked } from './draftText.js'

describe('inline', () => {
  test('reads bold, italic, code and links', () => {
    const pieces = inline('A **bold** and *soft* word, `code`, and [a page](https://example.com/x).')
    assert.deepEqual(
      pieces.map((p) => [p.text, p.bold, p.italic, p.code, p.href]),
      [
        ['A ', undefined, undefined, undefined, undefined],
        ['bold', true, undefined, undefined, undefined],
        [' and ', undefined, undefined, undefined, undefined],
        ['soft', undefined, true, undefined, undefined],
        [' word, ', undefined, undefined, undefined, undefined],
        ['code', undefined, undefined, true, undefined],
        [', and ', undefined, undefined, undefined, undefined],
        ['a page', undefined, undefined, undefined, 'https://example.com/x'],
        ['.', undefined, undefined, undefined, undefined],
      ],
    )
  })

  test('drops the address of a link that could run a script, and keeps its words', () => {
    const [piece] = inline('[click](javascript:alert(1))')
    assert.equal(piece.text, 'click')
    assert.equal(piece.href, undefined)
  })

  test('keeps brackets that are not links as plain text', () => {
    assert.equal(inline('[FACT NEEDED: the price] and 5 * 3')[0].text, '[FACT NEEDED: the price] and 5 * 3')
  })
})

describe('blocks', () => {
  const draft = '# Title\n\nFirst line\nsecond line.\n\n## Why\n* one\n* two\n\n1. a\n2. b\n\n---\n```json\n{"a": 1}\n```\nLast.'

  test('splits headings, paragraphs, lists, rules and code', () => {
    assert.deepEqual(
      blocks(draft).map((b) => b.type + (b.level ?? '') + (b.ordered === undefined ? '' : b.ordered ? ':ordered' : ':bullets')),
      ['heading1', 'paragraph', 'heading2', 'list:bullets', 'list:ordered', 'rule', 'code', 'paragraph'],
    )
    assert.equal(blocks(draft)[1].pieces[0].text, 'First line second line.')
    assert.equal(blocks(draft)[6].text, '{"a": 1}')
  })

  test('an empty or missing draft has no blocks and an open code block is closed', () => {
    assert.deepEqual(blocks(''), [])
    assert.deepEqual(blocks(undefined), [])
    assert.equal(blocks('```\nopen')[0].text, 'open')
  })

  test('text with angle brackets stays text', () => {
    assert.equal(blocks('<script>alert(1)</script>')[0].pieces[0].text, '<script>alert(1)</script>')
  })
})

describe('marked', () => {
  test('marks the quote of a claim whatever the spaces between its words', () => {
    const parts = marked('It costs 99   dollars a month for every team. Fine.', [{ quote: 'it costs 99 dollars a month' }])
    assert.deepEqual(parts, [{ text: 'It costs 99   dollars a month', kind: 'claim' }, { text: ' for every team. Fine.' }])
  })

  test('marks the places where the writer asked for a fact', () => {
    const parts = marked('We have [FACT NEEDED: the number of customers] today.')
    assert.deepEqual(parts.map((p) => p.kind), [undefined, 'needed', undefined])
  })

  test('words with special characters are matched as plain words', () => {
    assert.equal(marked('Costs $5 (really).', [{ quote: '$5 (really)' }])[1].kind, 'claim')
  })

  test('with nothing to mark the text comes back whole', () => {
    assert.deepEqual(marked('Plain.', []), [{ text: 'Plain.' }])
    assert.deepEqual(marked('Plain.', [{ quote: '' }, {}]), [{ text: 'Plain.' }])
  })
})
