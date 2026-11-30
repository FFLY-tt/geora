import { useState } from 'react'
import { External } from './Markdown'

/** The WordPress site of one company. The application password is only ever typed here and is never shown again. */
export default function WordpressPanel({ site, onSave, onRemove, busy }) {
  const [form, setForm] = useState({ site_url: site?.site_url ?? '', username: site?.username ?? '', app_password: '', publish_status: site?.publish_status ?? 'draft' })
  const set = (key) => (event) => setForm({ ...form, [key]: event.target.value })
  return (
    <section className="panel" aria-label="WordPress">
      <h2>WordPress site</h2>
      {site ? (
        <p className="hint">
          Connected to <External>{site.site_url}</External> as <External>{site.username}</External>. The password is saved and is not shown again.
        </p>
      ) : (
        <p className="hint">Connect the site of this company to publish approved drafts. Make an application password in the WordPress user profile.</p>
      )}
      <form
        className="edit-form"
        onSubmit={(event) => {
          event.preventDefault()
          onSave({ ...form, app_password: form.app_password || undefined })
          setForm({ ...form, app_password: '' })
        }}
      >
        <label>
          Site address
          <input value={form.site_url} onChange={set('site_url')} placeholder="https://example.com" />
        </label>
        <label>
          User name
          <input value={form.username} onChange={set('username')} autoComplete="off" />
        </label>
        <label>
          Application password
          <input type="password" value={form.app_password} onChange={set('app_password')} autoComplete="off" placeholder={site ? 'Leave empty to keep the saved one' : ''} />
        </label>
        <label>
          What to do with an approved draft
          <select value={form.publish_status} onChange={set('publish_status')}>
            <option value="draft">Save it as a draft in WordPress</option>
            <option value="publish">Publish it at once</option>
          </select>
        </label>
        <div className="actions">
          <button type="submit" className="button button-main" disabled={busy || !form.site_url.trim() || !form.username.trim()}>
            Save the site
          </button>
          {site ? (
            <button type="button" className="button" disabled={busy} onClick={onRemove}>
              Remove the site
            </button>
          ) : null}
        </div>
      </form>
    </section>
  )
}
