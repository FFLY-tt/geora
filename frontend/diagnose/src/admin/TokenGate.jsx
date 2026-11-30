import { useState } from 'react'

/** Asks for the admin token once. It is kept only for this browser session. */
export default function TokenGate({ onToken, error, checking }) {
  const [value, setValue] = useState('')
  return (
    <main className="page narrow">
      <h1>Approval page</h1>
      <p className="hint">This page is for the people who run geora. Enter the admin token to go on. It is kept only until you close this tab.</p>
      <form
        className="edit-form"
        onSubmit={(event) => {
          event.preventDefault()
          if (value.trim()) onToken(value.trim())
        }}
      >
        <label>
          Admin token
          <input type="password" value={value} autoComplete="off" onChange={(event) => setValue(event.target.value)} />
        </label>
        {error ? (
          <p className="notice notice-bad" role="alert">
            {error}
          </p>
        ) : null}
        <div className="actions">
          <button type="submit" className="button button-main" disabled={checking || !value.trim()}>
            Open the page
          </button>
        </div>
      </form>
    </main>
  )
}
