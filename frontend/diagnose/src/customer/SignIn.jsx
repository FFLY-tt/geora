export default function SignIn({ login, notice }) {
  return (
    <main className="page narrow">
      <h1>Welcome to geora</h1>
      <p className="hint">Sign in with your Google account to see your work.</p>
      {notice ? (
        <p className="notice notice-bad" role="alert">
          {notice}
        </p>
      ) : null}
      {login === null || login.configured ? (
        <div className="actions">
          <a className="button button-main" href="/api/auth/login">
            Sign in with Google
          </a>
        </div>
      ) : (
        <p className="notice" role="status">
          Sign in is not set up yet. Please come back soon.
        </p>
      )}
    </main>
  )
}
