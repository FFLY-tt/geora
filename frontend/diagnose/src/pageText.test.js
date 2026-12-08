// Keeps the result page readable for people who are not technical. It renders the real page
// from three saved real results, reads every piece of text a visitor can see, and fails when
// that text breaks the Customer-facing UI rules in CLAUDE.md:
//   - no ( ) [ ] { }, no dashes, no vertical bars, no slash used to separate things
//   - none of our internal words
// It also checks that the text above the Show details button is exactly the allowed text and no more.
// Words that come from other websites (page titles, quotes, addresses) are marked
// data-external in the page. They are checked for the characters, and left out of the word check.
//
// The three results:
//   result_feroot.json                     a company AI never mentions
//   result_close_with_competitors.json     a company that is mentioned, with three competitors entered
//   result_clio_unreadable.json            a website that blocked our visit, so nothing could be read
//   result_freshbooks.json                 a company that is mentioned a lot
import { after, before, describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { startRenderer, visibleText } from './testSupport/pageText.js'

const FORBIDDEN_CHARACTERS = /[()[\]{}|—–−]/
const FORBIDDEN_SEPARATORS = /\s-\s|--|\s\/\s/
const INTERNAL_WORDS =
  /\b(reliance|presence|gap|coverage|citations?|unknown|layers?|method|versions?|cache|cached|engine|judg(?:e)?ments?|beta|confidence interval|wilson)\b/i

const fixture = (name) => JSON.parse(readFileSync(new URL(`./fixtures/${name}`, import.meta.url), 'utf8'))
const RESULTS = {
  'Feroot, never mentioned': fixture('result_feroot.json'),
  'Close, with competitors': fixture('result_close_with_competitors.json'),
  'FreshBooks, mostly mentioned': fixture('result_freshbooks.json'),
  'Clio, website could not be read': fixture('result_clio_unreadable.json'),
}

let renderer
let ResultPage
let Hero
let SearchForm
let EmailGate
let DiagnosisProgress
let ReviewWait

before(async () => {
  renderer = await startRenderer()
  ;[ResultPage, Hero, SearchForm, EmailGate, DiagnosisProgress, ReviewWait] = (
    await Promise.all(
      ['ResultPage', 'Hero', 'SearchForm', 'EmailGate', 'DiagnosisProgress', 'ReviewWait'].map((name) => renderer.load(`/src/components/${name}.jsx`)),
    )
  ).map((module) => module.default)
})

after(async () => {
  await renderer.close()
})

function page(result, props = {}) {
  return renderToStaticMarkup(createElement(ResultPage, { result, unlocked: true, onUnlock: () => {}, ...props }))
}

function assertClean(text, label) {
  const bad = text.match(FORBIDDEN_CHARACTERS)
  assert.equal(bad, null, `${label}: forbidden character ${bad && JSON.stringify(bad[0])} near "${bad && text.slice(Math.max(0, bad.index - 40), bad.index + 40)}"`)
  const separator = text.match(FORBIDDEN_SEPARATORS)
  assert.equal(separator, null, `${label}: separator ${separator && JSON.stringify(separator[0])} near "${separator && text.slice(Math.max(0, separator.index - 40), separator.index + 40)}"`)
}

function assertNoInternalWords(text, label) {
  const word = text.match(INTERNAL_WORDS)
  assert.equal(word, null, `${label}: internal word "${word && word[0]}" near "${word && text.slice(Math.max(0, word.index - 50), word.index + 50)}"`)
}

describe('every piece of text on the result page follows the rules', () => {
  for (const [name, result] of Object.entries(RESULTS)) {
    // closed: what a visitor sees first. open and unlocked: everything behind "Show details", every row expanded.
    // open and locked: the same page behind the email box.
    const states = {
      'details closed': {},
      'details open and every row expanded': { detailsOpen: true, startOpen: true },
      'details open, locked, rows expanded': { detailsOpen: true, startOpen: true, unlocked: false },
    }
    for (const [state, props] of Object.entries(states)) {
      test(`${name}, ${state}`, () => {
        const { all, ours } = visibleText(page(result, props))
        assert.ok(all.length > 100, 'the page has text')
        assertClean(all, `${name}, ${state}`)
        assertNoInternalWords(ours, `${name}, ${state}`)
      })
    }
  }

  test('the banner, the form and the email box', () => {
    for (const element of [createElement(Hero), createElement(SearchForm, { onSubmit: () => {}, loading: false }), createElement(EmailGate, { onUnlock: () => {} })]) {
      const { all, ours } = visibleText(renderToStaticMarkup(element))
      assertClean(all, 'form')
      assertNoInternalWords(ours, 'form')
    }
  })

  test('the competitor box asks for names only', () => {
    const { all } = visibleText(renderToStaticMarkup(createElement(SearchForm, { onSubmit: () => {}, loading: false })))
    assert.ok(all.includes('Competitors, optional'))
    assert.ok(all.includes('e.g. HubSpot, Pipedrive'))
    assert.ok(all.includes('Up to 5 names, separated by commas.'))
    assert.ok(!all.includes('domain.com'))
  })
})

describe('a check that waits for the questions of a new kind of product', () => {
  test('the notice says what happens next and follows the rules', () => {
    const { all, ours } = visibleText(renderToStaticMarkup(createElement(ReviewWait, { onLeaveEmail: async () => {} })))
    assert.ok(
      all.includes('We are preparing questions for your kind of product. Leave your email and we will send your result within 2 working days.'),
    )
    assert.ok(all.includes('Send me the result'))
    assertClean(all, 'review wait')
    assertNoInternalWords(ours, 'review wait')
  })

  test('the words around the email box follow the rules', async () => {
    const text = await renderer.load('/src/utils/progressText.js')
    for (const line of [text.REVIEW_WAIT_TEXT, text.REVIEW_EMAIL_LABEL, text.REVIEW_EMAIL_BUTTON, text.REVIEW_EMAIL_INVALID, text.REVIEW_EMAIL_THANKS]) {
      assertClean(line, line)
      assertNoInternalWords(line, line)
    }
  })

  test('the messages of the email request follow the rules', async () => {
    const { notifyWhenReady } = await renderer.load('/src/api.js')
    const real = globalThis.fetch
    const realError = console.error
    console.error = () => {}
    const messages = []
    try {
      globalThis.fetch = async () => {
        throw new Error('offline')
      }
      messages.push((await notifyWhenReady('abc', 'a@b.co').catch((error) => error)).message)
      globalThis.fetch = async () => ({ ok: false, status: 500, text: async () => 'server error' })
      messages.push((await notifyWhenReady('abc', 'a@b.co').catch((error) => error)).message)
      globalThis.fetch = async (url, options) => {
        assert.equal(url, '/api/diagnoses/abc/notify')
        assert.deepEqual(JSON.parse(options.body), { email: 'a@b.co' })
        return { ok: true, status: 200, json: async () => ({ status: 'ok' }) }
      }
      assert.deepEqual(await notifyWhenReady('abc', 'a@b.co'), { status: 'ok' })
    } finally {
      globalThis.fetch = real
      console.error = realError
    }
    assert.equal(messages.length, 2)
    for (const message of messages) {
      assertClean(message, 'notify message')
      assertNoInternalWords(message, 'notify message')
    }
  })
})

describe('error and empty messages follow the rules too', () => {
  test('messages from the diagnose request', async () => {
    const { startDiagnosis, fetchDiagnosis } = await renderer.load('/src/api.js')
    const real = globalThis.fetch
    const realError = console.error
    console.error = () => {}
    const messages = []
    const message = async (call) => (await call().catch((error) => error)).message
    try {
      globalThis.fetch = async () => {
        throw new Error('offline')
      }
      messages.push(await message(() => startDiagnosis('A', 'a.com')))
      messages.push(await message(() => fetchDiagnosis('abc')))
      globalThis.fetch = async () => ({ ok: false, status: 500, text: async () => 'server error' })
      messages.push(await message(() => startDiagnosis('A', 'a.com')))
      messages.push(await message(() => fetchDiagnosis('abc')))
      globalThis.fetch = async () => ({ ok: false, status: 422, text: async () => JSON.stringify({ detail: 'Add at most 5 competitors.' }) })
      messages.push(await message(() => startDiagnosis('A', 'a.com', 'a, b, c, d, e, f')))
      for (const [status, detail] of [
        [429, "We have reached today's limit for free checks. Please try again tomorrow."],
        [429, 'You have used your free checks for today. Please try again tomorrow.'],
        [403, 'Please confirm that you are a person, then try again.'],
        [503, 'We could not check this just now. Please try again in a minute.'],
      ]) {
        globalThis.fetch = async () => ({ ok: false, status, text: async () => JSON.stringify({ detail }) })
        messages.push(await message(() => startDiagnosis('A', 'a.com', '', 'token')))
      }
      globalThis.fetch = async () => ({ ok: false, status: 404, text: async () => '{}' })
      messages.push(await message(() => fetchDiagnosis('abc')))
    } finally {
      globalThis.fetch = real
      console.error = realError
    }
    assert.equal(messages.length, 10)
    for (const text of messages) {
      assert.ok(text && text.length > 10, 'a message was produced')
      assertClean(text, 'api message')
      assertNoInternalWords(text, 'api message')
    }
  })

  test('the progress line, the bar and the failure texts', async () => {
    const { WAITING_TEXT, LOST_TOUCH, RETRY_LABEL } = await renderer.load('/src/utils/progressText.js')
    const lines = [
      WAITING_TEXT,
      'Asking AI the questions your customers ask',
      'Reading the pages AI used',
      'Checking your website',
      'Putting your results together',
      'Your results are ready',
      LOST_TOUCH,
      'AI search tools did not answer enough of our questions this time. Please try again in a few minutes.',
      'One of the services we rely on is not available right now. Please try again later.',
    ]
    for (const line of lines) {
      for (const percent of [0, 37, 99, 100]) {
        const markup = renderToStaticMarkup(createElement(DiagnosisProgress, { text: line, percent }))
        const { all } = visibleText(markup)
        assertClean(all, `progress "${line}" at ${percent}`)
        assertNoInternalWords(all, `progress "${line}" at ${percent}`)
        assert.ok(all.includes(`${percent}%`))
      }
    }
    assertClean(RETRY_LABEL, 'retry label')
    const failed = renderToStaticMarkup(createElement(DiagnosisProgress, { text: LOST_TOUCH, percent: 37, failed: true }))
    assert.match(failed, /progress-failed/)
  })

  test('the bar tells a screen reader how far along it is', () => {
    const markup = renderToStaticMarkup(createElement(DiagnosisProgress, { text: 'Checking your website', percent: 37 }))
    assert.match(markup, /role="progressbar"/)
    assert.match(markup, /aria-valuenow="37"/)
    assert.match(markup, /aria-valuemin="0"/)
    assert.match(markup, /aria-valuemax="100"/)
    assert.match(markup, /style="width:37%"/)
  })

  test('the bar stops its animation when the visitor asks for less motion', () => {
    const page = readFileSync(new URL('../index.html', import.meta.url), 'utf8')
    assert.match(page, /prefers-reduced-motion: reduce\)\s*\{\s*\.progress-fill\s*\{\s*transition: none/)
  })

  test('messages written in the form and the email box', async () => {
    const sources = ['components/SearchForm.jsx', 'components/EmailGate.jsx']
    for (const file of sources) {
      const code = readFileSync(new URL(`./${file}`, import.meta.url), 'utf8')
      for (const match of code.matchAll(/set(?:Error)\(\s*[`'"]([^`'"]+)[`'"]/g)) {
        const message = match[1].replace(/\$\{[^}]*\}/g, '5')
        assertClean(message, `${file} message`)
        assertNoInternalWords(message, `${file} message`)
      }
    }
  })
})

// Everything on the closed page, written out from the saved numbers and nothing else: the text above the "Show details" button,
// the button, and the contact button under it. The page may show exactly this text and no more.
function expectedAboveTheButton(result) {
  const parts = []
  if (result.answer_engine === 'vertex_gemini') parts.push('Answers from Google Gemini')
  const fresh = `You can run a fresh check on ${new Date(result.fresh_until).toLocaleDateString('en-US', { month: 'long', day: 'numeric' })}.`
  const citation = result.dimensions.find((dim) => dim.dimension === 'citation_visibility')
  if (citation.score === -1) {
    parts.push('Not enough data', citation.details.plain_finding.what_we_found, fresh)
  } else {
    const details = citation.details
    parts.push(`AI mentioned you in ${details.mentions} of ${details.total} answers.`)
    const range = result.normal_range
    parts.push(`Normal range: ${range.low} to ${range.high} of ${range.total}.`)
    parts.push('AI answers change from day to day. This is one check on one day. Weekly tracking checks again every week, so you see the real trend.')
    parts.push(fresh)
  }
  for (const entry of result.competitor_comparison?.entries ?? []) parts.push(entry.name, `${entry.mentions} of ${entry.total}`)

  // Other kinds of page need an opened page. Your own website always has its row, last: "N of N", or just "0".
  if (result.source_bars) {
    const rows = result.source_bars.rows.filter((row) => row.key !== 'own_site' && row.pages > 0).sort((a, b) => b.pages - a.pages)
    parts.push('Where AI looked for answers')
    for (const row of rows) parts.push(row.name, `${row.mention_pages} of ${row.pages}`)
    const own = result.source_bars.rows.find((row) => row.key === 'own_site' && row.pages > 0)
    parts.push('Your own website', own ? `${own.pages} of ${own.pages}` : '0')
  }

  const items = (result.site_readiness?.items ?? []).filter((item) => item.score !== null)
  if (items.length > 0) {
    parts.push('Is your website ready for AI?', `${result.site_readiness.total} out of 100`)
    for (const item of items) parts.push(item.name, String(item.score), item.level)
  }
  if (result.first_steps?.length) parts.push('What we would do first', ...result.first_steps, 'Nothing goes live without your approval.')
  parts.push('Show details')
  // The contact button closes the page, under the button that opens the details.
  if (result.contact_url) parts.push('Talk to us about weekly tracking')
  return parts.join(' ')
}

describe('what the page says above the Show details button', () => {
  for (const [name, result] of Object.entries(RESULTS)) {
    test(`${name}: only the allowed text`, () => {
      const { all } = visibleText(page(result, { unlocked: false }))
      assert.equal(all, expectedAboveTheButton(result))
    })
  }

  test('the old sentence about the true rate and any count per tier are gone', () => {
    for (const [name, result] of Object.entries(RESULTS)) {
      const { all } = visibleText(page(result, { detailsOpen: true, startOpen: true }))
      assert.doesNotMatch(all, /true rate/i, name)
      assert.doesNotMatch(all, /likely between/i, name)
      assert.doesNotMatch(all, /24 hours/i, name)
      assert.doesNotMatch(all, /\btiers?\b/i, name)
      assert.doesNotMatch(all, /group \d|tier \d/i, name)
    }
  })

  test('the new lines are there, in order, under the headline', () => {
    const { all } = visibleText(page(RESULTS['Close, with competitors'], { unlocked: false }))
    const headline = all.indexOf('AI mentioned you in 5 of 15 answers.')
    const range = all.indexOf('Normal range: 3 to 8 of 15.')
    const snapshot = all.indexOf('AI answers change from day to day. This is one check on one day. Weekly tracking checks again every week, so you see the real trend.')
    const fresh = all.indexOf(`You can run a fresh check on ${new Date('2026-10-26T03:03:47.665225+00:00').toLocaleDateString('en-US', { month: 'long', day: 'numeric' })}.`)
    assert.ok(headline >= 0 && headline < range && range < snapshot && snapshot < fresh, all.slice(0, 300))
  })

  test('a result that says no date shows no date line and a result with no range shows no range line', () => {
    const noDate = visibleText(page({ ...RESULTS['Close, with competitors'], fresh_until: null }, { unlocked: false })).all
    assert.doesNotMatch(noDate, /fresh check/)
    const noRange = visibleText(page({ ...RESULTS['Close, with competitors'], normal_range: null }, { unlocked: false })).all
    assert.doesNotMatch(noRange, /Normal range/)
    assert.match(noRange, /AI answers change from day to day\./)
  })

  test('the page says which AI answered, and says nothing when it is not known', () => {
    const gemini = { ...RESULTS['Feroot, never mentioned'], answer_engine: 'vertex_gemini' }
    const text = visibleText(page(gemini, { unlocked: false })).all
    assert.equal(text, expectedAboveTheButton(gemini))
    assert.ok(text.includes('Answers from Google Gemini'))
    const other = visibleText(page({ ...gemini, answer_engine: 'something_new' }, { unlocked: false })).all
    assert.ok(!other.includes('Answers from'))
  })

  test('the first page says what is measured and how long it takes', () => {
    const { all } = visibleText(renderToStaticMarkup(createElement(Hero)))
    assert.ok(all.includes('Are customers finding you in AI search, or your competitors?'))
    assert.ok(all.includes('See how often AI recommends you and which pages it trusts. Takes about 3 minutes.'))
    assert.ok(!/ChatGPT|60 seconds|Share of Voice/.test(all))
  })

  test('no explanation, no legend, no conclusion box, no note about pages we could not open', () => {
    for (const name of ['Feroot, never mentioned', 'Close, with competitors', 'FreshBooks, mostly mentioned']) {
      const { all } = visibleText(page(RESULTS[name]))
      for (const unwanted of [/could not/i, /did not check/i, /We asked AI/, /pages? mentions? you/, /missing most/i, /Start by fixing/, /in good shape/, /Keep it that way/]) {
        assert.doesNotMatch(all, unwanted, `${name}: ${unwanted}`)
      }
    }
  })

  test('Feroot: a kind with no opened page has no row, and so does a check with no result', () => {
    const feroot = visibleText(page(RESULTS['Feroot, never mentioned'])).all
    assert.ok(feroot.includes('Best tools lists 1 of 27'))
    assert.ok(feroot.includes('Guides and articles 0 of 14'))
    assert.ok(!feroot.includes('Review sites and news'), 'all its pages could not be opened')
    const freshbooks = visibleText(page(RESULTS['FreshBooks, mostly mentioned'])).all
    assert.ok(!freshbooks.includes('Guides and articles'), 'none of its pages were checked')
    assert.ok(!freshbooks.includes('Up to date'), 'that check has no result')
    assert.ok(freshbooks.includes('56 out of 100'), 'the total uses the checks that have a result')
  })

  test('your own website is all blue and reads as all of its pages when AI used it', () => {
    const markup = page(RESULTS['Close, with competitors'])
    assert.ok(visibleText(markup).all.includes('Your own website 2 of 2'))
    assert.ok(visibleText(page(RESULTS['FreshBooks, mostly mentioned'])).all.includes('Your own website 3 of 3'))
  })

  test('your own website still has its row, with an empty bar and just 0, when AI never used it', () => {
    const markup = page(RESULTS['Feroot, never mentioned'])
    assert.ok(visibleText(markup).all.includes('Where AI looked for answers Best tools lists 1 of 27 Guides and articles 0 of 14 Your own website 0 Is your website'))
    assert.match(markup, /Your own website<\/span><span class="bar-track bar-track-full"><\/span><span class="bar-number">0</)
  })

  test('your own website is always the last row of the bars', () => {
    for (const name of ['Feroot, never mentioned', 'Close, with competitors', 'FreshBooks, mostly mentioned']) {
      const markup = page(RESULTS[name])
      const names = [...markup.matchAll(/<span class="bar-name">([^<]*)<\/span>/g)].map((m) => m[1])
      const own = names.indexOf('Your own website')
      assert.ok(own >= 0)
      assert.ok(own < names.indexOf('Answers customer questions'))
      // the last name of the first group is your own website: the next name belongs to the readiness bars
      assert.equal(names[own + 1], 'Answers customer questions', name)
    }
  })

  test('with no opened page in any other kind the block has only your own website', () => {
    const result = structuredClone(RESULTS['Feroot, never mentioned'])
    for (const row of result.source_bars.rows) row.pages = 0
    const { all } = visibleText(page(result))
    assert.ok(all.includes('Where AI looked for answers Your own website 0 Is your website'))
  })

  test('with no source bars at all (AI used no sources) there is no block', () => {
    const result = structuredClone(RESULTS['Feroot, never mentioned'])
    result.source_bars = null
    assert.ok(!visibleText(page(result)).all.includes('Where AI looked for answers'))
  })

  test('no score for any check means no "Is your website ready for AI?" block', () => {
    const result = structuredClone(RESULTS['Feroot, never mentioned'])
    for (const item of result.site_readiness.items) item.score = null
    result.site_readiness.total = null
    assert.ok(!visibleText(page(result)).all.includes('Is your website ready for AI?'))
  })

  test('the competitor list is most mentions first, with your own line bold', () => {
    const result = RESULTS['Close, with competitors']
    const markup = page(result)
    const counts = result.competitor_comparison.entries.map((entry) => entry.mentions)
    assert.deepEqual(counts, [...counts].sort((a, b) => b - a), 'sent most mentions first')
    assert.match(markup, /class="competitor-you"><span class="competitor-name"[^>]*>Close</)
    assert.ok(!visibleText(page(RESULTS['Feroot, never mentioned'])).all.includes('HubSpot'), 'no competitors entered, no list')
  })

  test('the bars are plain HTML, not a chart', () => {
    const markup = page(RESULTS['Close, with competitors'])
    assert.ok(!markup.includes('<canvas'))
    assert.ok(markup.includes('class="bar-row"'))
  })

  test('the details stay behind the button until it is pressed, and behind the email box until it is entered', () => {
    const closed = page(RESULTS['Feroot, never mentioned'])
    assert.ok(!closed.includes('layer-table'))
    const locked = page(RESULTS['Feroot, never mentioned'], { detailsOpen: true, unlocked: false })
    assert.ok(locked.includes('email-gate'))
    const open = page(RESULTS['Feroot, never mentioned'], { detailsOpen: true, unlocked: true })
    assert.ok(open.includes('layer-table'))
  })

  test('the same result renders to the same page every time', () => {
    for (const result of Object.values(RESULTS)) {
      assert.equal(page(result, { detailsOpen: true, startOpen: true }), page(structuredClone(result), { detailsOpen: true, startOpen: true }))
    }
  })
})

describe('the new blocks of the result page: the first steps, the contact button and the share link texts', () => {
  const PROMISE_LIST = JSON.parse(readFileSync(new URL('../../../backend/shared/promise_phrases.json', import.meta.url), 'utf8'))
  const PROMISES = new RegExp(`\\b(${PROMISE_LIST.ui.join('|')})\\b`, 'i')

  test('every sentence of the page and the share link follows the rules and promises nothing', async () => {
    const words = await renderer.load('/src/utils/resultPage.js')
    for (const key of ['SNAPSHOT_TEXT', 'FIRST_STEPS_TITLE', 'FIRST_STEPS_PROMISE', 'CONTACT_BUTTON_TEXT', 'PREPARED_FOR', 'REPORT_EXPIRED_TEXT', 'REPORT_PREPARING_TEXT', 'REPORT_LOST_TEXT']) {
      assertClean(words[key], key)
      assertNoInternalWords(words[key], key)
      assert.doesNotMatch(words[key], PROMISES, key)
    }
  })

  test('the steps and the button are on the page when the result has them, and each step is marked as text with outside names', () => {
    const result = RESULTS['Close, with competitors']
    assert.equal(result.first_steps.length, 3)
    const markup = page(result)
    for (const step of result.first_steps) assert.match(markup, new RegExp(`<span data-external="true">${step.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}</span>`))
    assert.match(markup, /<a class="btn-mechanical" href="mailto:team@geora\.example">Talk to us about weekly tracking<\/a>/)
  })

  test('no steps and no contact address leave no block and no button, and one step is still shown', () => {
    const base = RESULTS['Close, with competitors']
    const bare = visibleText(page({ ...base, first_steps: [], contact_url: '' })).all
    assert.doesNotMatch(bare, /What we would do first|Nothing goes live|Talk to us/)
    const old = visibleText(page({ ...base, first_steps: undefined, contact_url: undefined })).all
    assert.doesNotMatch(old, /What we would do first|Talk to us/)
    const one = visibleText(page({ ...base, first_steps: [base.first_steps[0]] })).all
    assert.match(one, /What we would do first/)
    assert.match(one, /Nothing goes live without your approval\./)
  })

  test('a contact address that is not a web or mail address makes no button', () => {
    const markup = page({ ...RESULTS['Close, with competitors'], contact_url: 'javascript:alert(1)' })
    assert.doesNotMatch(markup, /Talk to us/)
  })

  test('the first steps come under the bars and above the details button, and the contact button comes last', () => {
    const { all } = visibleText(page(RESULTS['Close, with competitors']))
    const bars = all.indexOf('Is your website ready for AI?')
    const steps = all.indexOf('What we would do first')
    const toggle = all.indexOf('Show details')
    const contact = all.indexOf('Talk to us about weekly tracking')
    assert.ok(bars >= 0 && bars < steps && steps < toggle && toggle < contact, all)
  })
})
