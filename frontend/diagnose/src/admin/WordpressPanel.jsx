import { useState } from 'react'
import { External } from './Markdown'

/** The WordPress site of one company. The application password is only ever typed here and is never shown again. */
export default function WordpressPanel({ site, onSave, onRemove, busy }) {
  const [form, setForm] = useState({ site_url: site?.site_url ?? '', username: site?.username ?? '', app_password: '', publish_status: site?.publish_status ?? 'draft' })
  const set = (key) => (event) => setForm({ ...form, [key]: event.target.value })
  return (
    <section className="panel" aria-label="WordPress">
      <h2>WordPress 网站</h2>
      {site ? (
        <p className="hint">
          已连上 <External>{site.site_url}</External>，用户名是 <External>{site.username}</External>。密码已存好，不会再显示。
        </p>
      ) : (
        <p className="hint">连上这家公司的网站，就能把批准的稿子发出去。先在 WordPress 的用户资料里生成一个应用密码。</p>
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
          网站地址
          <input value={form.site_url} onChange={set('site_url')} placeholder="https://example.com" />
        </label>
        <label>
          用户名
          <input value={form.username} onChange={set('username')} autoComplete="off" />
        </label>
        <label>
          应用密码
          <input type="password" value={form.app_password} onChange={set('app_password')} autoComplete="off" placeholder={site ? '不填就继续用已存的密码' : ''} />
        </label>
        <label>
          批准的稿子怎么处理
          <select value={form.publish_status} onChange={set('publish_status')}>
            <option value="draft">在 WordPress 里存成草稿</option>
            <option value="publish">马上发布</option>
          </select>
        </label>
        <div className="actions">
          <button type="submit" className="button button-main" disabled={busy || !form.site_url.trim() || !form.username.trim()}>
            保存网站
          </button>
          {site ? (
            <button type="button" className="button" disabled={busy} onClick={onRemove}>
              断开网站
            </button>
          ) : null}
        </div>
      </form>
    </section>
  )
}
