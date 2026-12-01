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
    <section className="panel" aria-label="Facts">
      <h2>Facts about the company</h2>
      <p className="hint">A draft may only say what a fact here supports. Each fact needs a source. At least 5 facts are needed before a draft is written.</p>
      {facts.length === 0 ? (
        <p className="hint">There are no facts yet.</p>
      ) : (
        <table className="fact-table">
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Fact</th>
              <th scope="col">Source</th>
              <th scope="col">Last checked</th>
              <th scope="col">Actions</th>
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
                        Yes, remove it
                      </button>
                      <button type="button" className="button" onClick={() => setRemoving('')}>
                        Keep it
                      </button>
                    </span>
                  ) : (
                    <span className="actions">
                      <button type="button" className="button" disabled={busy} onClick={() => edit(fact)}>
                        Change
                      </button>
                      <button type="button" className="button" disabled={busy} onClick={() => setRemoving(fact.field)}>
                        Remove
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
        <h3>{editing ? 'Change this fact' : 'Add a fact'}</h3>
        <label>
          Name
          <input value={form.field} onChange={set('field')} disabled={editing} placeholder="for example price" />
        </label>
        <label>
          Fact
          <textarea rows={2} value={form.value} onChange={set('value')} />
        </label>
        <label>
          Source
          <input value={form.source} onChange={set('source')} placeholder="Where do you know it from?" />
        </label>
        <div className="actions">
          <button type="submit" className="button button-main" disabled={busy || !form.field.trim() || !form.value.trim() || !form.source.trim()}>
            {editing ? 'Save the change' : 'Add the fact'}
          </button>
          {editing ? (
            <button type="button" className="button" onClick={clear}>
              Cancel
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
        <h3>How the company sounds</h3>
        <p className="hint">{voice ? 'This is the saved voice. Change it and save.' : 'No voice is saved yet.'}</p>
        <label>
          Tone
          <input value={tone} onChange={(event) => setTone(event.target.value)} placeholder="for example warm and direct" />
        </label>
        <label>
          Words to use. Separate them with commas.
          <input value={use} onChange={(event) => setUse(event.target.value)} />
        </label>
        <label>
          Words to avoid. Separate them with commas.
          <input value={avoid} onChange={(event) => setAvoid(event.target.value)} />
        </label>
        <label>
          A sentence that sounds right
          <textarea rows={3} value={example} onChange={(event) => setExample(event.target.value)} />
        </label>
        <div className="actions">
          <button type="submit" className="button button-main" disabled={busy || !(tone.trim() || use.trim() || avoid.trim() || example.trim())}>
            Save the voice
          </button>
        </div>
      </form>
    </section>
  )
}
