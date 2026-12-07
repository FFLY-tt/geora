import { useState } from 'react'

/** Asks for the admin token once. It is kept only for this browser session. */
export default function TokenGate({ onToken, error, checking, login = null }) {
  const [value, setValue] = useState('')
  // The server says false where the token is switched off (production): no field is shown there.
  const tokenAllowed = login === null || login.token_login !== false
  return (
    <main className="page narrow">
      <h1>后台</h1>
      <p className="hint">这个页面只给 geora 团队用。</p>
      {error ? (
        <p className="notice notice-bad" role="alert">
          {error}
        </p>
      ) : null}
      {login === null ? null : login.configured ? (
        <div className="actions">
          <a className="button button-main" href="/api/auth/login">
            用 Google 账号登录
          </a>
        </div>
      ) : (
        <p className="notice" role="status">登录还没设置好。</p>
      )}
      {tokenAllowed ? <TokenForm value={value} setValue={setValue} onToken={onToken} checking={checking} /> : null}
    </main>
  )
}

function TokenForm({ value, setValue, onToken, checking }) {
  return (
    <>
      <p className="hint">在自己的电脑上，也可以用后台口令。关掉这个标签页以后，口令就不会留着了。</p>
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
        <div className="actions">
          <button type="submit" className="button button-main" disabled={checking || !value.trim()}>
            进入
          </button>
        </div>
      </form>
    </>
  )
}
