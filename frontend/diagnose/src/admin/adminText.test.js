// Keeps the approval page readable for people who are not technical. It renders the real components with data shaped like
// the answers of the backend, reads every piece of text a visitor can see, and fails when our own text breaks the rules
// in CLAUDE.md: no ( ) [ ] { }, no dashes, no vertical bars, no slash used to separate things, none of the internal words.
// The words of the draft itself, the titles of tasks and the reasons of the planner are not interface text: they are the
// document under review, or words from the plan. They are marked data-external and are left out of this check.
import { after, before, describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { startRenderer, visibleText } from '../testSupport/pageText.js'
import { JOB_TEXT, KIND_TEXT, STATE_TEXT, dollars, factError, kindText, logText, moment, stateText } from './words.js'

const FORBIDDEN_CHARACTERS = /[()[\]{}|—–−]/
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
    draft: null, version: 1, versions: [], task: { status: 'proposed', has_draft: false, can_write: false, write_blocked: 'Add at least 5 facts about the product before writing a draft.' },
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
    const text = visibleText(page(detail(), { message: 'Someone saved a newer copy of this draft. Please reload the page and look again.' })).ours
    assertClean(text, 'error')
    assert.match(text, /newer copy/)
  })

  test('the claims without a fact are marked in the text and the missing facts are listed at the top', () => {
    const markup = page(detail())
    assert.match(markup, /<span data-external="true" class="mark mark-claim">It costs 99 dollars a month<\/span>/)
    assert.match(markup, /mark mark-needed/)
    assert.ok(markup.indexOf('Facts we still need') < markup.indexOf('The draft'))
    assert.match(markup, /SOC 2 status/)
  })

  test('the decision buttons are shown only while the draft waits for a decision', () => {
    assert.match(page(CASES['a draft that waits for a decision']), /Approve this draft/)
    for (const label of ['an approved draft', 'a rejected draft', 'a task with no draft that can be written']) {
      assert.doesNotMatch(page(CASES[label]), /Approve this draft/, label)
    }
    assert.match(page(CASES['a task with no draft that can be written']), /Write a draft/)
    assert.doesNotMatch(page(CASES['a draft being written']), /Write a draft/)
  })

  test('a failed task can be tried again and a task with too few facts says why instead of offering to write', () => {
    assert.match(page(CASES['a draft that failed to write']), /Try again/)
    assert.doesNotMatch(page(CASES['a draft that failed to write']), /There is no draft for this task/)
    const blocked = page(CASES['a task that cannot be written for lack of facts'])
    assert.match(blocked, /Add at least 5 facts about the product before writing a draft\./)
    assert.doesNotMatch(blocked, /Write a draft/)
    assert.doesNotMatch(page(CASES['a draft that waits for a decision']), /Try again/)
  })

  test('the publish button shows only for an approved draft and only with a site connected', () => {
    assert.match(page(CASES['an approved draft with a site connected']), /Publish to WordPress/)
    assert.match(page(CASES['an approved draft that failed to publish']), /Publish to WordPress/)
    for (const label of ['an approved draft with no site', 'an approved draft being published', 'a published draft', 'a draft that waits for a decision', 'a rejected draft']) {
      assert.doesNotMatch(page(CASES[label]), /Publish to WordPress/, label)
    }
    assert.match(page(CASES['an approved draft with no site']), /Connect a WordPress site/)
  })

  test('a published draft shows the link to the post and the note about the schema', () => {
    const markup = page(CASES['a published draft'])
    assert.match(markup, /href="https:\/\/example.com\/\?p=101"/)
    assert.match(markup, /SEO plugin/)
  })

  test('the edit button is shown for a draft that can still change and not after the decision', () => {
    assert.match(page(CASES['a draft that waits for a decision']), /Edit the text/)
    assert.doesNotMatch(page(CASES['an approved draft']), /Edit the text/)
  })

  test('the reason of a rejection and who decided are shown', () => {
    const text = visibleText(page(CASES['a rejected draft'])).all
    assert.match(text, /Rejected by founder/)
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
    { id: 'e', kind: 'comparison-page', title: 'Write a comparison page: Acme and Other', status: 'proposed', priority: 10, cost_estimate_usd: 0.3, has_draft: false, can_write: false, write_blocked: 'Add at least 5 facts about the product before writing a draft.' },
    { id: 'c', kind: 'comparison-page', title: 'Write a comparison page: Acme and Rival', status: 'awaiting_approval', priority: 40, cost_estimate_usd: 0.3, has_draft: true, can_write: false },
  ]
  const states = Object.keys(STATE_TEXT)
  const list = (props = {}) =>
    renderToStaticMarkup(createElement(TaskList, { tasks, jobs: [], states, filter: '', onFilter: noop, onOpen: noop, onWrite: noop, busyId: '', ...props }))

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
    assert.equal((list().match(/Write a draft/g) ?? []).length, 1)
    assert.equal((list().match(/Try again/g) ?? []).length, 1)
    assert.match(list(), /Add at least 5 facts/)
  })
})

describe('the other pages', () => {
  test('the token page and a bare draft are plain', () => {
    assertClean(visibleText(renderToStaticMarkup(createElement(TokenGate, { onToken: noop, error: '', checking: false }))).ours, 'token page')
    assertClean(visibleText(renderToStaticMarkup(createElement(TokenGate, { onToken: noop, error: 'That token is not right.', checking: false }))).ours, 'token error')
    assert.match(renderToStaticMarkup(createElement(Markdown, { text: '## Hi', claims: [] })), /<h3>/)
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
    assert.match(text, /Nov 30, 2026/)
    assert.equal((markup.match(/>Change</g) ?? []).length, 2)
    assert.equal((markup.match(/>Remove</g) ?? []).length, 2)
    assert.match(markup, /<span data-external="true"[^>]*>Plans start at 49 dollars/)
  })

  test('the voice is shown in its fields and the add button waits for a name, a fact and a source', () => {
    const markup = facts()
    assert.match(markup, /value="warm and direct"/)
    assert.match(markup, /value="team, plain"/)
    assert.match(markup, /value="synergy"/)
    assert.match(markup, /<button type="submit" class="button button-main" disabled="">Add the fact</)
    assert.match(facts({ facts: [], voice: null }), /There are no facts yet/)
    assert.match(facts({ facts: [], voice: null }), /No voice is saved yet/)
  })

  test('the approve button waits for the check while a claim has no fact, and not otherwise', () => {
    const waiting = page(CASES['a draft that waits for a decision'])
    assert.match(waiting, /I checked every highlighted claim/)
    assert.match(waiting, /<button type="button" class="button button-main" disabled="">Approve this draft</)
    const backed = page(CASES['a draft with every claim backed'])
    assert.doesNotMatch(backed, /I checked every highlighted claim/)
    assert.match(backed, /<button type="button" class="button button-main">Approve this draft</)
  })

  test('a draft with a missing fact marker cannot be approved, whatever else is ticked', () => {
    const markup = page(CASES['a draft that waits for a decision'])
    assert.match(markup, /Fill in or remove every missing fact before approving\./)
    assert.match(markup, /<button type="button" class="button button-main" disabled="">Approve this draft</)
    const clean = page(CASES['a draft with every claim backed'])
    assert.doesNotMatch(clean, /Fill in or remove every missing fact/)
    const markedSchema = page(detail({ draft: { ...DRAFT, body: 'Clean.', unsupported_claims: [], schema: '{"a": "[FACT NEEDED: price]"}' } }))
    assert.match(markedSchema, /Fill in or remove every missing fact/)
  })

  test('what the fact library says when it refuses is rewritten in plain words', () => {
    const REFUSALS = [
      'field is needed', 'value is needed', 'source is needed', 'added_by is needed', 'The brand voice is empty',
      'A word cannot be both used and avoided: synergy, team', 'use_words must be a list of words', 'We could not find this fact.',
      '[{"loc": ["body", "value"]}]', '',
    ]
    for (const refusal of REFUSALS) assertClean(factError(refusal), refusal)
    assert.equal(factError('source is needed'), 'Please fill in the source box.')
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
      handlers: { find: noop, saveCompetitors: noop, make: noop, edit: noop, remove: noop, regenerate: noop, approve: noop, discard: noop }, ...props,
    }))

  test('the question set page is plain in every state', () => {
    assertClean(visibleText(sets()).ours, 'a draft that is ready')
    const broken = draftOf({
      ready: false, counts: { 1: 4, 2: 5, 3: 5 }, problems: ['Tier 1 has 4 questions and needs 5.', 'Question 3 contains the product name Jscrambler.'],
      questions: draftOf().questions.map((item) => (item.index === 2 ? { ...item, issues: ['contains the product name Jscrambler'] } : item)),
    })
    assertClean(visibleText(sets({ draft: broken })).ours, 'a draft with problems')
    assertClean(visibleText(sets({ draft: null, reviews: [] })).ours, 'no draft')
    assertClean(visibleText(sets({ competitors: null, draft: null, categoryId: 'web' })).ours, 'no competitors yet')
    assertClean(visibleText(sets({ categories: [], categoryId: '' })).ours, 'no categories')
    assertClean(visibleText(sets({ message: 'Someone changed this draft. Please reload the page and look again.' })).ours, 'an error')
  })

  test('a draft can be approved only when every check passed', () => {
    assert.match(sets(), /<button type="button" class="button button-main">Approve and lock this set</)
    const broken = draftOf({ ready: false, problems: ['Tier 1 has 4 questions and needs 5.'] })
    const markup = sets({ draft: broken })
    assert.match(markup, /<button type="button" class="button button-main" disabled="">Approve and lock this set</)
    assert.match(markup, /You cannot approve yet/)
    assert.doesNotMatch(sets(), /You cannot approve yet/)
  })

  test('a draft can be made only from a list of competitors that was reviewed', () => {
    assert.match(sets({ draft: null }), /<button type="button" class="button button-main">Make a draft</)
    const waiting = sets({ draft: null, competitors: { ...LIST, status: 'candidates', selected: [], reviewed_by: null, reviewed_at: null } })
    assert.match(waiting, /<button type="button" class="button button-main" disabled="">Make a draft</)
    assert.match(waiting, /Review the competitors first/)
  })

  test('a new draft can replace the current one, only after a list of competitors was reviewed, and the log says so', () => {
    assert.match(sets(), /<button type="button" class="button">Make a new draft</)
    const waiting = sets({ competitors: { ...LIST, status: 'candidates', selected: [], reviewed_by: null, reviewed_at: null } })
    assert.match(waiting, /<button type="button" class="button" disabled="">Make a new draft</)
    assert.doesNotMatch(sets({ draft: null }), /Make a new draft/)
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
    assert.match(text.all, /Counted with Reflectiz ?\./)
    assert.match(text.all, /Named in 5 answers with the other ways of writing it\./)
    assert.equal((joined.match(/Same product as/g) ?? []).length, 3, 'a first name that has other names has no choice, the others have one')
    assert.equal((joined.match(/type="checkbox"/g) ?? []).length, 3, 'an alias has no box of its own')
    assertClean(text.all, 'joined names')
    assert.doesNotMatch(sets(), /Counted with/)
  })

  test('the questions are in three groups of five, with the kept competitors ticked, and the names of products are marked as not ours', () => {
    const markup = sets()
    for (const title of ['Group 1: general questions', 'Group 2: specific situations', 'Group 3: comparisons']) assert.match(markup, new RegExp(title))
    assert.equal((markup.match(/Ask for a new question/g) ?? []).length, 15)
    assert.match(markup, /<input type="checkbox" checked=""\/?>\s*<span data-external="true">Reflectiz</)
    assert.doesNotMatch(markup, /<input type="checkbox" checked=""\/?>\s*<span data-external="true">Jscrambler</)
    assert.match(markup, /<textarea rows="2">Which tool is best for team 0/)
    assert.match(markup, /Who did what/)
    assert.match(visibleText(markup).all, /Changed a question by anna on Dec 2, 2026/)
  })

  test('the words of states, kinds, jobs and the log are plain', () => {
    for (const text of [...Object.values(STATE_TEXT), ...Object.values(KIND_TEXT), ...Object.values(JOB_TEXT), stateText('x'), kindText('x')]) {
      assertClean(text, text)
    }
    for (const line of LOG) assertClean(logText(line), line.event)
    assertClean(logText({ event: 'cap_stop' }), 'cap')
  })

  test('moments and money are shown the way a person reads them', () => {
    assert.match(moment('2026-11-30T20:05:00Z'), /^Nov 30, 2026/)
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
    draft: null, reviews: [], active: null, rounds: [], baseline: null, next_round: { can_start: false, reason: 'Approve the questions first.' }, gap_days: 2, engine: 'vertex_gemini',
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

  test('every state is plain', () => {
    const states = {
      'no category set': { category: { ready: false, reason: 'Run the free check for this website first, so we know its kind of product.' } },
      'no competitors yet': { competitors: null },
      'competitors not confirmed': { competitors: { ...STATE.competitors, status: 'candidates' } },
      'a draft': { draft: DRAFT },
      'a draft with problems': { draft: { ...DRAFT, ready: false, problems: ['Question 16 repeats a question of the category.'] } },
      'locked questions and a running round': { active: { version: 1, approved_by: 'anna', approved_at: '2026-12-02T10:00:00Z' }, rounds: [{ ...ROUND, status: 'running', summary: {} }], next_round: { can_start: false, reason: 'The first round has not finished yet.' } },
      'a failed round': { active: { version: 1, approved_by: 'anna', approved_at: '2026-12-02T10:00:00Z' }, rounds: [{ ...ROUND, status: 'failed', error_reason: 'The round did not finish after several tries. Please try again later.', summary: {} }] },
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
      rounds: [...locked.rounds, { ...WEEK, status: 'skipped', summary: {}, error_reason: 'This customer is at the monthly limit for calls, so this week was not run.' }],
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
    assertClean(visibleText(panel({}, { message: 'The second round can start on December 4.' })).ours, 'a refusal')
  })

  test('the questions are 15 fixed ones and 15 that can be changed, and a question that names the customer says it is not asked', () => {
    const markup = panel({ draft: DRAFT })
    assert.equal((markup.match(/Ask for a new question/g) ?? []).length, 15)
    assert.match(markup, /This question names the customer, so it is not asked\./)
    assert.match(markup, /<button type="button" class="button button-main">Approve and lock these questions</)
    assert.match(panel({ draft: { ...DRAFT, ready: false, problems: ['x'] } }), /<button type="button" class="button button-main" disabled="">Approve and lock these questions</)
  })

  test('a draft can be made only with a kind of product, confirmed competitors and three facts', () => {
    assert.match(panel(), /<button type="button" class="button button-main">Make a draft</)
    assert.match(panel({ facts: 2 }), /<button type="button" class="button button-main" disabled="">Make a draft</)
    assert.match(panel({ facts: 2 }), /Add at least 3 facts about the product first\./)
    assert.match(panel({ competitors: { ...STATE.competitors, status: 'candidates' } }), /Confirm the competitors of this customer first\./)
    assert.match(panel({ category: { ready: false, reason: 'Run the free check for this website first, so we know its kind of product.' } }), /disabled="">Make a draft</)
  })

  test('the second round waits for its date and the baseline shows the combined rate, the range and the wobble', () => {
    const waiting = visibleText(panel({ active: { version: 1 }, rounds: [ROUND], next_round: { can_start: false, reason: 'The second round can start on December 4.' } })).all
    assert.match(waiting, /Start the second round/)
    assert.match(waiting, /The second round can start on December 4\./)
    assert.match(waiting, /AI mentioned the company in 9 of 87 answers, which is 10\.3%\. Normal range: 5% to 17%\./)
    const locked = visibleText(panel({ active: { version: 1 }, rounds: [ROUND, { ...ROUND, id: 'r2', seq: 2 }], baseline: BASELINE })).all
    assert.match(locked, /The baseline is locked/)
    assert.match(locked, /in 15 of 174 answers, which is 8\.6%\. Normal range: 4% to 14%\./)
    assert.match(locked, /The same 15 questions as the free check: mentioned in 4 of 84 answers, which is 4\.8%\. Normal range: 2% to 11%\./)
    assert.match(locked, /The 15 questions written for this customer: mentioned in 11 of 90 answers/)
    assert.match(waiting, /The same 15 questions as the free check: mentioned in 2 of 42 answers/)
    assert.match(locked, /The difference of 3\.4 points between the two rounds is the wobble we measured\./)
    assert.doesNotMatch(locked, /Start the (first|second) round/)
  })

  test('the raw answers can be opened, with the question and the answer marked as not ours', () => {
    const shown = { round: ROUND, answers: [{ question_index: 0, sample: 1, question: 'Which tool?', answer_text: 'Try Reflectiz (really).', is_hit: false }] }
    const markup = panel({ active: { version: 1 }, rounds: [ROUND] }, { shown })
    assert.match(markup, /Hide the answers/)
    assert.match(markup, /<span data-external="true">Try Reflectiz/)
    assert.match(visibleText(markup).ours, /Question 1, answer 1\. Does not mention the company\./)
  })

  test('a failed round can be tried again', () => {
    const markup = panel({ active: { version: 1 }, rounds: [{ ...ROUND, status: 'failed', error_reason: 'x', summary: {} }] })
    assert.match(markup, /Try this round again/)
    assert.doesNotMatch(panel({ active: { version: 1 }, rounds: [ROUND] }), /Try this round again/)
  })

  test('the weekly panel starts, pauses and resumes the tracking and says when two sets run', () => {
    const locked = { active: { version: 2 }, baseline: BASELINE, rounds: [ROUND, { ...ROUND, id: 'r2', seq: 2 }] }
    const on = { started: true, state: 'active', weekday: 0, hour: 9, timezone: 'America/Toronto', next_run: '2026-12-07T14:00:00Z', parallel_until: null }
    assert.doesNotMatch(panel({ ...locked, schedule: undefined }), /The weekly tracking/)
    assert.doesNotMatch(panel({ active: { version: 1 }, rounds: [], schedule: { started: false, can_start: false, default: on } }), /Start the weekly tracking/)
    assert.match(panel({ ...locked, schedule: { started: false, can_start: true, default: on } }), /<button type="button" class="button button-main">Start the weekly tracking</)
    const running = visibleText(panel({ ...locked, schedule: on })).all
    assert.match(running, /The weekly tracking is on\. The next round starts on/)
    assert.match(running, /Pause the weekly tracking/)
    assert.match(running, /Run this week now/)
    const paused = visibleText(panel({ ...locked, schedule: { ...on, state: 'paused', next_run: null } })).all
    assert.match(paused, /The weekly tracking is paused/)
    assert.match(paused, /Start it again/)
    assert.doesNotMatch(paused, /Pause the weekly tracking/)
    const both = visibleText(panel({ ...locked, schedule: { ...on, parallel_until: '2027-01-04T14:00:00Z' }, previous: { version: 1, rounds: [], baseline: BASELINE } })).all
    assert.match(both, /The old questions keep running next to the new ones until/)
    assert.match(both, /costs twice as much/)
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
    assert.match(text, /All the questions: Up, beyond normal wobble\./)
    assert.match(text, /The same 15 questions as the free check: Within normal wobble\./)
    assert.match(text, /The 15 questions written for this customer: Down, beyond normal wobble\./)
    assert.match(text, /two rounds of the baseline differed by 3\.4 points/)
    assert.doesNotMatch(text, /First mentions/)
    const waiting = visibleText(panel({ trend: trend('not_yet_mentioned', { milestones: [{ question: 4, text: 'Which tool?', status: 'First seen, watching' }] }) })).all
    assert.match(waiting, /Not yet mentioned\./)
    assert.match(waiting, /Question 5: First seen, watching\./)
    assert.match(visibleText(panel({ trend: trend('mentioned', { series: [] }) })).all, /The chart starts after the first weekly round\./)
  })
})
