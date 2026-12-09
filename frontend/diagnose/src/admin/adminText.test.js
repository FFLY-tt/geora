// Keeps the approval page readable for people who are not technical. It renders the real components with data shaped like
// the answers of the backend, reads every piece of text a visitor can see, and fails when our own text breaks the rules
// in CLAUDE.md: no ( ) [ ] { } and no full width brackets, no dashes, no vertical bars, no slash used to separate things, none of the internal words.
// The words of the draft itself, the titles of tasks and the reasons of the planner are not interface text: they are the
// document under review, or words from the plan. They are marked data-external and are left out of this check.
import { after, before, describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { startRenderer, visibleText } from '../testSupport/pageText.js'
import { JOB_TEXT, KIND_TEXT, STATE_TEXT, dollars, factError, kindText, logText, moment, stateText } from './words.js'

const FORBIDDEN_CHARACTERS = /[()[\]{}|—–−（）【】「」]/
const FORBIDDEN_SEPARATORS = /\s-\s|--|\s\/\s|->/
const INTERNAL_WORDS =
  /\b(reliance|presence|gap|coverage|citations?|unknown|layers?|method|versions?|cache|cached|engine|judg(?:e)?ments?|beta|confidence interval|wilson)\b/i

let renderer
let TaskPage
let TaskList
let TokenGate
let Markdown
let WordpressPanel
let FactsPanel
let QuestionSetsPanel
let TrackingPanel

before(async () => {
  renderer = await startRenderer()
  ;[TaskPage, TaskList, TokenGate, Markdown, WordpressPanel, FactsPanel, QuestionSetsPanel, TrackingPanel] = (
    await Promise.all(['TaskPage', 'TaskList', 'TokenGate', 'Markdown', 'WordpressPanel', 'FactsPanel', 'QuestionSetsPanel', 'TrackingPanel'].map((name) => renderer.load(`/src/admin/${name}.jsx`)))
  ).map((module) => module.default)
})

after(async () => {
  await renderer.close()
})

function assertClean(text, label) {
  assert.ok(text.length > 0, `${label}: no text at all`)
  const character = text.match(FORBIDDEN_CHARACTERS)
  assert.ok(!character, `${label}: forbidden character ${character?.[0]} in "${text}"`)
  const separator = text.match(FORBIDDEN_SEPARATORS)
  assert.ok(!separator, `${label}: forbidden separator ${separator?.[0]} in "${text}"`)
  const word = text.match(INTERNAL_WORDS)
  assert.ok(!word, `${label}: internal word ${word?.[0]} in "${text}"`)
}

const DRAFT = {
  title: 'How to check if AI recommends you',
  description: 'A plain way to see it - really (almost) | now',
  body: '# A heading\n\nIt costs 99 dollars a month for every team. [FACT NEEDED: the number of customers]\n\n* one - two\n* three\n\n```\n{"a": [1]}\n```',
  schema: '{"@type": "FAQPage"}',
  internal_links: ['https://example.com/pricing'],
  facts_needed: ['the number of customers', 'SOC 2 status'],
  unsupported_claims: [{ claim: 'It costs 99 dollars', quote: 'It costs 99 dollars a month', verdict: 'not_found', reason: 'No fact about the price (none).' }],
}
const LOG = [
  { event: 'created', message: 'pages-for-ai x', details: {} },
  { event: 'moved', message: 'proposed -> drafted', details: { from: 'proposed', to: 'drafted' } },
  { event: 'moved', message: 'drafted -> awaiting_approval', details: { from: 'drafted', to: 'awaiting_approval' } },
  { event: 'draft_edited', message: 'version 2 by founder', details: {} },
  { event: 'decided', message: 'approved by founder', details: { decision: 'approved' } },
  { event: 'step_failed', message: 'write_draft', details: {} },
  { event: 'something_new', message: '', details: {} },
]

function detail(over = {}) {
  const { task = {}, ...rest } = over
  return {
    task: {
      id: 't1', kind: 'pages-for-ai', title: 'Write pages for AI to read on acme.com (really)', status: 'awaiting_approval', priority: 85,
      cost_estimate_usd: 0.3, has_draft: true, can_write: false, workspace_id: 1, failure_reason: null,
      plan: { reason: 'Acme: AI used 1 page of your website in 15 answers - below 70 (low)', main_question: 'How can a B2B SaaS check it?' },
      ...task,
    },
    draft: DRAFT, version: 2, versions: [{ version: 1, created_by: 'writer' }, { version: 2, created_by: 'founder' }], approval: null, job: null,
    cost: { spent_usd: '0.0156', model_calls: 3 }, log: LOG, ...rest,
  }
}

const noop = () => {}
function page(data, props = {}) {
  return renderToStaticMarkup(createElement(TaskPage, { detail: data, onBack: noop, onWrite: noop, onSave: noop, onApprove: noop, onReject: noop, busy: false, message: '', ...props }))
}

const CASES = {
  'a draft that waits for a decision': detail(),
  'an approved draft': detail({
    task: { status: 'approved' },
    approval: { decision: 'approved', approver: 'founder', reason: null, decided_at: '2026-11-30T20:05:00Z' },
  }),
  'an approved draft with a site connected': detail({
    task: { status: 'approved' }, wordpress: { site_url: 'https://example.com', username: 'editor', publish_status: 'draft', has_password: true },
    approval: { decision: 'approved', approver: 'founder', reason: null, decided_at: '2026-11-30T20:05:00Z' },
  }),
  'an approved draft with no site': detail({
    task: { status: 'approved' }, wordpress: null,
    approval: { decision: 'approved', approver: 'founder', reason: null, decided_at: '2026-11-30T20:05:00Z' },
  }),
  'an approved draft that failed to publish': detail({
    task: { status: 'approved' }, wordpress: { site_url: 'https://example.com', username: 'editor', publish_status: 'publish', has_password: true },
    publish_job: { status: 'failed', error: 'The site did not accept the user name or the application password.' },
    approval: { decision: 'approved', approver: 'founder', reason: null, decided_at: '2026-11-30T20:05:00Z' },
  }),
  'an approved draft being published': detail({
    task: { status: 'approved' }, wordpress: { site_url: 'https://example.com', username: 'editor', publish_status: 'draft', has_password: true },
    publish_job: { status: 'running', error: null },
    approval: { decision: 'approved', approver: 'founder', reason: null, decided_at: '2026-11-30T20:05:00Z' },
  }),
  'a published draft': detail({
    task: { status: 'executed' }, wordpress: { site_url: 'https://example.com', username: 'editor', publish_status: 'draft', has_password: true },
    published: { post_id: 101, link: 'https://example.com/?p=101', status: 'draft', schema_saved: false, schema_note: 'The site needs an SEO plugin or a theme that shows the schema, and it must keep the field geora_schema_jsonld.' },
    approval: { decision: 'approved', approver: 'founder', reason: null, decided_at: '2026-11-30T20:05:00Z' },
  }),
  'a rejected draft': detail({
    task: { status: 'rejected' },
    approval: { decision: 'rejected', approver: 'founder', reason: 'Too generic - start again.', decided_at: '2026-11-30T20:05:00Z' },
  }),
  'a draft with every claim backed': detail({ draft: { ...DRAFT, body: DRAFT.body.replace('[FACT NEEDED: the number of customers]', 'It has 40 customers.'), unsupported_claims: [], facts_needed: [] } }),
  'a task with no draft that can be written': detail({ draft: null, version: 1, versions: [], task: { status: 'proposed', can_write: true, has_draft: false } }),
  'a draft being written': detail({ draft: null, version: 1, versions: [], task: { status: 'proposed', has_draft: false }, job: { status: 'running', error: null } }),
  'a task that cannot be written for lack of facts': detail({
    draft: null, version: 1, versions: [], task: { status: 'proposed', has_draft: false, can_write: false, write_blocked: '写稿以前，请先添加至少 5 条产品事实。' },
  }),
  'a draft that failed to write': detail({
    draft: null, version: 1, versions: [], task: { status: 'failed', has_draft: false, can_retry: true, failure_reason: 'The step did not work after 3 tries.' },
    job: { status: 'failed', error: 'The work did not finish after several tries. Please try again later.' },
  }),
}

describe('the task page', () => {
  for (const [label, data] of Object.entries(CASES)) {
    test(`our text is plain: ${label}`, () => {
      assertClean(visibleText(page(data)).ours, label)
    })
  }

  test('an error message of the page is plain too', () => {
    const text = visibleText(page(detail(), { message: '有人存了更新的一份稿子。请刷新页面再看。' })).ours
    assertClean(text, 'error')
    assert.match(text, /更新的一份/)
  })

  test('the claims without a fact are marked in the text and the missing facts are listed at the top', () => {
    const markup = page(detail())
    assert.match(markup, /<span data-external="true" class="mark mark-claim">It costs 99 dollars a month<\/span>/)
    assert.match(markup, /mark mark-needed/)
    assert.ok(markup.indexOf('还缺这些事实') < markup.indexOf('>稿子<'))
    assert.match(markup, /SOC 2 status/)
  })

  test('the decision buttons are shown only while the draft waits for a decision', () => {
    assert.match(page(CASES['a draft that waits for a decision']), /批准这份稿子/)
    for (const label of ['an approved draft', 'a rejected draft', 'a task with no draft that can be written']) {
      assert.doesNotMatch(page(CASES[label]), /批准这份稿子/, label)
    }
    assert.match(page(CASES['a task with no draft that can be written']), />写稿</)
    assert.doesNotMatch(page(CASES['a draft being written']), />写稿</)
  })

  test('a failed task can be tried again and a task with too few facts says why instead of offering to write', () => {
    assert.match(page(CASES['a draft that failed to write']), /再试一次/)
    assert.doesNotMatch(page(CASES['a draft that failed to write']), /这个任务还没有稿子/)
    const blocked = page(CASES['a task that cannot be written for lack of facts'])
    assert.match(blocked, /写稿以前，请先添加至少 5 条产品事实。/)
    assert.doesNotMatch(blocked, />写稿</)
    assert.doesNotMatch(page(CASES['a draft that waits for a decision']), /再试一次/)
  })

  test('the publish button shows only for an approved draft and only with a site connected', () => {
    assert.match(page(CASES['an approved draft with a site connected']), /发布到 WordPress/)
    assert.match(page(CASES['an approved draft that failed to publish']), /发布到 WordPress/)
    for (const label of ['an approved draft with no site', 'an approved draft being published', 'a published draft', 'a draft that waits for a decision', 'a rejected draft']) {
      assert.doesNotMatch(page(CASES[label]), /发布到 WordPress/, label)
    }
    assert.match(page(CASES['an approved draft with no site']), /连上 WordPress 网站/)
  })

  test('a published draft shows the link to the post and the note about the schema', () => {
    const markup = page(CASES['a published draft'])
    assert.match(markup, /href="https:\/\/example.com\/\?p=101"/)
    assert.match(markup, /SEO plugin/)
  })

  test('the edit button is shown for a draft that can still change and not after the decision', () => {
    assert.match(page(CASES['a draft that waits for a decision']), /改文字/)
    assert.doesNotMatch(page(CASES['an approved draft']), /改文字/)
  })

  test('the reason of a rejection and who decided are shown', () => {
    const text = visibleText(page(CASES['a rejected draft'])).all
    assert.match(text, /已退回，批准人是 founder/)
    assert.match(text, /Too generic/)
  })

  test('a script in a draft is shown as text and never runs', () => {
    const markup = page(detail({ draft: { ...DRAFT, body: '<script>alert(1)</script> [x](javascript:alert(1))' } }))
    assert.doesNotMatch(markup, /<script>alert/)
    assert.doesNotMatch(markup, /href="javascript:/)
  })
})

describe('the task list', () => {
  const tasks = [
    { id: 'a', kind: 'pages-for-ai', title: 'Write pages for AI to read on acme.com', status: 'proposed', priority: 85, cost_estimate_usd: 0.3, has_draft: false, can_write: true },
    { id: 'b', kind: 'list-inclusion', title: 'Get Acme into a list on example.com', status: 'proposed', priority: 60, cost_estimate_usd: 0.4, has_draft: false, can_write: false },
    { id: 'd', kind: 'pages-for-ai', title: 'Write pages for AI to read on beta.com', status: 'failed', priority: 10, cost_estimate_usd: 0.3, has_draft: false, can_write: false, can_retry: true },
    { id: 'e', kind: 'comparison-page', title: 'Write a comparison page: Acme and Other', status: 'proposed', priority: 10, cost_estimate_usd: 0.3, has_draft: false, can_write: false, write_blocked: '写稿以前，请先添加至少 5 条产品事实。' },
    { id: 'c', kind: 'comparison-page', title: 'Write a comparison page: Acme and Rival', status: 'awaiting_approval', priority: 40, cost_estimate_usd: 0.3, has_draft: true, can_write: false },
  ]
  const states = Object.keys(STATE_TEXT)
  const list = (props = {}) =>
    renderToStaticMarkup(createElement(TaskList, { tasks, jobs: [], states, filter: '', onFilter: noop, onOpen: noop, onWrite: noop, busyId: '', ...props }))

  test('says what the newest run of fix tickets left out, once for each reason', () => {
    const skip = (why) => ({ type: 'meta_description', page_url: 'https://acme.example/', why })
    const run = (id, skipped, status = 'done') => ({ id, kind: 'make_fix_tickets', status, result: { skipped }, error: null, created_at: '2026-12-08T10:00:00+00:00' })
    const html = list({ jobs: [run('b', [skip('no_model'), skip('no_model'), skip('thin')]), run('a', [skip('not_usable')])] })
    const text = visibleText(html).ours
    assert.equal(html.split('没有模型，页面描述这次跳过。').length, 2)
    assert.match(html, /llms\.txt 这次不出单/)
    assert.doesNotMatch(html, /没通过检查/)
    assertClean(text, 'with skipped tickets')
    assert.doesNotMatch(list({ jobs: [run('c', [], 'done'), run('a', [skip('no_model')])] }), /这次跳过/)
    assert.doesNotMatch(list({ jobs: [{ ...run('d', []), result: null, status: 'running' }] }), /这次跳过/)
  })

  test('our text is plain, with running and failed jobs and with no tasks', () => {
    const jobs = [
      { id: '1', kind: 'plan', status: 'running', created_at: '2026-11-30T20:05:00Z' },
      { id: '2', kind: 'write_draft', status: 'queued', created_at: '2026-11-30T20:04:00Z' },
      { id: '3', kind: 'write_draft', status: 'failed', error: 'We could not find this task.', created_at: '2026-11-30T20:03:00Z' },
    ]
    assertClean(visibleText(list({ jobs })).ours, 'with jobs')
    assertClean(visibleText(list({ tasks: [] })).ours, 'empty')
  })

  test('only a task that can be written has the write button', () => {
    assert.equal((list().match(/>写稿</g) ?? []).length, 1)
    assert.equal((list().match(/再试一次/g) ?? []).length, 1)
    assert.match(list(), /至少 5 条产品事实/)
  })
})

describe('the other pages', () => {
  test('the token page and a bare draft are plain', () => {
    assertClean(visibleText(renderToStaticMarkup(createElement(TokenGate, { onToken: noop, error: '', checking: false }))).ours, 'token page')
    assertClean(visibleText(renderToStaticMarkup(createElement(TokenGate, { onToken: noop, error: '口令不对。', checking: false }))).ours, 'token error')
    const gates = {
      'login is set up': { configured: true, signed_in: false },
      'login is not set up': { configured: false, signed_in: false },
    }
    for (const [name, login] of Object.entries(gates)) {
      const text = visibleText(renderToStaticMarkup(createElement(TokenGate, { onToken: noop, error: '这个邮箱还没有被邀请。请找团队要邀请。', checking: false, login }))).ours
      assertClean(text, `token page, ${name}`)
    }
    const set = renderToStaticMarkup(createElement(TokenGate, { onToken: noop, error: '', checking: false, login: gates['login is set up'] }))
    assert.ok(set.includes('href="/api/auth/login"') && set.includes('用 Google 账号登录'))
    const notSet = renderToStaticMarkup(createElement(TokenGate, { onToken: noop, error: '', checking: false, login: gates['login is not set up'] }))
    assert.ok(notSet.includes('登录还没设置好') && !notSet.includes('/api/auth/login'))
    assert.match(renderToStaticMarkup(createElement(Markdown, { text: '## Hi', claims: [] })), /<h3>/)
  })

  test('the token field is shown on this Mac and not where the server has switched the token off', () => {
    const page = (login) => renderToStaticMarkup(createElement(TokenGate, { onToken: noop, error: '', checking: false, login }))
    assert.ok(page({ configured: true, signed_in: false, token_login: true }).includes('type="password"'))
    const production = page({ configured: true, signed_in: false, token_login: false })
    assert.ok(!production.includes('type="password"') && !production.includes('后台口令') && production.includes('用 Google 账号登录'))
    assertClean(visibleText(production).ours, 'token page in production')
  })

  test('the WordPress form is plain, with a site and without', () => {
    const render = (site) => renderToStaticMarkup(createElement(WordpressPanel, { site, onSave: noop, onRemove: noop, busy: false }))
    assertClean(visibleText(render(null)).ours, 'no site')
    const connected = visibleText(render({ site_url: 'https://example.com', username: 'editor', publish_status: 'publish', has_password: true }))
    assertClean(connected.ours, 'with a site')
    assert.doesNotMatch(render({ site_url: 'https://example.com', username: 'editor', publish_status: 'draft', has_password: true }), /value="[^"]*secret/)
  })

  const FACTS = [
    { field: 'price', value: 'Plans start at 49 dollars a month (billed yearly)', source: 'https://example.com/pricing', checked_at: '2026-11-30T20:05:00Z', added_by: 'founder' },
    { field: 'setup', value: 'Setup takes one afternoon - no code', source: 'Founder call', checked_at: '2026-11-29T10:00:00Z', added_by: 'founder' },
  ]
  const VOICE = { tone: 'warm and direct', use_words: ['team', 'plain'], avoid_words: ['synergy'], example: 'We say what we can do.' }
  const facts = (props = {}) =>
    renderToStaticMarkup(createElement(FactsPanel, { facts: FACTS, voice: VOICE, onSaveFact: noop, onRemoveFact: noop, onSaveVoice: noop, busy: false, ...props }))

  test('the fact form is plain, with facts and a voice, and with neither', () => {
    assertClean(visibleText(facts()).ours, 'with facts')
    assertClean(visibleText(facts({ facts: [], voice: null })).ours, 'empty')
  })

  test('each fact shows its name, its words, its source and when it was checked, and can be changed or removed', () => {
    const markup = facts()
    const text = visibleText(markup).all
    assert.match(text, /price/)
    assert.match(text, /https:\/\/example.com\/pricing/)
    assert.match(text, /2026年11月30日/)
    assert.equal((markup.match(/>修改</g) ?? []).length, 2)
    assert.equal((markup.match(/>删掉</g) ?? []).length, 2)
    assert.match(markup, /<span data-external="true"[^>]*>Plans start at 49 dollars/)
  })

  test('the voice is shown in its fields and the add button waits for a name, a fact and a source', () => {
    const markup = facts()
    assert.match(markup, /value="warm and direct"/)
    assert.match(markup, /value="team, plain"/)
    assert.match(markup, /value="synergy"/)
    assert.match(markup, /<button type="submit" class="button button-main" disabled="">添加</)
    assert.match(facts({ facts: [], voice: null }), /还没有事实/)
    assert.match(facts({ facts: [], voice: null }), /还没有存语气/)
  })

  test('the approve button waits for the check while a claim has no fact, and not otherwise', () => {
    const waiting = page(CASES['a draft that waits for a decision'])
    assert.match(waiting, /标出的说法我都看过了/)
    assert.match(waiting, /<button type="button" class="button button-main" disabled="">批准这份稿子</)
    const backed = page(CASES['a draft with every claim backed'])
    assert.doesNotMatch(backed, /标出的说法我都看过了/)
    assert.match(backed, /<button type="button" class="button button-main">批准这份稿子</)
  })

  test('a draft with a missing fact marker cannot be approved, whatever else is ticked', () => {
    const markup = page(CASES['a draft that waits for a decision'])
    assert.match(markup, /批准以前，请把缺的事实补上，或者把标记删掉。/)
    assert.match(markup, /<button type="button" class="button button-main" disabled="">批准这份稿子</)
    const clean = page(CASES['a draft with every claim backed'])
    assert.doesNotMatch(clean, /批准以前，请把缺的事实补上/)
    const markedSchema = page(detail({ draft: { ...DRAFT, body: 'Clean.', unsupported_claims: [], schema: '{"a": "[FACT NEEDED: price]"}' } }))
    assert.match(markedSchema, /批准以前，请把缺的事实补上/)
  })

  test('what the fact library says when it refuses is rewritten in plain words', () => {
    const REFUSALS = [
      'field is needed', 'value is needed', 'source is needed', 'added_by is needed', 'The brand voice is empty',
      'A word cannot be both used and avoided: synergy, team', 'use_words must be a list of words', 'We could not find this fact.',
      '[{"loc": ["body", "value"]}]', '',
    ]
    for (const refusal of REFUSALS) assertClean(factError(refusal), refusal)
    assert.equal(factError('source is needed'), '请填写“来源”这一格。')
    assert.doesNotMatch(factError('use_words must be a list of words'), /use_words/)
  })

  const CATEGORIES = [
    { category_id: 'web', category_name: 'Web Script Monitoring', current_version: 4, tiered: false, draft: null, competitors: null },
    { category_id: 'crm', category_name: 'Sales CRM Software', current_version: 5, tiered: true, draft: { version: 6, ready: false }, competitors: { status: 'approved', kept: 3, found: 5 } },
  ]
  const LIST = {
    category_id: 'crm', status: 'approved', reviewed_by: 'founder', reviewed_at: '2026-12-02T10:00:00Z',
    selected: ['Reflectiz'],
    candidates: [
      { name: 'Reflectiz', mentions: 4, source: 'answers+known list' }, { name: 'Jscrambler', mentions: 2, source: 'answers' },
      { name: 'Cookiebot', mentions: 0, source: 'known list' }, { name: 'Acme Guard', mentions: 0, source: 'manual' },
    ],
  }
  const draftOf = (over = {}) => ({
    category_id: 'crm', category_name: 'Sales CRM Software', version: 6, revision: 2, ready: true, problems: [], counts: { 1: 5, 2: 5, 3: 5 }, competitors: ['Reflectiz'],
    questions: Array.from({ length: 15 }, (_, index) => ({ index, tier: 1 + Math.floor(index / 5), question: `Which tool is best for team ${index} (really)?`.replace(/[()]/g, ''), issues: [] })),
    ...over,
  })
  const REVIEWS = [
    { version: 6, actor: 'founder', action: 'draft_created', detail: {}, at: '2026-12-02T10:00:00Z' },
    { version: 6, actor: 'anna', action: 'question_edited', detail: {}, at: '2026-12-02T10:05:00Z' },
  ]
  const sets = (props = {}) =>
    renderToStaticMarkup(createElement(QuestionSetsPanel, {
      categories: CATEGORIES, categoryId: 'crm', onPick: noop, competitors: LIST, draft: draftOf(), reviews: REVIEWS, busy: false, message: '',
      handlers: { find: noop, saveCompetitors: noop, saveTerms: noop, make: noop, edit: noop, remove: noop, regenerate: noop, approve: noop, discard: noop }, ...props,
    }))

  test('the question set page is plain in every state', () => {
    assertClean(visibleText(sets()).ours, 'a draft that is ready')
    const broken = draftOf({
      ready: false, counts: { 1: 4, 2: 5, 3: 5 }, problems: ['第 1 档有 4 道题，需要 5 道。', '第 3 题里面有产品名：Jscrambler。'],
      questions: draftOf().questions.map((item) => (item.index === 2 ? { ...item, issues: ['里面有产品名：Jscrambler'] } : item)),
    })
    assertClean(visibleText(sets({ draft: broken })).ours, 'a draft with problems')
    assertClean(visibleText(sets({ draft: null, reviews: [] })).ours, 'no draft')
    assertClean(visibleText(sets({ competitors: null, draft: null, categoryId: 'web' })).ours, 'no competitors yet')
    assertClean(visibleText(sets({ categories: [], categoryId: '' })).ours, 'no categories')
    assertClean(visibleText(sets({ message: '有人改过这份草稿。请刷新页面再看。' })).ours, 'an error')
    // The work in the background, its errors in the block of step two, an empty place, and the box to paste 15 questions.
    const job = { id: 'j', kind: 'make', status: 'running', done: 7, total: 15, error: null, result: null }
    assertClean(visibleText(sets({ draft: null, job })).ours, 'work in progress without a draft')
    assertClean(visibleText(sets({ job })).ours, 'work in progress with a draft')
    assertClean(visibleText(sets({ draft: null, draftMessage: '第一档有 2 道题意思重复，请点“换一道”。' })).ours, 'an error in step two')
    const hole = draftOf({ ready: false, problems: ['第 3 题是空的。'], questions: draftOf().questions.map((item) => (item.index === 2 ? { ...item, question: '', issues: ['是空的'] } : item)) })
    assertClean(visibleText(sets({ draft: hole })).ours, 'an empty place')
    // A kind of product with no category words needs them first, and a tier 3 question that names a company shows a reminder.
    const noTerms = draftOf({ ready: false, needs_category_terms: true, category_terms: [], problems: ['这个行业还没有品类词，请先填。'] })
    const html = sets({ draft: noTerms })
    assertClean(visibleText(html).ours, 'no category words')
    assert.ok(visibleText(html).ours.includes('这个行业还没有品类词，请先填。'))
    const reminded = draftOf({ questions: draftOf().questions.map((item) => (item.index === 12 ? { ...item, notes: ['里面点名了 Vidyard。这道题对这家公司不计数，对别的公司照常计数'] } : item)) })
    assertClean(visibleText(sets({ draft: reminded })).ours, 'a reminder')
  })

  test('the work in the background shows how far it is and holds the buttons, and the errors stay in step two', () => {
    const job = { id: 'j', kind: 'make', status: 'running', done: 7, total: 15, error: null, result: null }
    const markup = sets({ draft: null, job })
    assert.match(markup, /正在生成，已经有 7 道，共 15 道/)
    assert.match(markup, /<button type="button" class="button button-main" disabled="">生成题目/)
    assert.doesNotMatch(sets({ draft: null }), /正在生成/)
    const failed = sets({ draft: null, draftMessage: '第一档有 2 道题意思重复，请点“换一道”。' })
    assert.match(failed, /role="alert">第一档有 2 道题意思重复/)
    assert.match(sets({ message: '' }), /<textarea rows="2">/)
  })

  test('15 questions can be pasted, and a draft that exists is replaced only after a second click', () => {
    const empty = sets({ draft: null })
    assert.match(empty, /自己写的题，一行一道，按第一档 5 道、第二档 5 道、第三档 5 道的顺序/)
    assert.match(empty, /<button type="button" class="button" disabled="">用我写的题做草稿</)
    assert.match(empty, /<details class="log" open="">/)
    assert.match(sets(), /用我写的题做草稿/)
    assert.doesNotMatch(sets(), /确定，换掉现在的草稿/)
    assertClean(visibleText(empty).all, 'the box to paste')
  })

  test('a draft can be approved only when every check passed', () => {
    assert.match(sets(), /<button type="button" class="button button-main">批准并锁定</)
    const broken = draftOf({ ready: false, problems: ['第 1 档有 4 道题，需要 5 道。'] })
    const markup = sets({ draft: broken })
    assert.match(markup, /<button type="button" class="button button-main" disabled="">批准并锁定</)
    assert.match(markup, /还有 \d+ 道题没通过/)
    assert.doesNotMatch(sets(), /还有 \d+ 道题没通过/)
  })

  test('a draft can be made only from a list of competitors that was reviewed', () => {
    assert.match(sets({ draft: null }), /<button type="button" class="button button-main">生成题目，大约 1 到 2 分钟</)
    const waiting = sets({ draft: null, competitors: { ...LIST, status: 'candidates', selected: [], reviewed_by: null, reviewed_at: null } })
    assert.match(waiting, /<button type="button" class="button button-main" disabled="">生成题目，大约 1 到 2 分钟</)
    assert.match(waiting, /请先保存竞品名单/)
  })

  test('a new draft can replace the current one, only after a list of competitors was reviewed, and the log says so', () => {
    assert.match(sets(), /<button type="button" class="button">按新的竞品名单重新生成</)
    const waiting = sets({ competitors: { ...LIST, status: 'candidates', selected: [], reviewed_by: null, reviewed_at: null } })
    assert.match(waiting, /<button type="button" class="button" disabled="">按新的竞品名单重新生成</)
    assert.doesNotMatch(sets({ draft: null }), /按新的竞品名单重新生成/)
    assertClean(visibleText(sets()).all, 'new draft button')
  })

  test('two names of one product are joined: the second is counted with the first and only the first can be kept', () => {
    const joined = sets({
      competitors: {
        ...LIST,
        aliases: { Reflectiz: ['Acme Guard'] },
        candidates: LIST.candidates.map((c) => ({ ...c, mentions_total: c.name === 'Reflectiz' ? 5 : c.mentions })),
      },
    })
    const text = visibleText(joined)
    assert.match(text.all, /和 Reflectiz 算同一个/)
    assert.match(text.all, /AI 提到 5 次/)
    assert.equal((joined.match(/是不是别的名字的另一种写法/g) ?? []).length, 3, 'a first name that has other names has no choice, the others have one')
    assert.equal((joined.match(/type="checkbox"/g) ?? []).length, 3, 'an alias has no box of its own')
    assertClean(text.all, 'joined names')
    assert.doesNotMatch(sets(), /算同一个/)
  })

  test('the questions are in three groups of five, with the kept competitors ticked, and the names of products are marked as not ours', () => {
    const markup = sets()
    for (const title of ['第一档：问整个行业', '第二档：具体场景', '第三档：找替代品']) assert.match(markup, new RegExp(title))
    assert.equal((markup.match(/换一道/g) ?? []).length, 15)
    assert.match(markup, /<input type="checkbox" checked=""\/?>\s*<span data-external="true">Reflectiz</)
    assert.doesNotMatch(markup, /<input type="checkbox" checked=""\/?>\s*<span data-external="true">Jscrambler</)
    assert.match(markup, /<textarea rows="2">Which tool is best for team 0/)
    assert.match(markup, /修改记录/)
    assert.match(visibleText(markup).all, /2026年12月2日.*anna\s*：改了一道题/)
  })

  const manyNames = (count, over = {}) => ({
    ...LIST, status: 'candidates', selected: [], reviewed_by: null, reviewed_at: null, ...over,
    candidates: Array.from({ length: count }, (_, i) => ({ name: `Tool ${String(i).padStart(2, '0')}`, mentions: i, source: 'answers', ...(over.each ?? {}) })),
  })

  test('the names are in one row each, the most named first, twenty at first and a button for more', () => {
    const markup = sets({ competitors: manyNames(45) })
    const order = [...markup.matchAll(/<span data-external="true">(Tool \d\d)<\/span>/g)].map((m) => m[1])
    assert.equal(order.length, 20)
    assert.equal(order[0], 'Tool 44')
    assert.equal(order[19], 'Tool 25')
    assert.match(markup, /再显示 20 个/)
    assert.equal((markup.match(/<li style="display:flex/g) ?? []).length, 20, 'one row for each name, with its box, count, choice and remove')
    assert.match(markup, /<li style="display:flex[^"]*"><label class="check"><input type="checkbox"\/>?<span data-external="true">Tool 44<\/span><\/label><span class="hint">AI 提到 44 次<\/span><label class="inline-field">是不是别的名字的另一种写法？<select>[\s\S]*?<\/select><\/label><button type="button" class="link-button">删掉<\/button><\/li>/)
    assert.doesNotMatch(sets({ competitors: manyNames(15) }), /再显示/)
    assert.match(sets({ competitors: manyNames(21) }), /再显示 1 个/)
    assertClean(visibleText(markup).ours, 'many names')
  })

  test('the AI suggestions are pre selected with a short reason, and a saved choice is not moved by them', () => {
    const hint = (direct, extra = {}) => ({ suggestion: { direct, reason: direct ? '' : '这是写代码的工具，不是产品管理软件', same_as: null, ...extra } })
    const list = {
      ...LIST, status: 'candidates', selected: [], reviewed_by: null, reviewed_at: null,
      candidates: [
        { name: 'Jira', mentions: 9, source: 'answers', ...hint(true) },
        { name: 'Jira Software', mentions: 4, source: 'answers', ...hint(true, { same_as: 'Jira' }) },
        { name: 'VS Code', mentions: 3, source: 'answers', ...hint(false) },
      ],
    }
    const markup = sets({ competitors: list })
    assert.match(markup, /AI 已经帮你预先选好了，你只需要检查一遍，然后保存。/)
    assert.match(markup, /<input type="checkbox" checked=""\/?><span data-external="true">Jira<\/span>/)
    assert.doesNotMatch(markup, /<input type="checkbox" checked=""\/?><span data-external="true">VS Code</)
    assert.match(markup, /这是写代码的工具，不是产品管理软件/)
    assert.match(markup, /和 <span data-external="true">Jira<\/span> 算同一个。/)
    assert.doesNotMatch(markup, /<input type="checkbox"[^>]*\/?><span data-external="true">Jira Software</)
    assertClean(visibleText(markup).ours, 'with suggestions')
    // The same names after a person decided: the saved choice wins and the sentence is gone.
    const decided = {
      ...list, status: 'approved', selected: ['VS Code'], reviewed_by: 'anna', reviewed_at: '2026-12-02T10:00:00Z',
      candidates: list.candidates.map((c) => ({ ...c, decided: true })),
    }
    const after = sets({ competitors: decided })
    assert.doesNotMatch(after, /AI 已经帮你预先选好了/)
    assert.match(after, /<input type="checkbox" checked=""\/?><span data-external="true">VS Code</)
    assert.doesNotMatch(after, /<input type="checkbox" checked=""\/?><span data-external="true">Jira</)
    assert.doesNotMatch(after, /这是写代码的工具/)
    assert.doesNotMatch(after, /算同一个/)
  })

  test('a name added by hand says so and is not counted as named by the AI', () => {
    const list = { ...LIST, candidates: [{ name: 'Acme Guard', mentions: 0, source: 'manual' }, { name: 'Reflectiz', mentions: 4, source: 'answers' }] }
    const text = visibleText(sets({ competitors: list })).all
    assert.match(text, /Acme Guard 手动添加/)
    assert.match(text, /Reflectiz AI 提到 4 次/)
    assert.doesNotMatch(text, /AI 提到 0 次/)
  })

  test('the words of states, kinds, jobs and the log are plain', () => {
    for (const text of [...Object.values(STATE_TEXT), ...Object.values(KIND_TEXT), ...Object.values(JOB_TEXT), stateText('x'), kindText('x')]) {
      assertClean(text, text)
    }
    for (const line of LOG) assertClean(logText(line), line.event)
    assertClean(logText({ event: 'cap_stop' }), 'cap')
  })

  test('moments and money are shown the way a person reads them', () => {
    assert.match(moment('2026-11-30T20:05:00Z'), /^2026年11月30日/)
    assert.equal(moment(''), '')
    assert.equal(moment('nonsense'), '')
    assert.equal(dollars('0.0156'), '$0.0156')
    assert.equal(dollars(12), '$12.00')
    assert.equal(dollars(null), '')
    assertClean(moment('2026-11-30T20:05:00Z'), 'moment')
  })
})


describe('the tracking page', () => {
  const noop = () => {}
  const handlers = new Proxy({}, { get: () => noop })
  const ROUND = {
    id: 'r1', seq: 1, kind: 'baseline', status: 'done', error_reason: null,
    summary: { mentions: 9, answers: 87, rate: 0.1034, low: 0.05, high: 0.17, seconds: 410, cost_usd: '0.19', model_versions: ['gemini-3.5-flash-001'], groups: { free_check: { mentions: 2, answers: 42, rate: 0.0476, low: 0.01, high: 0.14 }, customer: { mentions: 7, answers: 45, rate: 0.1556, low: 0.07, high: 0.27 } } },
  }
  const questions = (draftState) =>
    Array.from({ length: 30 }, (_, index) => ({
      index, origin: index < 15 ? 'category' : 'customer', tier: 1 + Math.floor((index % 15) / 5), question: `Which tool is best for team ${index}?`, skipped: index === 14, issues: [],
    })).map((q) => ({ ...q, ...(draftState ?? {}) }))
  const STATE = {
    company: { company_name: 'Feroot Security', domain: 'feroot.com' },
    category: { ready: true, category_id: 'web', category_name: 'Web Script Monitoring', version: 5 },
    facts: 5,
    competitors: { status: 'approved', reviewed_by: 'anna', reviewed_at: '2026-12-02T10:00:00Z', selected: ['Reflectiz'], aliases: {}, candidates: [{ name: 'Reflectiz', mentions: 3, source: 'category list' }] },
    draft: null, reviews: [], active: null, rounds: [], baseline: null, next_round: { can_start: false, reason: '请先批准题目。' }, gap_days: 2, engine: 'vertex_gemini',
  }
  const panel = (over = {}, props = {}) => renderToStaticMarkup(createElement(TrackingPanel, { state: { ...STATE, ...over }, busy: false, message: '', shown: null, handlers, ...props }))
  const DRAFT = { version: 1, revision: 0, ready: true, problems: [], counts: { 1: 5, 2: 5, 3: 5 }, questions: questions() }
  const BASELINE = {
    locked_at: '2026-12-04T10:00:00Z', round_ids: ['r1', 'r2'],
    meta: { set_version: 1, engine: 'vertex_gemini', model_versions: { round_1: ['m-1'], round_2: ['m-1'] }, same_model_versions: true, round_dates: { round_1: '2026-12-02T10:00:00Z', round_2: '2026-12-04T10:00:00Z' } },
    summary: {
      combined: { mentions: 15, answers: 174, rate: 0.0862, low: 0.04, high: 0.14 },
      groups: { free_check: { mentions: 4, answers: 84, rate: 0.0476, low: 0.02, high: 0.11 }, customer: { mentions: 11, answers: 90, rate: 0.1222, low: 0.06, high: 0.21 } }, round_1: { rate: 0.1034 }, round_2: { rate: 0.069 },
      difference: { rate_points: 3.4, mentions: 3, larger_round: 1 }, per_question: [{ question: 0, mentions: 1, answers: 6 }],
    },
  }

  test('the brand check is plain in every state', () => {
    const done = {
      id: 'c1', status: 'done', tone: 'neutral', tone_reason: 'The answers give facts and some limits.', cost_usd: '0.0123', calls: 7, error: null,
      created_at: '2026-12-06T10:00:00Z', finished_at: '2026-12-06T10:01:00Z',
      answers: [
        {
          question: 'What is Feroot Security and who is it for?', answer_text: 'Feroot Security is a security platform (for retailers).', model_version: 'gemini-test',
          citations: ['https://feroot.com/pricing', 'https://feroot.com/pricing'],
          claims: [
            { claim: 'It was founded in 2019', quote: 'founded in 2019', verdict: 'not_in_library', fact_field: null, reason: 'No fact covers it.' },
            { claim: 'It has a free plan', quote: 'free plan', verdict: 'contradicts', fact_field: 'pricing', reason: 'A fact says paid only.' },
            { claim: 'It has script control', quote: 'script control', verdict: 'consistent', fact_field: 'what_it_does', reason: 'A fact says this.' },
          ],
        },
        { question: 'What are the pros and cons of Feroot Security?', answer_text: 'Fine.', model_version: 'gemini-test', citations: [], claims: [] },
      ],
    }
    const states = {
      'not loaded': null,
      'no check yet': { checks: [], limit_per_day: 5 },
      'a check is running': { checks: [{ ...done, status: 'running', answers: [], tone: null }], limit_per_day: 5 },
      'a failed check': { checks: [{ ...done, status: 'failed', answers: [], tone: null, error: '今天的品牌体检次数用完了。请明天再试。' }], limit_per_day: 5 },
      'a finished check and an older one': { checks: [done, { ...done, id: 'c0', tone: 'negative' }], limit_per_day: 5 },
    }
    for (const [name, brand] of Object.entries(states)) {
      const text = visibleText(panel({}, { brand })).ours
      assertClean(text, `brand check: ${name}`)
    }
    const shown = visibleText(panel({}, { brand: states['a finished check and an older one'] })).ours
    for (const word of ['做一次品牌体检', '和事实库一致 1 条，矛盾 1 条，事实库里没有 1 条', '和事实库矛盾', '事实库里缺这些', '看 AI 的原话', '整体语气', '用到的网页']) assert.ok(shown.includes(word), word)
  })

  test('the brand check puts the contradictions first, sums up the missing facts and shows the raw answer as Markdown', () => {
    const answer = (text, claims) => ({ question: 'What is Feroot Security?', answer_text: text, model_version: 'm', citations: [], claims })
    const check = {
      id: 'c1', status: 'done', tone: 'positive', tone_reason: 'Fine.', cost_usd: '0.01', calls: 3, error: null, created_at: '2026-12-06T10:00:00Z',
      answers: [answer('## Overview\n\nIt is a **security** tool.', [
        { claim: 'It was founded in 2019', verdict: 'not_in_library', reason: '' },
        { claim: 'It has a plan called Team', verdict: 'not_in_library', reason: '' },
        { claim: 'It has a free plan', verdict: 'contradicts', reason: 'A fact says paid only.' },
      ])],
    }
    const html = renderToStaticMarkup(createElement(TrackingPanel, { state: STATE, busy: false, message: '', shown: null, handlers: { goFacts: () => {} }, brand: { checks: [check], limit_per_day: 5 } }))
    assert.ok(!html.includes('##') && !html.includes('**'), 'the raw answer must be shown as Markdown')
    assert.match(html, /<h3><span><span data-external="true">Overview<\/span>/)
    assert.match(html, /<strong><span data-external="true">security<\/span><\/strong>/)
    assert.ok(html.indexOf('和事实库矛盾') < html.indexOf('事实库里缺这些'), 'contradictions come first')
    assert.match(html, /notice notice-bad/)
    assert.equal((html.match(/事实库里缺这些/g) ?? []).length, 1)
    assert.ok(html.includes('去补事实'))
    assert.ok(html.includes('<details class="log">'), 'the raw answer is folded away')
    assert.ok(!/<details class="log" open=""><summary>看 AI 的原话/.test(html))
  })

  test('every state is plain', () => {
    const states = {
      'no category set': { category: { ready: false, reason: 'Run the free check for this website first, so we know its kind of product.' } },
      'no competitors yet': { competitors: null },
      'competitors not confirmed': { competitors: { ...STATE.competitors, status: 'candidates' } },
      'a draft': { draft: DRAFT },
      'a draft with problems': { draft: { ...DRAFT, ready: false, problems: ['第 16 题和行业里的一道题重复了。'] } },
      'locked questions and a running round': { active: { version: 1, approved_by: 'anna', approved_at: '2026-12-02T10:00:00Z' }, rounds: [{ ...ROUND, status: 'running', summary: {} }], next_round: { can_start: false, reason: '第一轮还没做完。' } },
      'a failed round': { active: { version: 1, approved_by: 'anna', approved_at: '2026-12-02T10:00:00Z' }, rounds: [{ ...ROUND, status: 'failed', error_reason: '这一轮试了好几次都没做完。请稍后再试。', summary: {} }] },
      'two rounds and a locked baseline': { active: { version: 1, approved_by: 'anna', approved_at: '2026-12-02T10:00:00Z' }, rounds: [ROUND, { ...ROUND, id: 'r2', seq: 2 }], baseline: BASELINE },
    }
    const locked = { active: { version: 2 }, baseline: BASELINE, rounds: [ROUND, { ...ROUND, id: 'r2', seq: 2 }] }
    const ON = { started: true, state: 'active', weekday: 0, hour: 9, timezone: 'America/Toronto', next_run: '2026-12-07T14:00:00Z', parallel_until: null }
    const WEEK = { ...ROUND, id: 'w1', seq: 1, kind: 'weekly' }
    states['weekly tracking not started'] = { ...locked, schedule: { started: false, can_start: true, default: { weekday: 0, hour: 9, timezone: 'America/Toronto' } } }
    states['weekly tracking on with a round'] = { ...locked, schedule: ON, rounds: [...locked.rounds, WEEK] }
    states['weekly tracking paused'] = { ...locked, schedule: { ...ON, state: 'paused', next_run: null } }
    states['a week that was not run'] = {
      ...locked, schedule: ON,
      rounds: [...locked.rounds, { ...WEEK, status: 'skipped', summary: {}, error_reason: '这个客户这个月的调用已到上限，所以这周没做。' }],
    }
    states['a round with a changed model'] = { ...locked, schedule: ON, rounds: [...locked.rounds, { ...WEEK, summary: { ...WEEK.summary, model_changed: true } }] }
    states['the old questions run next to the new ones'] = {
      ...locked, schedule: { ...ON, parallel_until: '2027-01-04T14:00:00Z' },
      rounds: [...locked.rounds, WEEK], previous: { version: 1, rounds: [{ ...WEEK, id: 'w0' }], baseline: BASELINE },
    }
    const roll = (rate) => ({ rate, low: rate / 2, high: rate * 1.6, mentions: 5, answers: 90, questions: 29 })
    const cmp = (verdict, low, high) => ({ rolling_rate: 0.3, baseline_rate: 0.2, difference: 0.1, low, high, verdict })
    const TREND = {
      state: 'mentioned', threshold: 0.05, window: 4, set_version: 1, waiting_for_baseline: false, set_changes: [], milestones: [],
      baseline_difference: { rate_points: 3.4 }, per_question: [{ question: 0, mentions: 2, answers: 12 }],
      series: [1, 2, 3].map((n) => ({ round_id: `w${n}`, seq: n, set_version: 1, finished_at: `2026-12-0${n}T10:00:00Z`, rolling: roll(0.1 * n), baseline_rate: 0.2, baseline_low: 0.1, baseline_high: 0.3, model_changed: n === 2 })),
      latest: { rounds_in_window: 3, groups: { all: { rolling: roll(0.3), comparison: cmp('Up, beyond normal wobble', 0.02, 0.18) }, free_check: { rolling: roll(0.2), comparison: cmp('Within normal wobble', -0.05, 0.1) }, customer: { rolling: roll(0.1), comparison: cmp('Down, beyond normal wobble', -0.2, -0.03) } } },
    }
    states['a trend that is up'] = { ...locked, trend: TREND }
    states['a trend with a changed set'] = { ...locked, trend: { ...TREND, set_changes: [{ set_version: 2, at: '2026-12-02T10:00:00Z' }], series: TREND.series.map((p, i) => ({ ...p, set_version: i < 1 ? 1 : 2 })) } }
    states['not yet mentioned with milestones'] = {
      ...locked,
      trend: { ...TREND, state: 'not_yet_mentioned', milestones: [{ question: 4, text: 'Which tool (really)?', status: 'First seen, watching' }, { question: 7, text: 'Another?', status: 'Seen again' }] },
    }
    states['a trend with one point and a new baseline to come'] = { ...locked, trend: { ...TREND, waiting_for_baseline: true, series: TREND.series.slice(0, 1), latest: { rounds_in_window: 1, groups: { all: { rolling: roll(0.3) } } } } }
    for (const [name, over] of Object.entries(states)) assertClean(visibleText(panel(over)).ours, name)
    assertClean(visibleText(panel({}, { message: '第二轮可以从 12月4日开始。' })).ours, 'a refusal')
  })

  test('the questions are 15 fixed ones and 15 that can be changed, and a question that names the customer says it is not asked', () => {
    const markup = panel({ draft: DRAFT })
    assert.equal((markup.match(/换一道/g) ?? []).length, 15)
    assert.match(markup, /这道题里有客户的名字，所以不问。/)
    assert.match(markup, /<button type="button" class="button button-main">批准并锁定</)
    assert.match(panel({ draft: { ...DRAFT, ready: false, problems: ['x'] } }), /<button type="button" class="button button-main" disabled="">批准并锁定</)
  })

  test('a draft can be made only with a kind of product, confirmed competitors and three facts', () => {
    assert.match(panel(), /<button type="button" class="button button-main">生成草稿</)
    assert.match(panel({ facts: 2 }), /<button type="button" class="button button-main" disabled="">生成草稿</)
    assert.match(panel({ facts: 2 }), /请先添加至少 3 条产品事实。/)
    assert.match(panel({ competitors: { ...STATE.competitors, status: 'candidates' } }), /请先保存这个客户的竞品名单。/)
    assert.match(panel({ category: { ready: false, reason: '请先给这个网站做一次免费诊断，这样才知道它属于哪个行业。' } }), /disabled="">生成草稿</)
  })

  test('the second round waits for its date and the baseline shows the combined rate, the range and the wobble', () => {
    const waiting = visibleText(panel({ active: { version: 1 }, rounds: [ROUND], next_round: { can_start: false, reason: '第二轮可以从 12月4日开始。' } })).all
    assert.match(waiting, /开始第二轮/)
    assert.match(waiting, /第二轮可以从 12月4日开始。/)
    assert.match(waiting, /87 个回答里有 9 个提到了公司，占 10\.3%。正常范围是 5% 到 17%。/)
    const locked = visibleText(panel({ active: { version: 1 }, rounds: [ROUND, { ...ROUND, id: 'r2', seq: 2 }], baseline: BASELINE })).all
    assert.match(locked, /基线已锁定/)
    assert.match(locked, /174 个回答里有 15 个提到了公司，占 8\.6%。正常范围是 4% 到 14%。/)
    assert.match(locked, /和免费诊断相同的 15 道题：84 个回答里有 4 个提到了公司，占 4\.8%。正常范围是 2% 到 11%。/)
    assert.match(locked, /为这个客户写的 15 道题：90 个回答里有 11 个提到了公司/)
    assert.match(waiting, /和免费诊断相同的 15 道题：42 个回答里有 2 个提到了公司/)
    assert.match(locked, /两轮差了 3\.4 个百分点，这就是我们测到的正常起伏。/)
    assert.doesNotMatch(locked, /开始第(一|二)轮/)
  })

  test('the raw answers can be opened, with the question and the answer marked as not ours', () => {
    const shown = { round: ROUND, answers: [{ question_index: 0, sample: 1, question: 'Which tool?', answer_text: 'Try Reflectiz (really).', is_hit: false }] }
    const markup = panel({ active: { version: 1 }, rounds: [ROUND] }, { shown })
    assert.match(markup, /收起回答/)
    assert.match(markup, /<span data-external="true">Try Reflectiz/)
    assert.match(visibleText(markup).ours, /第 1 题，第 1 个回答。没提到公司。/)
  })

  test('a failed round can be tried again', () => {
    const markup = panel({ active: { version: 1 }, rounds: [{ ...ROUND, status: 'failed', error_reason: 'x', summary: {} }] })
    assert.match(markup, /这一轮再试一次/)
    assert.doesNotMatch(panel({ active: { version: 1 }, rounds: [ROUND] }), /这一轮再试一次/)
  })

  test('the weekly panel starts, pauses and resumes the tracking and says when two sets run', () => {
    const locked = { active: { version: 2 }, baseline: BASELINE, rounds: [ROUND, { ...ROUND, id: 'r2', seq: 2 }] }
    const on = { started: true, state: 'active', weekday: 0, hour: 9, timezone: 'America/Toronto', next_run: '2026-12-07T14:00:00Z', parallel_until: null }
    assert.doesNotMatch(panel({ ...locked, schedule: undefined }), /每周追踪/)
    assert.doesNotMatch(panel({ active: { version: 1 }, rounds: [], schedule: { started: false, can_start: false, default: on } }), /开始每周追踪/)
    assert.match(panel({ ...locked, schedule: { started: false, can_start: true, default: on } }), /<button type="button" class="button button-main">开始每周追踪</)
    const running = visibleText(panel({ ...locked, schedule: on })).all
    assert.match(running, /每周追踪开着。下一轮开始于/)
    assert.match(running, /暂停每周追踪/)
    assert.match(running, /现在就做这一周/)
    const paused = visibleText(panel({ ...locked, schedule: { ...on, state: 'paused', next_run: null } })).all
    assert.match(paused, /每周追踪暂停了/)
    assert.match(paused, /重新开始/)
    assert.doesNotMatch(paused, /暂停每周追踪/)
    const both = visibleText(panel({ ...locked, schedule: { ...on, parallel_until: '2027-01-04T14:00:00Z' }, previous: { version: 1, rounds: [], baseline: BASELINE } })).all
    assert.match(both, /旧题会和新题一起再跑到/)
    assert.match(both, /花费是平时的两倍/)
  })

  test('the trend says up, down or within in the words of the plan, and shows first mentions only when nothing was mentioned at the start', () => {
    const roll = { rate: 0.3, low: 0.2, high: 0.4 }
    const group = (verdict) => ({ rolling: roll, comparison: { rolling_rate: 0.3, baseline_rate: 0.1, difference: 0.2, low: 0.1, high: 0.3, verdict } })
    const trend = (state, extra = {}) => ({
      state, threshold: 0.05, window: 4, set_version: 1, waiting_for_baseline: false, set_changes: [], milestones: [], baseline_difference: { rate_points: 3.4 }, per_question: [],
      series: [{ round_id: 'a', seq: 1, set_version: 1, finished_at: '2026-12-07T10:00:00Z', rolling: roll, baseline_rate: 0.1, model_changed: true }],
      latest: { rounds_in_window: 1, groups: { all: group('Up, beyond normal wobble'), free_check: group('Within normal wobble'), customer: group('Down, beyond normal wobble') } }, ...extra,
    })
    const text = visibleText(panel({ trend: trend('mentioned') })).all
    assert.match(text, /全部题目：\s*上升，超出了正常起伏。/)
    assert.match(text, /和免费诊断相同的 15 道题：\s*在正常起伏以内。/)
    assert.match(text, /为这个客户写的 15 道题：\s*下降，超出了正常起伏。/)
    assert.match(text, /基线的两轮差了 3\.4 个百分点/)
    assert.doesNotMatch(text, /第一次被提到/)
    const waiting = visibleText(panel({ trend: trend('not_yet_mentioned', { milestones: [{ question: 4, text: 'Which tool?', status: 'First seen, watching' }] }) })).all
    assert.match(waiting, /还没被提到。/)
    assert.match(waiting, /第 5 题：第一次出现，继续观察。/)
    assert.match(visibleText(panel({ trend: trend('mentioned', { series: [] }) })).all, /图表要等第一轮每周追踪做完才有。/)
  })

  test('with fewer than three weekly points there is no chart, only the numbers and a sentence', () => {
    const roll = { rate: 0.3, low: 0.2, high: 0.4 }
    const point = (n) => ({ round_id: `p${n}`, seq: n, set_version: 1, finished_at: `2026-12-0${n}T10:00:00Z`, rolling: roll, baseline_rate: 0.1, model_changed: false })
    const group = { rolling: roll, comparison: { rolling_rate: 0.3, baseline_rate: 0.1, difference: 0.2, low: 0.1, high: 0.3, verdict: 'Within normal wobble' } }
    const trend = (n) => ({
      state: 'mentioned', threshold: 0.05, window: 4, set_version: 1, waiting_for_baseline: false, set_changes: [], milestones: [], baseline_difference: { rate_points: 3.4 }, per_question: [],
      series: Array.from({ length: n }, (_, i) => point(i + 1)), latest: { rounds_in_window: n, groups: { all: group, free_check: group, customer: group } },
    })
    const one = panel({ trend: trend(1) })
    assert.match(visibleText(one).all, /再测 2 周就能看到趋势线。/)
    assert.doesNotMatch(one, /<svg/)
    assert.match(visibleText(one).all, /滚动比例是 30%/)
    assert.match(visibleText(panel({ trend: trend(2) })).all, /再测 1 周就能看到趋势线。/)
    const three = panel({ trend: trend(3) })
    assert.match(three, /<svg/)
    assert.doesNotMatch(visibleText(three).all, /再测/)
    assertClean(visibleText(one).ours, 'one point')
  })
})
