import { useState } from 'react'

/** Asks for the admin token once. It is kept only for this browser session. */
export default function TokenGate({ onToken, error, checking }) {
  const [value, setValue] = useState('')
  return (
    <main className="page narrow">
      <h1>后台</h1>
      <p className="hint">这个页面只给 geora 团队用。请输入后台口令。关掉这个标签页以后，口令就不会留着了。</p>
      <form
        className="edit-form"
        onSubmit={(event) => {
          event.preventDefault()
          if (value.trim()) onToken(value.trim())
        }}
      >
        <label>
          后台口令
          <input type="password" value={value} autoComplete="off" onChange={(event) => setValue(event.target.value)} />
        </label>
        {error ? (
          <p className="notice notice-bad" role="alert">
            {error}
          </p>
        ) : null}
        <div className="actions">
          <button type="submit" className="button button-main" disabled={checking || !value.trim()}>
            进入
          </button>
        </div>
      </form>
    </main>
  )
}
