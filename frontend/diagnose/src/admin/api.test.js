// The calls of the admin page. A fake fetch stands in for the server, so nothing leaves the machine.
import { afterEach, beforeEach, describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { AdminError, SESSION, adminApi, authStatus } from './api.js'

let calls
let reply

beforeEach(() => {
  calls = []
  reply = () => ({ ok: true, status: 200, json: async () => ({}) })
  globalThis.fetch = async (url, options) => {
    calls.push({ url, method: options.method, headers: options.headers, body: options.body ? JSON.parse(options.body) : undefined })
    return reply()
  }
})

afterEach(() => {
  delete globalThis.fetch
})

describe('the facts of a company', () => {
  const api = adminApi('secret')

  test('every call carries the admin token', async () => {
    await api.facts(3)
    assert.equal(calls[0].headers['X-Admin-Token'], 'secret')
  })

  test('the facts are read, added, changed and removed', async () => {
    await api.facts(3)
    await api.saveFact(3, 'price', '49 dollars', 'https://example.com/pricing', 'admin')
    await api.saveFact(3, 'price', '59 dollars', 'https://example.com/pricing', 'admin')
    await api.removeFact(3, 'price')
    assert.deepEqual(calls.map((call) => [call.method, call.url]), [
      ['GET', '/api/admin/workspaces/3/facts'],
      ['PUT', '/api/admin/workspaces/3/facts/price'],
      ['PUT', '/api/admin/workspaces/3/facts/price'],
      ['DELETE', '/api/admin/workspaces/3/facts/price'],
    ])
    assert.deepEqual(calls[1].body, { value: '49 dollars', source: 'https://example.com/pricing', added_by: 'admin' })
    assert.equal(calls[2].body.value, '59 dollars')
  })

  test('a name with a slash or a space is sent safely', async () => {
    await api.removeFact(3, 'a/b c')
    assert.equal(calls[0].url, '/api/admin/workspaces/3/facts/a%2Fb%20c')
  })

  test('the voice is read, saved, and missing is not an error', async () => {
    reply = () => ({ ok: false, status: 404, json: async () => ({ detail: 'This workspace has no brand voice yet.' }) })
    assert.equal(await api.voice(3), null)
    reply = () => ({ ok: true, status: 200, json: async () => ({ tone: 'warm' }) })
    assert.deepEqual(await api.saveVoice(3, { tone: 'warm', use_words: [], avoid_words: [], example: '' }), { tone: 'warm' })
    assert.equal(calls.at(-1).method, 'PUT')
    assert.equal(calls.at(-1).url, '/api/admin/workspaces/3/brand-voice')
  })

  test('another error of the voice is passed on, and a refused fact gives the words of the server', async () => {
    reply = () => ({ ok: false, status: 500, json: async () => ({ detail: 'Something broke.' }) })
    await assert.rejects(api.voice(3), (error) => error instanceof AdminError && error.status === 500)
    reply = () => ({ ok: false, status: 422, json: async () => ({ detail: 'source is needed' }) })
    await assert.rejects(api.saveFact(3, 'price', 'x', '', 'admin'), /source is needed/)
  })
})

describe('the decision', () => {
  test('the approval says whether the person checked the claims, and never by accident', async () => {
    const api = adminApi('secret')
    await api.approve('t1', 2, 'founder', true)
    await api.approve('t1', 2, 'founder')
    assert.deepEqual(calls[0].body, { version: 2, approver: 'founder', confirmed_unsupported_claims: true })
    assert.equal(calls[1].body.confirmed_unsupported_claims, false)
  })
})

describe('the tracking of a customer', () => {
  const api = adminApi('secret')

  test('the competitors, the questions, the rounds and the answers use the tracking routes of the customer', async () => {
    await api.tracking(7)
    await api.startTrackingCompetitors(7)
    await api.saveTrackingCompetitors(7, { selected: ['A'], reviewer: 'admin', merged: [] })
    await api.makeTrackingDraft(7, 'admin')
    await api.editTrackingQuestion(7, 16, 'A better question?', 2, 'admin')
    await api.removeTrackingQuestion(7, 17, 3, 'admin')
    await api.regenerateTrackingQuestion(7, 17, 4, 'admin')
    await api.approveTrackingDraft(7, 5, 'admin')
    await api.discardTrackingDraft(7, 'ann a')
    await api.startTrackingRound(7)
    await api.retryTrackingRound(7, 'r 1')
    await api.trackingAnswers(7, 'r 1')
    const base = '/api/admin/workspaces/7/tracking'
    assert.deepEqual(calls.map((call) => [call.method, call.url]), [
      ['GET', base],
      ['POST', `${base}/competitors/start`],
      ['PUT', `${base}/competitors`],
      ['POST', `${base}/draft`],
      ['PUT', `${base}/draft/questions/16`],
      ['POST', `${base}/draft/questions/17/remove`],
      ['POST', `${base}/draft/questions/17/regenerate`],
      ['POST', `${base}/draft/approve`],
      ['DELETE', `${base}/draft?actor=ann%20a`],
      ['POST', `${base}/baseline/next`],
      ['POST', `${base}/rounds/r%201/retry`],
      ['GET', `${base}/rounds/r%201/answers`],
    ])
    assert.deepEqual(calls[4].body, { text: 'A better question?', revision: 2, actor: 'admin' })
    assert.deepEqual(calls[7].body, { revision: 5, actor: 'admin' })
  })
})

describe('the brand check of a customer', () => {
  const api = adminApi('secret')

  test('the list and the start use the brand check routes of the customer', async () => {
    await api.brandChecks(7)
    await api.startBrandCheck(7, 'admin')
    const base = '/api/admin/workspaces/7/tracking'
    assert.deepEqual(calls.slice(-2).map((call) => [call.method, call.url]), [['GET', `${base}/brand-checks`], ['POST', `${base}/brand-check`]])
    assert.deepEqual(calls.at(-1).body, { actor: 'admin' })
  })
})

describe('the question sets', () => {
  const api = adminApi('secret')

  test('the competitors are found, kept and the set is made, changed and approved with the revision that was seen', async () => {
    await api.findCompetitors('crm')
    await api.saveCompetitors('crm', { selected: ['A'], added: ['B'], removed: ['C'], reviewer: 'admin' })
    await api.makeDraft('crm', 'admin')
    await api.editQuestion('crm', 3, 'A better question?', 2, 'admin')
    await api.removeQuestion('crm', 4, 3, 'admin')
    await api.regenerateQuestion('crm', 4, 4, 'admin')
    await api.approveDraft('crm', 5, 'admin')
    await api.replaceDraft('crm', 6, 'admin')
    await api.pasteDraft('crm', 'one\ntwo', 6, 'admin')
    await api.discardDraft('crm', 'ann a')
    assert.deepEqual(calls.map((call) => [call.method, call.url]), [
      ['POST', '/api/admin/question-sets/categories/crm/competitors/find'],
      ['PUT', '/api/admin/question-sets/categories/crm/competitors'],
      ['POST', '/api/admin/question-sets/categories/crm/draft'],
      ['PUT', '/api/admin/question-sets/categories/crm/draft/questions/3'],
      ['POST', '/api/admin/question-sets/categories/crm/draft/questions/4/remove'],
      ['POST', '/api/admin/question-sets/categories/crm/draft/questions/4/regenerate'],
      ['POST', '/api/admin/question-sets/categories/crm/draft/approve'],
      ['POST', '/api/admin/question-sets/categories/crm/draft/replace'],
      ['POST', '/api/admin/question-sets/categories/crm/draft/paste'],
      ['DELETE', '/api/admin/question-sets/categories/crm/draft?actor=ann%20a'],
    ])
    assert.deepEqual(calls[3].body, { text: 'A better question?', revision: 2, actor: 'admin' })
    assert.deepEqual(calls[6].body, { revision: 5, actor: 'admin' })
    assert.deepEqual(calls[7].body, { revision: 6, actor: 'admin' })
    assert.deepEqual(calls[8].body, { text: 'one\ntwo', revision: 6, actor: 'admin' })
  })

  test('a draft that someone else changed gives the words of the server and is not hidden', async () => {
    reply = () => ({ ok: false, status: 409, json: async () => ({ detail: 'Someone changed this draft. Please reload the page and look again.' }) })
    await assert.rejects(adminApi('secret').approveDraft('crm', 1, 'admin'), (error) => error.status === 409 && /Someone changed this draft/.test(error.message))
  })
})

describe('a signed in browser', () => {
  test('sends no token and lets the cookie work', async () => {
    await adminApi(SESSION).facts(3)
    assert.equal(calls[0].headers['X-Admin-Token'], undefined)
  })

  test('an ended login and a refused account are said in plain words', async () => {
    reply = () => ({ ok: false, status: 401, json: async () => ({ detail: 'x' }) })
    await assert.rejects(adminApi(SESSION).facts(3), (error) => error instanceof AdminError && error.message.includes('登录已经过期'))
    reply = () => ({ ok: false, status: 403, json: async () => ({ detail: 'x' }) })
    await assert.rejects(adminApi(SESSION).facts(3), (error) => error.message.includes('不能用后台'))
  })

  test('the status of the login is read, and a server that is down means not set up', async () => {
    globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({ configured: true, signed_in: true, role: 'owner' }) })
    assert.equal((await authStatus()).role, 'owner')
    globalThis.fetch = async () => {
      throw new Error('down')
    }
    assert.deepEqual(await authStatus(), { configured: false, signed_in: false })
  })
})
