import { useState } from 'react'
import { External } from './Markdown'
import { moment } from './words'

const EMPTY = { field: '', value: '', source: '' }
const words = (list) => (list ?? []).join(', ')
const splitWords = (text) => text.split(',').map((word) => word.trim()).filter(Boolean)

/** The facts of one company and its brand voice. A draft may only say what a fact here supports. */
export default function FactsPanel({ facts, voice, onSaveFact, onRemoveFact, onSaveVoice, busy }) {
  const [form, setForm] = useState(EMPTY)
  const [editing, setEditing] = useState(false)
  const [removing, setRemoving] = useState('')
  const [tone, setTone] = useState(voice?.tone ?? '')
  const [use, setUse] = useState(words(voice?.use_words))
  const [avoid, setAvoid] = useState(words(voice?.avoid_words))
  const [example, setExample] = useState(voice?.example ?? '')
  const set = (key) => (event) => setForm({ ...form, [key]: event.target.value })

  const edit = (fact) => {
    setForm({ field: fact.field, value: fact.value, source: fact.source })
    setEditing(true)
  }
  const clear = () => {
    setForm(EMPTY)
    setEditing(false)
  }
  const save = async (event) => {
    event.preventDefault()
    if (await onSaveFact(form)) clear()
  }
  const remove = async (field) => {
    await onRemoveFact(field)
    setRemoving('')
  }

  return (
    <section className="panel" aria-label="事实">
      <h2>公司的事实</h2>
      <p className="hint">稿子里只能写这里有事实支持的话。每条事实都要有来源。至少要有 5 条事实才能写稿。</p>
      {facts.length === 0 ? (
        <p className="hint">还没有事实。</p>
      ) : (
        <table className="fact-table">
          <thead>
            <tr>
              <th scope="col">名称</th>
              <th scope="col">事实</th>
              <th scope="col">来源</th>
              <th scope="col">上次核对</th>
              <th scope="col">操作</th>
            </tr>
          </thead>
          <tbody>
            {facts.map((fact) => (
              <tr key={fact.field}>
                <td>
                  <External>{fact.field}</External>
                </td>
                <td>
                  <External>{fact.value}</External>
                </td>
                <td>
                  <External>{fact.source}</External>
                </td>
                <td>{moment(fact.checked_at)}</td>
                <td>
                  {removing === fact.field ? (
                    <span className="actions">
                      <button type="button" className="button button-bad" disabled={busy} onClick={() => remove(fact.field)}>
                        确定删掉
                      </button>
                      <button type="button" className="button" onClick={() => setRemoving('')}>
                        留着
                      </button>
                    </span>
                  ) : (
                    <span className="actions">
                      <button type="button" className="button" disabled={busy} onClick={() => edit(fact)}>
                        修改
                      </button>
                      <button type="button" className="button" disabled={busy} onClick={() => setRemoving(fact.field)}>
                        删掉
                      </button>
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <form className="edit-form" onSubmit={save}>
        <h3>{editing ? '修改这条事实' : '添加一条事实'}</h3>
        <label>
          名称
          <input value={form.field} onChange={set('field')} disabled={editing} placeholder="比如：价格" />
        </label>
        <label>
          事实
          <textarea rows={2} value={form.value} onChange={set('value')} />
        </label>
        <label>
          来源
          <input value={form.source} onChange={set('source')} placeholder="这是从哪里知道的？" />
        </label>
        <div className="actions">
          <button type="submit" className="button button-main" disabled={busy || !form.field.trim() || !form.value.trim() || !form.source.trim()}>
            {editing ? '保存修改' : '添加'}
          </button>
          {editing ? (
            <button type="button" className="button" onClick={clear}>
              取消
            </button>
          ) : null}
        </div>
      </form>

      <form
        className="edit-form"
        onSubmit={(event) => {
          event.preventDefault()
          onSaveVoice({ tone, use_words: splitWords(use), avoid_words: splitWords(avoid), example })
        }}
      >
        <h3>公司的说话语气</h3>
        <p className="hint">{voice ? '这是已存的语气。可以改，改完保存。' : '还没有存语气。'}</p>
        <label>
          语气
          <input value={tone} onChange={(event) => setTone(event.target.value)} placeholder="比如：亲切、直接" />
        </label>
        <label>
          要用的词，用逗号分开
          <input value={use} onChange={(event) => setUse(event.target.value)} />
        </label>
        <label>
          不要用的词，用逗号分开
          <input value={avoid} onChange={(event) => setAvoid(event.target.value)} />
        </label>
        <label>
          一句听起来对味的话
          <textarea rows={3} value={example} onChange={(event) => setExample(event.target.value)} />
        </label>
        <div className="actions">
          <button type="submit" className="button button-main" disabled={busy || !(tone.trim() || use.trim() || avoid.trim() || example.trim())}>
            保存语气
          </button>
        </div>
      </form>
    </section>
  )
}
