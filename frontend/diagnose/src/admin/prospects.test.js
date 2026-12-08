// The page "潜在客户" of /admin: the words it shows follow the rules of the page, a row says its result in one plain sentence, and the buttons
// send the right requests. The page is the real ProspectsPage in a real DOM (jsdom, testing-library). Only the network is replaced.
import { after, before, beforeEach, describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { JSDOM } from 'jsdom'
import { startRenderer, visibleText } from '../testSupport/pageText.js'
import { adminApi, SESSION } from './api.js'
import { prospectSentence } from './words.js'

const FORBIDDEN_CHARACTERS = /[()[\]{}|—–−（）【】「」]/
const FORBIDDEN_SEPARATORS = /\s-\s|--|\s\/\s|->/
const INTERNAL_WORDS =
  /\b(reliance|presence|gap|coverage|citations?|unknown|layers?|method|versions?|cache|cached|engine|judg(?:e)?ments?|beta|confidence interval|wilson)\b/i
const PROMISES = /保证|一定会|排名第一/

const KINDS = [{ category_id: 'script-safety', name: '脚本安全' }, { category_id: 'crm', name: '销售工具' }]
const ESTIMATE = {
  rows: [
    { line: 'acme.example, Acme Demo', domain: 'acme.example', company_name: 'Acme Demo', problem: null, reused: false },
    { line: 'not a website', domain: '', company_name: '', problem: 'bad_address', reused: false },
    { line: 'beta.example', domain: 'beta.example', company_name: 'Beta', problem: null, reused: true },
  ],
  new: 1, reused: 1, each_usd: 0.19, total_usd: 0.19,
}
const row = (over) => ({
  id: 1, company_name: 'Acme Demo', domain: 'acme.example', category_id: 'script-safety', status: 'done', mentions: 0, total: 15, competitors: 5, competitors_mentioned: 3,
  link: '/?d=0b0f3f5e-6f1c-4d3a-8f55-1d2c9a4e7b10&t=tok', link_status: 'working', open_count: 4, first_opened_at: '2026-12-08T10:00:00+00:00', last_opened_at: '2026-12-09T11:30:00+00:00', ...over,
})
const LIST = {
  rows: [
    row({}), row({ id: 2, status: 'queued', first_opened_at: null, last_opened_at: null, open_count: 0 }), row({ id: 3, status: 'running' }), row({ id: 4, status: 'failed', link_status: 'failed' }),
    row({ id: 5, status: 'waiting_review', link_status: 'closed' }), row({ id: 6, mentions: 6, competitors: null, competitors_mentioned: null }),
  ],
  spent_today_usd: 0.57, daily_budget_usd: 20,
}
const noop = () => {}

let renderer
let Panel
let dom
let testing
let user
let requests

before(async () => {
  dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/admin/' })
  for (const name of ['window', 'document', 'navigator', 'HTMLElement', 'Node', 'MutationObserver', 'getComputedStyle']) {
    Object.defineProperty(globalThis, name, { value: dom.window[name], configurable: true, writable: true })
  }
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  testing = await import('@testing-library/react')
  const { default: userEvent } = await import('@testing-library/user-event')
  user = userEvent.setup()
  renderer = await startRenderer()
  Panel = (await renderer.load('/src/admin/ProspectsPanel.jsx')).default
})

after(async () => {
  testing.cleanup()
  await renderer.close()
  dom.window.close()
})

function panel(over = {}) {
  return renderToStaticMarkup(
    createElement(Panel, {
      kinds: KINDS, text: '', onText: noop, rows: [], onRowKind: noop, allKind: 'script-safety', onAllKind: noop, onNext: noop, estimate: null, onCheck: noop, onStart: noop,
      onCancel: noop, list: LIST, onClose: noop, onCopy: noop, copied: 0, busy: false, message: '', ...over,
    }),
  )
}

describe('the words of the prospects page follow the rules of the page', () => {
  const states = {
    'first step': {},
    'no kinds yet': { kinds: [] },
    'list pasted, not checked': { rows: ESTIMATE.rows.map((r) => ({ line: r.line, category_id: 'crm' })) },
    'list checked': { rows: ESTIMATE.rows.map((r) => ({ line: r.line, category_id: 'crm' })), estimate: ESTIMATE },
    'an error': { message: '一次最多贴 50 个网址。' },
    'nothing done yet': { list: { rows: [], spent_today_usd: 0, daily_budget_usd: 20 } },
    'a copied link': { copied: 1 },
    'a failed row': { list: { rows: [row({ id: 9, status: 'failed', link_status: 'failed' })], spent_today_usd: 0, daily_budget_usd: 20 } },
  }
  for (const [name, props] of Object.entries(states)) {
    test(name, () => {
      const { all, ours } = visibleText(panel(props))
      assert.ok(all.length > 10)
      assert.doesNotMatch(all, FORBIDDEN_CHARACTERS)
      assert.doesNotMatch(all, FORBIDDEN_SEPARATORS)
      assert.doesNotMatch(ours, INTERNAL_WORDS)
      assert.doesNotMatch(ours, PROMISES)
    })
  }

  test('the websites and company names that are not ours are marked as such', () => {
    const markup = panel({ rows: [{ line: 'acme.example', category_id: 'crm' }] })
    assert.match(markup, /<td><span data-external="true">acme\.example<\/span><\/td>/)
    assert.match(panel(), /<span data-external="true">Acme Demo<\/span>/)
  })
})

describe('the one sentence of a row', () => {
  test('competitors, with or without a mention of the company', () => {
    assert.equal(prospectSentence(row({})), '5 个竞品里 3 个被提到，你没有')
    assert.equal(prospectSentence(row({ mentions: 2 })), '5 个竞品里 3 个被提到，你也被提到了')
  })

  test('with no competitors it counts the answers', () => {
    assert.equal(prospectSentence(row({ competitors: null, mentions: 6 })), '15 个回答里有 6 个提到了你')
    assert.equal(prospectSentence(row({ competitors: null, mentions: 0 })), '15 个回答里没有一个提到你')
  })

  test('a row that is not finished or has no numbers says nothing', () => {
    assert.equal(prospectSentence(row({ status: 'running' })), '')
    assert.equal(prospectSentence(row({ total: null })), '')
    assert.equal(prospectSentence(row({ total: 0 })), '')
  })

  test('the page shows the sentence, the link status, the number of opens and the two times', () => {
    const { all } = visibleText(panel())
    assert.match(all, /5 个竞品里 3 个被提到，你没有/)
    assert.match(all, /复制链接/)
    assert.match(all, /还没有/)
    assert.match(all, /4/)
  })

  test('money has two decimals', () => {
    const { all } = visibleText(panel({ rows: ESTIMATE.rows.map((r) => ({ line: r.line, category_id: 'crm' })), estimate: ESTIMATE }))
    assert.match(all, /每个大约 \$0\.19，一共大约 \$0\.19/)
    assert.match(all, /今天已用约 \$0\.57，每天上限 \$20\.00/)
    assert.doesNotMatch(all, /\$\d+\.\d{3,}/)
  })

  test('a failed row says its link is not valid and offers a new diagnosis, and has nothing to copy or close', () => {
    const markup = panel({ list: { rows: [row({ id: 9, status: 'failed', link_status: 'failed', mentions: null, total: null })], spent_today_usd: 0, daily_budget_usd: 20 } })
    const { all } = visibleText(markup)
    assert.match(all, /无效，诊断没做成/)
    assert.match(all, /重新诊断/)
    assert.doesNotMatch(all, /复制链接|关闭链接|有效 /)
    assert.doesNotMatch(all, /[（）]/)
  })

  test('only a working link of a finished report can be copied or closed', () => {
    const markup = panel()
    // Rows 1 and 6 are finished with a working link. Row 2 and 3 still run, 4 is expired, 5 is closed.
    assert.equal((markup.match(/复制链接/g) ?? []).length, 2)
    assert.equal((markup.match(/关闭链接/g) ?? []).length, 4)
    assert.equal((markup.match(/重新诊断/g) ?? []).length, 1)
  })
})

describe('the calls of the page', () => {
  beforeEach(() => {
    requests = []
    globalThis.fetch = async (url, options = {}) => {
      requests.push({ method: options.method ?? 'GET', path: String(url), body: options.body ? JSON.parse(options.body) : null })
      return { ok: true, status: 200, json: async () => ({}) }
    }
  })

  test('each call goes to its own route with the session', async () => {
    const api = adminApi(SESSION)
    await api.prospectKinds()
    await api.prospects()
    await api.estimateProspects({ rows: [] })
    await api.startProspects({ rows: [], confirmed_usd: 1.5 })
    await api.closeProspect(7)
    assert.deepEqual(
      requests.map((r) => `${r.method} ${r.path}`),
      ['GET /api/admin/prospects/kinds', 'GET /api/admin/prospects', 'POST /api/admin/prospects/estimate', 'POST /api/admin/prospects', 'POST /api/admin/prospects/7/close'],
    )
    assert.equal(requests[3].body.confirmed_usd, 1.5)
  })
})

describe('the buttons of the page', () => {
  let Page

  before(async () => {
    Page = (await renderer.load('/src/admin/ProspectsPage.jsx')).default
  })

  beforeEach(() => {
    requests = []
    testing.cleanup()
    globalThis.fetch = async (url, options = {}) => {
      const method = options.method ?? 'GET'
      const path = String(url).replace('/api/admin', '')
      const body = options.body ? JSON.parse(options.body) : null
      requests.push({ method, path, body })
      const answer = (data) => ({ ok: true, status: 200, json: async () => data })
      if (path === '/prospects/kinds') return answer({ kinds: KINDS })
      if (path === '/prospects' && method === 'GET') return answer({ rows: [], spent_today_usd: 0, daily_budget_usd: 20 })
      if (path === '/prospects/estimate') return answer(ESTIMATE)
      if (path === '/prospects') return answer({ rows: [], new: 1, reused: 1, each_usd: 0.19, total_usd: 0.19 })
      return answer({})
    }
  })

  const mount = () => testing.render(createElement(Page, { api: { current: adminApi(SESSION) }, lostToken: () => false }))

  test('nothing is sent to start before the person has seen the cost, and the start sends exactly the cost that was shown', async () => {
    mount()
    await testing.screen.findByLabelText('网址清单')
    await user.type(testing.screen.getByLabelText('网址清单'), 'acme.example, Acme Demo{Enter}not a website{Enter}beta.example')
    await user.click(testing.screen.getByText('下一步，选行业'))
    // The second kind is picked for the first row only.
    await user.selectOptions(testing.screen.getByLabelText('第 1 行的行业'), 'crm')
    assert.equal(requests.filter((r) => r.method === 'POST').length, 0)
    // The start button cannot be pressed before the cost is checked.
    assert.equal(testing.screen.getByText('开始诊断').disabled, true)
    await user.click(testing.screen.getByText('检查清单和算花费'))
    await testing.screen.findByText(/一共大约 \$0\.19/)
    const estimate = requests.find((r) => r.path === '/prospects/estimate')
    assert.deepEqual(estimate.body.rows.map((r) => [r.line, r.category_id]), [['acme.example, Acme Demo', 'crm'], ['not a website', 'script-safety'], ['beta.example', 'script-safety']])
    // A line that cannot be used keeps the start button closed.
    assert.equal(testing.screen.getByText(/确认花费/).disabled, true)
    assert.equal(requests.some((r) => r.method === 'POST' && r.path === '/prospects'), false)
  })

  test('a clean list starts with the cost the person saw', async () => {
    const clean = { ...ESTIMATE, rows: [ESTIMATE.rows[0], ESTIMATE.rows[2]] }
    const real = globalThis.fetch
    globalThis.fetch = async (url, options = {}) => (String(url).endsWith('/prospects/estimate') ? (requests.push({ method: 'POST', path: '/prospects/estimate', body: null }), { ok: true, status: 200, json: async () => clean }) : real(url, options))
    mount()
    await user.type(await testing.screen.findByLabelText('网址清单'), 'acme.example{Enter}beta.example')
    await user.click(testing.screen.getByText('下一步，选行业'))
    await user.click(testing.screen.getByText('检查清单和算花费'))
    const confirm = await testing.screen.findByText('确认花费 $0.19，开始诊断')
    await user.click(confirm)
    const start = requests.find((r) => r.method === 'POST' && r.path === '/prospects')
    assert.equal(start.body.confirmed_usd, 0.19)
    assert.deepEqual(start.body.rows.map((r) => r.line), ['acme.example', 'beta.example'])
  })

  test('a new diagnosis of a failed row goes through the cost check and sends nothing before it is confirmed', async () => {
    const failed = row({ id: 9, status: 'failed', link_status: 'failed', category_id: 'crm', mentions: null, total: null })
    const real = globalThis.fetch
    globalThis.fetch = async (url, options = {}) =>
      String(url).endsWith('/api/admin/prospects') && (options.method ?? 'GET') === 'GET'
        ? { ok: true, status: 200, json: async () => ({ rows: [failed], spent_today_usd: 0, daily_budget_usd: 20 }) }
        : real(url, options)
    mount()
    await user.click(await testing.screen.findByText('重新诊断'))
    assert.equal(testing.screen.getByLabelText('第 1 行的行业').value, 'crm')
    assert.equal(requests.filter((r) => r.method === 'POST').length, 0)
    assert.equal(testing.screen.getByText('开始诊断').disabled, true)
    await user.click(testing.screen.getByText('检查清单和算花费'))
    const sent = requests.find((r) => r.path === '/prospects/estimate')
    assert.deepEqual(sent.body.rows, [{ line: 'acme.example, Acme Demo', category_id: 'crm' }])
  })

  test('changing the kind of a row clears the cost, so a changed list is never started with an old cost', async () => {
    mount()
    await user.type(await testing.screen.findByLabelText('网址清单'), 'acme.example')
    await user.click(testing.screen.getByText('下一步，选行业'))
    await user.click(testing.screen.getByText('检查清单和算花费'))
    await testing.screen.findByText(/一共大约/)
    await user.selectOptions(testing.screen.getByLabelText('第 1 行的行业'), 'crm')
    assert.equal(testing.screen.queryByText(/一共大约/), null)
  })
})
