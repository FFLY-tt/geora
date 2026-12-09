// The plain words of the admin page. Every text a person can read here follows the rules in CLAUDE.md, so they are
// kept in one place and checked by adminText.test.js.

export const STATE_TEXT = {
  proposed: '等着写稿',
  drafted: '稿子写好了',
  awaiting_approval: '等你决定',
  approved: '已批准',
  executed: '已发布',
  verified: '已核验',
  measured: '已测量',
  rejected: '已退回',
  failed: '没做成',
}

export const KIND_TEXT = {
  'pages-for-ai': '给 AI 看的页面',
  'comparison-page': '对比页',
  'list-inclusion': '进入榜单',
  'article-inclusion': '进入文章',
  'review-site-profile': '点评网站资料',
  'community-answer-draft': '社区回答',
  'ai-readability-fix': '让 AI 读得懂的修改',
}

export const JOB_TEXT = {
  queued: '排队中',
  running: '正在做',
  done: '做完了',
  failed: '没做成',
}

// Why a run of fix tickets left something out (backend/agent/fix_tickets.py).
export const SKIP_TEXT = {
  no_model: '没有模型，页面描述这次跳过。',
  not_usable: '模型写的页面描述没通过检查，这次跳过。',
  no_text: '页面上能读到的文字太少，页面描述这次跳过。',
  thin: '网站上能读到的内容太少，llms.txt 这次不出单。',
}

export const stateText = (state) => STATE_TEXT[state] ?? '进行中'
export const kindText = (kind) => KIND_TEXT[kind] ?? '任务'

/** A moment as a person reads it, for example "2026年11月30日 14:05". Empty when there is none. */
export function moment(iso) {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'short', hour12: false })
}

/** Money with two decimals, for the totals of the prospects page: $0.19, $0.38. */
export function cents(amount) {
  const number = Number(amount)
  return Number.isFinite(number) ? `$${number.toFixed(2)}` : ''
}

/** Money as a person reads it. Small amounts keep four digits so that a cent is not hidden. */
export function dollars(amount) {
  if (amount === null || amount === undefined || amount === '') return ''
  const number = Number(amount)
  if (!Number.isFinite(number)) return ''
  return `$${number < 1 ? number.toFixed(4) : number.toFixed(2)}`
}

const LOG_TEXT = {
  created: '任务建好了。',
  step_done: '一步做完了。',
  step_skipped: '这一步以前做过，这次没有重做。',
  step_failed: '一步没做成，会再试。',
  step_stopped: '一步被停下了。',
  draft_written: '稿子写好了。',
  draft_checked: '稿子对照事实检查过了。',
  draft_edited: '文字改过了，存成了新的一份。',
  content_changed: '任务更新了。',
  cap_stop: '这个月的花费到上限了，所以停下了。',
}

/** One plain sentence for a line of the task log. */
export function logText(line) {
  if (line.event === 'moved') return `任务现在的状态：${stateText(line.details?.to)}。`
  if (line.event === 'decided') return line.details?.decision === 'approved' ? '稿子已批准。' : '稿子已退回。'
  return LOG_TEXT[line.event] ?? '发生了一件事。'
}

/** The sentence a person sees when the fact library refuses something. The server words are short and technical, so they are rewritten here. */
export function factError(message) {
  const text = String(message ?? '')
  const missing = text.match(/^(\w+) is needed$/)
  if (missing) {
    const box = { field: '名称', value: '事实', source: '来源' }[missing[1]]
    return box ? `请填写“${box}”这一格。` : '请把每一格都填上。'
  }
  if (/brand voice is empty/i.test(text)) return '语气至少要填一格。'
  if (/cannot be both used and avoided/i.test(text)) return '有个词同时在两个列表里，请从其中一个删掉。'
  if (/must be a list of words/i.test(text)) return '请用逗号把词分开。'
  if (/could not find this fact/i.test(text)) return '这条事实已经没有了，请刷新页面。'
  return text && /[\u4e00-\u9fff]/.test(text) ? text : '没存成。请检查各格再试一次。'
}

export const PROSPECT_STATUS = { queued: '排队中', running: '诊断中', waiting_review: '等你批准这个行业的问题', done: '已完成', failed: '没做成' }
export const PROSPECT_LINK = { working: '有效', closed: '已关闭', expired: '已过期', failed: '无效，诊断没做成' }
export const PROSPECT_PROBLEM = {
  bad_address: '网址不对',
  unknown_kind: '这个行业还不能用',
  repeated: '清单里重复了，只会做第一个',
  limit_today: '今天这个 AI 的诊断次数已到上限',
}

/** One short sentence for a finished row: how the company does against its competitors, or how often AI mentioned it. */
export function prospectSentence(row) {
  if (row.status !== 'done' || !Number.isFinite(row.total) || !(row.total > 0)) return ''
  if (Number.isFinite(row.competitors) && row.competitors > 0) {
    const them = `${row.competitors} 个竞品里 ${row.competitors_mentioned} 个被提到`
    return row.mentions > 0 ? `${them}，你也被提到了` : `${them}，你没有`
  }
  return row.mentions > 0 ? `${row.total} 个回答里有 ${row.mentions} 个提到了你` : `${row.total} 个回答里没有一个提到你`
}
