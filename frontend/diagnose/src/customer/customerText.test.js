// Keeps the customer's own pages readable for people who are not technical. It renders the real components from demo data
// (a made up company called Acme Demo), reads every piece of text a visitor can see and fails when that text breaks the
// Customer-facing UI rules in CLAUDE.md: no brackets, dashes, vertical bars or separating slashes, none of the internal words,
// and none of the words that promise what we cannot promise. Words from outside (the company name, titles, the draft) are
// marked data-external. They are checked for the characters and left out of the word check.
import { after, before, describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { startRenderer, visibleText } from '../testSupport/pageText.js'

const FORBIDDEN_CHARACTERS = /[()[\]{}|—–−]/
const FORBIDDEN_SEPARATORS = /\s-\s|--|\s\/\s/
const INTERNAL_WORDS =
  /\b(reliance|presence|gap|coverage|citations?|unknown|layers?|method|versions?|cache|cached|engine|judg(?:e)?ments?|beta|confidence interval|wilson)\b/i
// The one list of words we never use is shared with the draft check of the backend.
const PROMISE_LIST = JSON.parse(readFileSync(new URL('../../../../backend/shared/promise_phrases.json', import.meta.url), 'utf8'))
const PROMISES = new RegExp(`\\b(${PROMISE_LIST.ui.join('|')})\\b`, 'i')

const demo = JSON.parse(readFileSync(new URL('../fixtures/customer_demo.json', import.meta.url), 'utf8'))
const NAME = demo.company.name
const noop = () => {}

let Home
let DraftPage
let TicketPage
let SignIn
let CodeBlock
let words
let api
let renderer

before(async () => {
  renderer = await startRenderer()
  Home = await renderer.load('/src/customer/Home.jsx')
  DraftPage = (await renderer.load('/src/customer/DraftPage.jsx')).default
  TicketPage = (await renderer.load('/src/customer/TicketPage.jsx')).default
  SignIn = (await renderer.load('/src/customer/SignIn.jsx')).default
  words = await renderer.load('/src/customer/words.js')
  CodeBlock = (await renderer.load('/src/customer/CodeBlock.jsx')).default
  api = await renderer.load('/src/customer/api.js')
})

after(async () => {
  await renderer.close()
})

function assertRules({ all, ours }, label) {
  const bad = all.match(FORBIDDEN_CHARACTERS)
  assert.equal(bad, null, `${label}: forbidden character ${bad && JSON.stringify(bad[0])} near "${bad && all.slice(Math.max(0, bad.index - 40), bad.index + 40)}"`)
  const separator = all.match(FORBIDDEN_SEPARATORS)
  assert.equal(separator, null, `${label}: separator ${separator && JSON.stringify(separator[0])} near "${separator && all.slice(Math.max(0, separator.index - 40), separator.index + 40)}"`)
  const word = ours.match(INTERNAL_WORDS)
  assert.equal(word, null, `${label}: internal word "${word && word[0]}" near "${word && ours.slice(Math.max(0, word.index - 50), word.index + 50)}"`)
  const promise = ours.match(PROMISES)
  assert.equal(promise, null, `${label}: a promise we cannot keep, "${promise && promise[0]}"`)
}

const text = (element) => visibleText(renderToStaticMarkup(element))
const homeOf = (week, overrides = {}) => ({ company: demo.company, this_week: week, waiting: demo.waiting, with_us: demo.with_us, delivered: demo.delivered, ...overrides })
const draftOf = (overrides = {}) => ({ ...demo.draft, ...overrides })
const page = (draft, props = {}) => createElement(DraftPage, { draft, busy: false, message: '', onBack: noop, onApprove: noop, onReject: noop, onAsk: noop, ...props })

describe('the home page follows the text rules', () => {
  for (const [name, week] of Object.entries({ mentioned: demo.mentioned, up: demo.up, down: demo.down, not_yet: demo.not_yet, not_yet_again: demo.not_yet_again, nothing: null })) {
    test(`this week, ${name}`, () => {
      const seen = text(createElement(Home.default, { home: homeOf(week), onOpen: noop }))
      assert.ok(seen.all.includes('This week') && seen.all.includes('Waiting for you') && seen.all.includes('Delivered'))
      assertRules(seen, `this week, ${name}`)
    })
  }

  test('the two states and the three directions use the agreed words', () => {
    const says = (week) => text(createElement(Home.ThisWeek, { week, name: NAME })).all
    assert.ok(says(demo.not_yet).includes('Not yet mentioned'))
    assert.ok(says(demo.mentioned).includes('Mentioned') && says(demo.mentioned).includes('Within normal wobble'))
    assert.ok(says(demo.up).includes('Up'))
    assert.ok(says(demo.down).includes('Down'))
    assert.ok(says(demo.mentioned).includes('between 7% and 45%'))
  })

  test('empty lists say what happens next', () => {
    const seen = text(createElement(Home.default, { home: homeOf(null, { waiting: [], with_us: [], delivered: { count: 0, months: [] } }), onOpen: noop }))
    assert.ok(seen.all.includes('Nothing is waiting for you.'))
    assert.ok(seen.all.includes('0 pages delivered'))
    assertRules(seen, 'empty home')
  })

  test('the number on top of the delivery list equals the rows and each row has its proof', () => {
    const markup = renderToStaticMarkup(createElement(Home.Delivered, { delivered: demo.delivered }))
    assert.equal((markup.match(/class="delivered-row"/g) ?? []).length, demo.delivered.count)
    assert.ok(markup.includes('3 pages delivered'))
    const seen = visibleText(markup)
    assert.ok(seen.all.includes('Approved by ana@acme.example'))
    assert.ok(seen.all.includes('since December 4, 2026'))
    assert.ok(markup.includes('href="https://www.acme.example/blog/launch-week"'))
    assertRules(seen, 'delivered')
  })

  test('the title of a page loses its site name, and an empty title shows the site', () => {
    const seen = text(createElement(Home.Delivered, { delivered: demo.delivered })).all
    assert.ok(seen.includes('Plan a launch week with Acme Demo'))
    assert.ok(!seen.includes('Acme Demo | Acme Demo'))
    assert.ok(seen.includes('A page on acme.example'))
  })

  test('a title with brackets and dashes is cleaned', () => {
    const delivered = { count: 1, months: [{ month: '2026-12', label: 'December 2026', items: [{ ...demo.delivered.months[0].items[0], title: 'Ten tips (2026) for launch week | Blog' }] }] }
    assertRules(text(createElement(Home.Delivered, { delivered })), 'cleaned title')
  })
})

describe('the draft page follows the text rules', () => {
  const cases = {
    'a clean draft': draftOf(),
    'a draft with a missing fact': draftOf({
      body: 'Acme Demo has many customers.', facts_needed: ['[FACT NEEDED: number of customers]'], can_decide: false,
      blocked_reason: 'This draft is missing facts. Please fill them in below.',
    }),
    'a draft with a claim and no fact': draftOf({
      unsupported_claims: [{ quote: 'We have 40 customers.', reason: 'No fact says so.' }], can_decide: false,
      blocked_reason: 'Some claims in this draft have no fact behind them yet. Please ask for changes.',
    }),
    'a draft the customer asked to change': draftOf({
      can_decide: false, can_reject: false, can_ask_for_changes: false, blocked_reason: 'You asked for changes. We will bring this draft back to you.',
      asked_for_changes: { reason: 'Please add our pricing page.', by: 'ana@acme.example', at: '2026-12-03T10:00:00+00:00' },
    }),
    'an approved draft': draftOf({ status: 'approved', decision: { decision: 'approved', by: 'ana@acme.example', at: '2026-12-03T10:00:00+00:00', reason: null } }),
    'a rejected draft': draftOf({ status: 'rejected', decision: { decision: 'rejected', by: 'ana@acme.example', at: '2026-12-03T10:00:00+00:00', reason: 'Not our topic.' } }),
  }
  for (const [name, draft] of Object.entries(cases)) {
    test(name, () => {
      const seen = text(page(draft, { message: name === 'a clean draft' ? 'Please say what you want us to change.' : '' }))
      assert.ok(seen.all.includes('Back to your work'))
      assertRules(seen, name)
    })
  }

  test('a clean draft shows the three answers and nothing is blocked', () => {
    const markup = renderToStaticMarkup(page(cases['a clean draft']))
    const { all } = visibleText(markup)
    for (const label of ['Approve', 'Request changes', 'Reject']) assert.ok(all.includes(label), label)
    assert.ok(!/<button[^>]*disabled[^>]*>\s*Approve/.test(markup))
  })

  test('a draft with a missing fact cannot be approved and says why next to the button', () => {
    const markup = renderToStaticMarkup(page(cases['a draft with a missing fact']))
    assert.ok(/<button[^>]*disabled[^>]*>\s*Approve/.test(markup))
    assert.ok(visibleText(markup).all.includes('You cannot approve yet. This draft is missing facts.'))
  })

  test('a draft with a claim and no fact cannot be approved either', () => {
    assert.ok(/<button[^>]*disabled[^>]*>\s*Approve/.test(renderToStaticMarkup(page(cases['a draft with a claim and no fact']))))
  })

  test('once the customer asked for changes there is no button left, only what they wrote', () => {
    const markup = renderToStaticMarkup(page(cases['a draft the customer asked to change']))
    assert.ok(!markup.includes('>Approve<'))
    assert.ok(visibleText(markup).all.includes('Please add our pricing page.'))
  })

  test('the words of the draft sit in an external element', () => {
    const markup = renderToStaticMarkup(page(cases['a clean draft']))
    assert.ok(/data-external="true"[^>]*>Acme Demo helps a team plan a launch week/.test(markup))
  })
})

describe('the fix tickets follow the text rules', () => {
  const ticketPage = (draft, props = {}) => createElement(TicketPage, { draft, busy: false, message: '', onBack: noop, onApprove: noop, onReject: noop, onDone: noop, ...props })

  for (const [name, draft] of Object.entries(demo.ticket_drafts)) {
    test(`the page of a ticket at the step ${name}`, () => {
      const seen = text(ticketPage(draft))
      assert.ok(seen.all.includes('Back to your work'))
      for (const label of ['Page', 'What changes', 'Why', 'Before']) assert.ok(seen.all.includes(label), label)
      assertRules(seen, `ticket ${name}`)
    })
  }

  test('the settings section has the three steps and the download link', () => {
    const markup = renderToStaticMarkup(createElement(Home.Settings, { pluginUrl: demo.plugin_url }))
    const seen = visibleText(markup)
    for (const step of words.PLUGIN_STEPS) assert.ok(seen.all.includes(step), step)
    assert.ok(markup.includes(`href="${demo.plugin_url}"`) && seen.all.includes('Download the plugin'))
    assertRules(seen, 'settings')
    assert.equal(renderToStaticMarkup(createElement(Home.Settings, { pluginUrl: '' })), '')
  })

  test('the lines of the steps when we change the page for the customer', () => {
    const lines = [
      words.stageText({ stage: 'apply', auto: 'queued' }), words.stageText({ stage: 'apply', note: demo.ticket_drafts.plugin_missing.ticket.note }),
      words.stageText({ stage: 'checking', applied_by: 'geora', problem: '' }),
    ]
    assert.ok(lines[0].includes('We are changing your WordPress page') && lines[1].includes('by hand') && lines[2].includes('We changed your page'))
    for (const line of lines) assertRules({ all: line, ours: line }, line)
  })

  test('the code is not drawn until it is asked for, so the list and the page stay plain', () => {
    for (const draft of Object.values(demo.ticket_drafts)) assert.ok(!renderToStaticMarkup(ticketPage(draft)).includes('ld+json'))
    assert.ok(!renderToStaticMarkup(createElement(Home.default, { home: homeOf(demo.mentioned), onOpen: noop })).includes('ld+json'))
  })

  test('a code block is left out of the text rules, and the words around it are still checked', () => {
    const code = '<script type="application/ld+json">{"a": ["b | c / d"]}</script>'
    const around = (before, after) => renderToStaticMarkup(createElement('div', null, createElement('p', null, before), createElement(CodeBlock, { code }), createElement('p', null, after)))
    const clean = visibleText(around('Copy this.', 'Then press the button.'))
    assert.equal(clean.all, 'Copy this. Then press the button.')
    assertRules(clean, 'around a code block')
    assert.throws(() => assertRules(visibleText(around('Copy this (now).', 'Then press.')), 'before'))
    assert.throws(() => assertRules(visibleText(around('Copy this.', 'The cache is warm.')), 'after'))
    assert.throws(() => assertRules(visibleText('<pre><code>a (b)</code></pre>'), 'a block without the mark is checked'))
    assert.throws(() => assertRules(visibleText('<div data-code="true">a (b)</div>'), 'only a code block can be left out'))
  })

  test('a ticket that came back says so in plain words', () => {
    const waiting = demo.waiting.map((item) => (item.ticket ? { ...item, title: `Came back: ${item.title}` } : item))
    const seen = text(createElement(Home.Waiting, { waiting, withUs: [], onOpen: noop }))
    assert.ok(seen.all.includes('Came back:'))
    assertRules(seen, 'came back')
  })

  test('the list shows the four things in the same order for every ticket', () => {
    const seen = text(createElement(Home.Waiting, { waiting: demo.waiting, withUs: demo.with_us, onOpen: noop })).all
    const tickets = demo.waiting.filter((item) => item.ticket).length + demo.with_us.filter((item) => item.ticket).length
    assert.equal(seen.split('What changes').length - 1, tickets)
    assert.ok(seen.indexOf('Page') < seen.indexOf('What changes') && seen.indexOf('What changes') < seen.indexOf('Why') && seen.indexOf('Why') < seen.indexOf('Before'))
    assertRules(text(createElement(Home.Waiting, { waiting: demo.waiting, withUs: demo.with_us, onOpen: noop })), 'ticket list')
  })

  test('the button of a ticket says what the next step is', () => {
    const seen = text(createElement(Home.Waiting, { waiting: demo.waiting, withUs: [], onOpen: noop })).all
    assert.ok(seen.includes('Look and decide') && seen.includes('Show me how') && seen.includes('Read and decide'))
  })

  test('a delivered fix has its before, its after and the day we looked', () => {
    const markup = renderToStaticMarkup(createElement(Home.Delivered, { delivered: demo.delivered }))
    const seen = visibleText(markup)
    assert.equal((markup.match(/class="fix-row"/g) ?? []).length, demo.delivered.fixes.count)
    assert.ok(seen.all.includes('1 fix checked on your website'))
    assert.ok(seen.all.includes('We looked on December 5, 2026.'))
    assert.ok(seen.all.includes('Before') && seen.all.includes('After'))
    assertRules(seen, 'delivered fixes')
  })

  test('only fixes delivered does not say nothing was delivered', () => {
    const seen = text(createElement(Home.Delivered, { delivered: { count: 0, months: [], fixes: demo.delivered.fixes } })).all
    assert.ok(!seen.includes('Nothing has been delivered yet') && seen.includes('Fixes on your website'))
  })

  test('no fixes means no block', () => {
    const seen = text(createElement(Home.Delivered, { delivered: { ...demo.delivered, fixes: { count: 0, items: [] } } })).all
    assert.ok(!seen.includes('Fixes on your website'))
  })

  test('the address of a page is shown without its scheme and the sentences are plain', () => {
    assert.equal(words.addressText('https://www.acme.example/pricing/'), 'acme.example/pricing')
    assert.equal(words.fixesText(2), '2 fixes checked on your website')
    assert.equal(words.beforeText({ summary: 'The page has no description.', checked_at: '2026-12-03T09:30:00+00:00' }), 'The page has no description. We looked on December 3, 2026.')
    for (const stage of ['apply', 'checking']) assertRules({ all: words.stageText({ stage, problem: '' }), ours: words.stageText({ stage, problem: '' }) }, stage)
  })

  test('the backend messages of a ticket', () => {
    for (const line of [
      'We could not find this change.', 'Please approve this change first.', 'We have checked this change several times. Please ask our team to look at it.',
      'We are looking at your page now.', 'We could not see the change on your page yet.',
    ]) assertRules({ all: line, ours: line }, line)
  })
})

describe('the sign in page, the sentences and the error messages follow the text rules', () => {
  test('sign in, set up and not set up', () => {
    for (const login of [null, { configured: true }, { configured: false }]) assertRules(text(createElement(SignIn, { login, notice: '' })), 'sign in')
  })

  test('the refusals of the sign in', () => {
    for (const line of Object.values(words.REFUSALS)) assertRules({ all: line, ours: line }, line)
    assertRules(text(createElement(SignIn, { login: { configured: true }, notice: words.REFUSALS.not_invited })), 'refusal')
  })

  test('the messages of the api client', async () => {
    const real = globalThis.fetch
    const messages = []
    try {
      globalThis.fetch = async () => {
        throw new Error('offline')
      }
      messages.push((await api.customerApi.home(1).catch((error) => error)).message)
      globalThis.fetch = async () => ({ ok: false, status: 500, json: async () => ({}) })
      messages.push((await api.customerApi.home(1).catch((error) => error)).message)
    } finally {
      globalThis.fetch = real
    }
    assert.deepEqual(messages, [api.MESSAGES.OFFLINE, api.MESSAGES.FAILED])
    for (const line of messages) assertRules({ all: line, ours: line }, line)
  })

  test('the backend messages a customer can see', () => {
    for (const line of [
      'This draft is missing facts. Please fill them in below.',
      'Some claims in this draft have no fact behind them yet. Please ask for changes.',
      'We are checking the facts of this draft again. Please come back soon.',
      'You asked for changes. We will bring this draft back to you.',
      'This draft is not waiting for you.',
      'We could not find this draft.',
      'Please say what you want us to change.',
      'Please say why you reject this draft.',
    ]) assertRules({ all: line, ours: line }, line)
  })

  test('a date is written out and an unreadable one is empty', () => {
    assert.equal(words.dateText('2026-12-01T09:00:00+00:00'), 'December 1, 2026')
    assert.equal(words.dateText('nonsense'), '')
  })

  test('the rule check itself would find a broken sentence', () => {
    assert.throws(() => assertRules({ all: 'A (bracket) here', ours: 'A (bracket) here' }, 'x'))
    assert.throws(() => assertRules({ all: 'We guarantee results', ours: 'We guarantee results' }, 'x'))
    assert.throws(() => assertRules({ all: 'The cache is warm', ours: 'The cache is warm' }, 'x'))
  })
})
