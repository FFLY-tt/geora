// Opens the page of a share link in a real DOM (jsdom, with testing-library): the real App, the real api file. Only the network is replaced.
// The link is the address of the free page with a token added, so the same page and the same components answer both.
import { after, afterEach, before, beforeEach, describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createElement } from 'react'
import { JSDOM } from 'jsdom'
import { startRenderer } from '../testSupport/pageText.js'

const result = JSON.parse(readFileSync(new URL('../fixtures/result_close_with_competitors.json', import.meta.url), 'utf8'))
const ID = '0b0f3f5e-6f1c-4d3a-8f55-1d2c9a4e7b10'
const TOKEN = 'k3Zq9wXn2Vb7LmP4tR8yUc1HdFa6JsEoGi5NxQe0TuA'
const CONTACT = 'mailto:team@geora.example'

let App
let renderer
let dom
let testing
let calls
let answer

function installBrowser() {
  dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/' })
  for (const name of ['window', 'document', 'navigator', 'HTMLElement', 'Node', 'MutationObserver', 'getComputedStyle']) {
    Object.defineProperty(globalThis, name, { value: dom.window[name], configurable: true, writable: true })
  }
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
}

before(async () => {
  installBrowser()
  testing = await import('@testing-library/react')
  renderer = await startRenderer()
  App = (await renderer.load('/src/App.jsx')).default
})

after(async () => {
  await renderer.close()
  dom.window.close()
})

beforeEach(() => {
  calls = []
  answer = { status: 'ready', company_name: 'Acme Demo', contact_url: CONTACT, result }
  globalThis.fetch = async (url) => {
    calls.push(String(url))
    if (answer instanceof Error) throw answer
    return { ok: true, status: 200, json: async () => answer, text: async () => '' }
  }
})

afterEach(() => {
  testing.cleanup()
  dom.window.history.pushState({}, '', '/')
})

const openLink = () => dom.window.history.pushState({}, '', `/?d=${ID}&t=${TOKEN}`)
const text = () => document.body.textContent.replace(/\s+/g, ' ')

describe('the page of a share link', () => {
  test('shows the same result page with who it is for, the first steps and the contact button, and no email box and no form', async () => {
    openLink()
    testing.render(createElement(App))
    await testing.screen.findByText('Acme Demo')
    assert.deepEqual(calls, [`/api/reports/${TOKEN}?d=${ID}`])
    assert.match(text(), /Prepared for Acme Demo/)
    assert.match(text(), /AI mentioned you in 5 of 15 answers\./)
    assert.match(text(), /What we would do first/)
    assert.match(text(), /Nothing goes live without your approval\./)
    assert.match(text(), /AI answers change from day to day\. This is one check on one day\./)
    const link = testing.screen.getByText('Talk to us about weekly tracking')
    assert.equal(link.getAttribute('href'), CONTACT)
    // No search form, no banner of the free page.
    assert.equal(document.querySelector('input'), null)
    assert.doesNotMatch(text(), /Enter your email/)
  })

  test('the details are open to read without an email', async () => {
    openLink()
    testing.render(createElement(App))
    await testing.screen.findByText('Acme Demo')
    testing.fireEvent.click(testing.screen.getByText('Show details'))
    assert.equal(document.querySelector('.email-gate'), null)
    assert.doesNotMatch(text(), /Enter your email/)
  })

  test('a link that ended says so in the words of the owner and offers the contact button, and shows no result', async () => {
    answer = { status: 'expired', contact_url: CONTACT }
    openLink()
    testing.render(createElement(App))
    await testing.screen.findByText('This report has expired. Contact us for a fresh one.')
    assert.equal(testing.screen.getByText('Talk to us about weekly tracking').getAttribute('href'), CONTACT)
    assert.doesNotMatch(text(), /AI mentioned you/)
    assert.doesNotMatch(text(), /Prepared for/)
  })

  test('a report that is not ready says it is being made and shows no numbers', async () => {
    answer = { status: 'preparing', company_name: 'Acme Demo', contact_url: CONTACT }
    openLink()
    testing.render(createElement(App))
    await testing.screen.findByText('We are still getting this report ready. Please check again in a minute.')
    assert.match(text(), /Prepared for Acme Demo/)
    assert.doesNotMatch(text(), /AI mentioned you/)
  })

  test('with no contact address there is no button', async () => {
    answer = { status: 'expired', contact_url: '' }
    openLink()
    testing.render(createElement(App))
    await testing.screen.findByText('This report has expired. Contact us for a fresh one.')
    assert.equal(document.querySelector('a'), null)
  })

  test('a lost connection says so in plain words', async () => {
    answer = new Error('offline')
    const real = console.error
    console.error = () => {}
    try {
      openLink()
      testing.render(createElement(App))
      await testing.screen.findByText('We could not load this report. Please try again in a minute.')
    } finally {
      console.error = real
    }
  })

  test('an address with a token and no check id is the free page, and the report is not asked for', async () => {
    dom.window.history.pushState({}, '', `/?t=${TOKEN}`)
    testing.render(createElement(App))
    await testing.screen.findByText('Are customers finding you in AI search, or your competitors?')
    assert.deepEqual(calls, [])
  })
})
