// Presses the buttons of the customer's draft page in a real DOM (jsdom, with testing-library) and checks the request each press sends.
// The page is the real CustomerApp with its real api file. Only the network is replaced, by a list of the requests that were made.
import { after, afterEach, before, beforeEach, describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createElement } from 'react'
import { JSDOM } from 'jsdom'
import { startRenderer } from '../testSupport/pageText.js'

const demo = JSON.parse(readFileSync(new URL('../fixtures/customer_demo.json', import.meta.url), 'utf8'))
const WORKSPACE = 7
const home = { company: demo.company, this_week: demo.mentioned, waiting: demo.waiting, with_us: demo.with_us, delivered: demo.delivered }
const needy = { ...demo.draft, facts_needed: ['number of customers', 'SOC 2 status'], facts_given: {}, can_decide: false, blocked_reason: 'This draft is missing facts. Please fill them in below.', can_add_facts: true }

let CustomerApp
let renderer
let requests
let drafts
let dom
let testing
let user

// A browser for the test. It must exist before testing-library and react-dom are loaded.
function installBrowser() {
  dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/workspace#draft=t1' })
  for (const name of ['window', 'document', 'navigator', 'HTMLElement', 'Node', 'MutationObserver', 'getComputedStyle']) {
    Object.defineProperty(globalThis, name, { value: dom.window[name], configurable: true, writable: true })
  }
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
}

before(async () => {
  installBrowser()
  testing = await import('@testing-library/react')
  const { default: userEvent } = await import('@testing-library/user-event')
  user = userEvent.setup()
  renderer = await startRenderer()
  CustomerApp = (await renderer.load('/src/customer/CustomerApp.jsx')).default
})

after(async () => {
  await renderer.close()
  dom.window.close()
})

beforeEach(() => {
  requests = []
  drafts = { t1: { ...demo.draft } }
  dom.window.location.hash = '#draft=t1'
  globalThis.fetch = async (url, options = {}) => {
    const method = options.method ?? 'GET'
    const path = String(url)
    const body = options.body ? JSON.parse(options.body) : null
    if (method !== 'GET') requests.push({ method, path, body })
    const answer = (data, status = 200) => ({ ok: status < 400, status, json: async () => data })
    if (path.endsWith('/api/auth/status')) return answer({ configured: true, signed_in: true })
    if (path.endsWith('/api/me')) return answer({ email: 'ana@acme.example', is_owner: false, workspaces: [{ id: WORKSPACE, name: 'Acme Demo', domain: 'acme.example' }] })
    if (path.endsWith('/home')) return answer(home)
    const marked = path.match(/\/tickets\/([^/]+)\/done$/)
    if (marked && method === 'POST') return answer({ ...drafts[marked[1]], status: 'executed', ticket: { ...drafts[marked[1]].ticket, stage: 'checking' } })
    const match = path.match(/\/drafts\/([^/]+)(?:\/(approve|reject|changes|facts))?$/)
    if (match && method === 'GET') return answer(drafts[match[1]])
    if (match) return answer({ ...drafts[match[1]], echoed: match[2] })
    return answer({ detail: 'not found' }, 404)
  }
})

afterEach(() => testing.cleanup())

async function open() {
  testing.render(createElement(CustomerApp))
  await testing.screen.findByText('How Acme Demo plans a launch week')
  return testing.screen
}

describe('the buttons of the draft page send the right request', () => {
  test('Approve sends the version the customer looked at', async () => {
    const screen = await open()
    await user.click(screen.getByRole('button', { name: 'Approve' }))
    await testing.waitFor(() => assert.equal(requests.length, 1))
    assert.deepEqual(requests, [{ method: 'POST', path: `/api/workspaces/${WORKSPACE}/drafts/t1/approve`, body: { version: 2 } }])
  })

  test('Approve does nothing while the draft cannot be approved', async () => {
    drafts.t1 = { ...demo.draft, can_decide: false, blocked_reason: 'Please come back soon.' }
    const screen = await open()
    const button = screen.getByRole('button', { name: 'Approve' })
    assert.equal(button.disabled, true)
    await user.click(button)
    assert.deepEqual(requests, [])
    assert.ok(screen.getByText(/You cannot approve yet\. Please come back soon\./))
  })

  test('Request changes asks for the words, then sends them with the version', async () => {
    const screen = await open()
    await user.click(screen.getByRole('button', { name: 'Request changes' }))
    assert.deepEqual(requests, [], 'opening the form must send nothing')
    await user.type(screen.getByRole('textbox'), '  Please add our pricing page.  ')
    await user.click(screen.getByRole('button', { name: 'Send my request' }))
    await testing.waitFor(() => assert.equal(requests.length, 1))
    assert.deepEqual(requests, [{ method: 'POST', path: `/api/workspaces/${WORKSPACE}/drafts/t1/changes`, body: { version: 2, reason: 'Please add our pricing page.' } }])
  })

  test('Request changes cannot be sent when the reason is empty', async () => {
    const screen = await open()
    await user.click(screen.getByRole('button', { name: 'Request changes' }))
    await user.type(screen.getByRole('textbox'), '   ')
    const send = screen.getByRole('button', { name: 'Send my request' })
    assert.equal(send.disabled, true)
    await user.click(send)
    assert.deepEqual(requests, [])
  })

  test('Reject sends the reason and the version', async () => {
    const screen = await open()
    await user.click(screen.getByRole('button', { name: 'Reject' }))
    await user.type(screen.getByRole('textbox'), 'Not our voice.')
    await user.click(screen.getByRole('button', { name: 'Reject this draft' }))
    await testing.waitFor(() => assert.equal(requests.length, 1))
    assert.deepEqual(requests, [{ method: 'POST', path: `/api/workspaces/${WORKSPACE}/drafts/t1/reject`, body: { version: 2, reason: 'Not our voice.' } }])
  })

  test('a fact we still need is sent with the words of the need, the answer and the version', async () => {
    drafts.t1 = needy
    const screen = await open()
    assert.ok(screen.getByText('Facts we still need'))
    const boxes = screen.getAllByRole('textbox')
    assert.equal(boxes.length, 2, 'one box for each fact')
    await user.type(boxes[1], ' Type 2 is done. ')
    await user.click(screen.getAllByRole('button', { name: 'Save this fact' })[1])
    await testing.waitFor(() => assert.equal(requests.length, 1))
    assert.deepEqual(requests, [{ method: 'POST', path: `/api/workspaces/${WORKSPACE}/drafts/t1/facts`, body: { version: 2, need: 'SOC 2 status', value: 'Type 2 is done.' } }])
  })

  test('a fact the customer already gave is shown as given and has no box', async () => {
    drafts.t1 = { ...needy, facts_given: { 'number of customers': 'About 40.' } }
    const screen = await open()
    assert.equal(screen.getAllByRole('textbox').length, 1)
    assert.ok(screen.getByText(/You told us:/))
  })

  test('the save button of a fact stays off until something is written', async () => {
    drafts.t1 = needy
    const screen = await open()
    const buttons = screen.getAllByRole('button', { name: 'Save this fact' })
    assert.ok(buttons.every((button) => button.disabled))
    await user.click(buttons[0])
    assert.deepEqual(requests, [])
  })

  test('an error of the server is shown and nothing else is sent', async () => {
    const screen = await open()
    const real = globalThis.fetch
    globalThis.fetch = async (url, options = {}) =>
      options.method === 'POST' ? { ok: false, status: 409, json: async () => ({ detail: 'Someone saved a newer copy of this draft. Please reload the page and look again.' }) } : real(url, options)
    await user.click(screen.getByRole('button', { name: 'Approve' }))
    assert.ok(await screen.findByText(/Someone saved a newer copy/))
  })
})

describe('the buttons of the fix ticket page', () => {
  const CODE_TEXT = 'application/ld+json'

  async function openTicket(which, title) {
    drafts.t1 = { ...demo.ticket_drafts[which], id: 't1' }
    testing.render(createElement(CustomerApp))
    await testing.screen.findByText(title)
    return testing.screen
  }
  const copied = []
  beforeEach(() => {
    copied.length = 0
    Object.defineProperty(dom.window.navigator, 'clipboard', { value: { writeText: async (text) => void copied.push(text) }, configurable: true })
  })

  test('the code is not on the page until the customer asks for it, and it can be hidden again', async () => {
    const screen = await openTicket('decide', 'Tell AI tools who your company is')
    assert.ok(!dom.window.document.body.textContent.includes(CODE_TEXT))
    await user.click(screen.getByRole('button', { name: 'Show the code' }))
    assert.ok(dom.window.document.body.textContent.includes(CODE_TEXT))
    await user.click(screen.getByRole('button', { name: 'Hide the code' }))
    assert.ok(!dom.window.document.body.textContent.includes(CODE_TEXT))
  })

  test('the page shows Page, What changes, Why and Before', async () => {
    const screen = await openTicket('decide', 'Tell AI tools who your company is')
    for (const label of ['Page', 'What changes', 'Why', 'Before']) assert.ok(screen.getByText(label), label)
  })

  test('a fix ticket has Approve and Reject, and no Request changes', async () => {
    const screen = await openTicket('decide', 'Tell AI tools who your company is')
    assert.ok(screen.getByRole('button', { name: 'Approve' }) && screen.getByRole('button', { name: 'Reject' }))
    assert.equal(screen.queryByRole('button', { name: 'Request changes' }), null)
  })

  test('Approve sends the version the customer looked at', async () => {
    const screen = await openTicket('decide', 'Tell AI tools who your company is')
    await user.click(screen.getByRole('button', { name: 'Approve' }))
    await testing.waitFor(() => assert.equal(requests.length, 1))
    assert.deepEqual(requests, [{ method: 'POST', path: `/api/workspaces/${WORKSPACE}/drafts/t1/approve`, body: { version: 2 } }])
  })

  test('Copy the code puts the whole code on the clipboard and says so', async () => {
    const screen = await openTicket('apply', 'Let AI crawlers read your website')
    await user.click(screen.getByRole('button', { name: 'Copy the code' }))
    assert.deepEqual(copied, [demo.ticket_drafts.apply.ticket.code])
    assert.ok(await screen.findByText('Copied.'))
    assert.deepEqual(requests, [], 'copying sends nothing to the server')
  })

  test('I made this change sends one request with no words and shows that we are checking', async () => {
    const screen = await openTicket('apply', 'Let AI crawlers read your website')
    await user.click(screen.getByRole('button', { name: 'I made this change' }))
    await testing.waitFor(() => assert.equal(requests.length, 1))
    assert.deepEqual(requests, [{ method: 'POST', path: `/api/workspaces/${WORKSPACE}/tickets/t1/done`, body: null }])
    assert.ok(await screen.findByText('We are checking your page'))
  })

  test('the button is off when the ticket cannot be marked', async () => {
    drafts.t1 = { ...demo.ticket_drafts.apply, id: 't1', ticket: { ...demo.ticket_drafts.apply.ticket, can_mark_done: false } }
    testing.render(createElement(CustomerApp))
    const button = await testing.screen.findByRole('button', { name: 'I made this change' })
    assert.equal(button.disabled, true)
    await user.click(button)
    assert.deepEqual(requests, [])
  })

  test('a check that did not find the change shows the reason and Check again sends the same request', async () => {
    const screen = await openTicket('checking', 'Add an llms.txt file to your website')
    assert.ok(screen.getByText('We could not find the llms.txt file at its address yet.'))
    assert.ok(screen.getByText('You can check 4 more times.'))
    await user.click(screen.getByRole('button', { name: 'Check again' }))
    await testing.waitFor(() => assert.equal(requests.length, 1))
    assert.equal(requests[0].path, `/api/workspaces/${WORKSPACE}/tickets/t1/done`)
  })

  test('while we change the page for the customer there is no button to press', async () => {
    const screen = await openTicket('auto_waiting', 'Let AI crawlers read your website')
    assert.ok(screen.getByText('We are changing your page'))
    assert.equal(screen.queryByRole('button', { name: 'I made this change' }), null)
  })

  test('when the plugin is missing the note is shown and the customer can do it by hand', async () => {
    const screen = await openTicket('plugin_missing', 'Let AI crawlers read your website')
    assert.ok(screen.getByText(/not installed on your site yet/))
    assert.equal(screen.getByRole('button', { name: 'I made this change' }).disabled, false)
  })

  test('a ticket that was checked and found shows the proof and no button', async () => {
    const screen = await openTicket('done', 'Tell AI tools who your company is')
    assert.ok(screen.getByText(/We found the change on your page on December 6, 2026\./))
    assert.equal(screen.queryByRole('button', { name: 'I made this change' }), null)
  })
})
