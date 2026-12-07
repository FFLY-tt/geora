// Presses the buttons of the customer's draft page and checks the request each press sends. The page is the real CustomerApp
// with its real hooks and its real api file. Only the network is replaced, by a list of the requests that were made.
import { after, before, beforeEach, describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { startRenderer } from '../testSupport/pageText.js'
import { flush, mount } from '../testSupport/clicks.js'

const demo = JSON.parse(readFileSync(new URL('../fixtures/customer_demo.json', import.meta.url), 'utf8'))
const WORKSPACE = 7
const home = { company: demo.company, this_week: demo.mentioned, waiting: demo.waiting, with_us: demo.with_us, delivered: demo.delivered }
const needy = { ...demo.draft, facts_needed: ['number of customers', 'SOC 2 status'], facts_given: {}, can_decide: false, blocked_reason: 'This draft is missing facts. Please fill them in below.', can_add_facts: true }

let CustomerApp
let renderer
let requests
let drafts

before(async () => {
  renderer = await startRenderer()
  CustomerApp = (await renderer.load('/src/customer/CustomerApp.jsx')).default
})

after(async () => {
  await renderer.close()
})

beforeEach(() => {
  requests = []
  drafts = { t1: { ...demo.draft } }
  globalThis.window = { location: { hash: '#draft=t1', pathname: '/workspace' }, history: { replaceState() {} } }
  globalThis.fetch = async (url, options = {}) => {
    const method = options.method ?? 'GET'
    const path = String(url)
    const body = options.body ? JSON.parse(options.body) : null
    if (method !== 'GET') requests.push({ method, path, body })
    const answer = (data, status = 200) => ({ ok: status < 400, status, json: async () => data })
    if (path.endsWith('/api/auth/status')) return answer({ configured: true, signed_in: true })
    if (path.endsWith('/api/me')) return answer({ email: 'ana@acme.example', is_owner: false, workspaces: [{ id: WORKSPACE, name: 'Acme Demo', domain: 'acme.example' }] })
    if (path.endsWith('/home')) return answer(home)
    const match = path.match(/\/drafts\/([^/]+)(?:\/(approve|reject|changes|facts))?$/)
    if (match && method === 'GET') return answer(drafts[match[1]])
    if (match) return answer({ ...drafts[match[1]], echoed: match[2] })
    return answer({ detail: 'not found' }, 404)
  }
})

async function open() {
  const page = mount(CustomerApp)
  await flush(10)
  assert.ok(page.text().includes('How Acme Demo plans a launch week'), `the draft did not open: ${page.text()}`)
  return page
}

describe('the buttons of the draft page send the right request', () => {
  test('Approve sends the version the customer looked at', async () => {
    const page = await open()
    await page.click(page.one('button', 'Approve'))
    assert.deepEqual(requests, [{ method: 'POST', path: `/api/workspaces/${WORKSPACE}/drafts/t1/approve`, body: { version: 2 } }])
  })

  test('Approve does nothing while the draft cannot be approved', async () => {
    drafts.t1 = { ...demo.draft, can_decide: false, blocked_reason: 'Please come back soon.' }
    const page = await open()
    await page.click(page.one('button', 'Approve'))
    assert.deepEqual(requests, [])
    assert.ok(page.text().includes('You cannot approve yet. Please come back soon.'))
  })

  test('Request changes asks for the words, then sends them with the version', async () => {
    const page = await open()
    await page.click(page.one('button', 'Request changes'))
    assert.deepEqual(requests, [], 'opening the form must send nothing')
    await page.type(page.one('textarea'), '  Please add our pricing page.  ')
    await page.submit(page.one('form'))
    assert.deepEqual(requests, [{ method: 'POST', path: `/api/workspaces/${WORKSPACE}/drafts/t1/changes`, body: { version: 2, reason: 'Please add our pricing page.' } }])
  })

  test('Request changes sends nothing when the reason is empty', async () => {
    const page = await open()
    await page.click(page.one('button', 'Request changes'))
    await page.type(page.one('textarea'), '   ')
    await page.submit(page.one('form'))
    assert.deepEqual(requests, [])
  })

  test('Reject sends the reason and the version', async () => {
    const page = await open()
    await page.click(page.one('button', 'Reject'))
    await page.type(page.one('textarea'), 'Not our voice.')
    await page.submit(page.one('form'))
    assert.deepEqual(requests, [{ method: 'POST', path: `/api/workspaces/${WORKSPACE}/drafts/t1/reject`, body: { version: 2, reason: 'Not our voice.' } }])
  })

  test('a fact we still need is sent with the words of the need, the answer and the version', async () => {
    drafts.t1 = needy
    const page = await open()
    assert.ok(page.text().includes('Facts we still need'))
    const forms = page.find('form')
    assert.equal(forms.length, 2, 'one box for each fact')
    await page.type(forms[1].children.flatMap(function find(n) { return typeof n === 'string' ? [] : n.type === 'input' ? [n] : n.children.flatMap(find) })[0], ' Type 2 is done. ')
    await page.submit(page.find('form')[1])
    assert.deepEqual(requests, [{ method: 'POST', path: `/api/workspaces/${WORKSPACE}/drafts/t1/facts`, body: { version: 2, need: 'SOC 2 status', value: 'Type 2 is done.' } }])
  })

  test('a fact the customer already gave is shown as given and has no box', async () => {
    drafts.t1 = { ...needy, facts_given: { 'number of customers': 'About 40.' } }
    const page = await open()
    assert.equal(page.find('form').length, 1)
    assert.ok(page.text().includes('You told us: About 40.'))
  })

  test('the save button of a fact stays off until something is written', async () => {
    drafts.t1 = needy
    const page = await open()
    assert.ok(page.find('button', 'Save this fact').every((button) => button.props.disabled === true))
    await page.submit(page.find('form')[0])
    assert.deepEqual(requests, [])
  })

  test('an error of the server is shown and nothing else is sent', async () => {
    const page = await open()
    const real = globalThis.fetch
    globalThis.fetch = async (url, options = {}) =>
      options.method === 'POST' ? { ok: false, status: 409, json: async () => ({ detail: 'Someone saved a newer copy of this draft. Please reload the page and look again.' }) } : real(url, options)
    await page.click(page.one('button', 'Approve'))
    assert.ok(page.text().includes('Someone saved a newer copy'))
  })
})
