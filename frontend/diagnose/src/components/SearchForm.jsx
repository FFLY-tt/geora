import { useState } from 'react'
import { countCompetitors, MAX_COMPETITORS } from '../utils/competitors.js'
import Turnstile, { turnstileEnabled } from './Turnstile.jsx'

// Controlled form for entering the company name and domain to diagnose.
export default function SearchForm({ onSubmit, loading }) {
  const [companyName, setCompanyName] = useState('')
  const [domain, setDomain] = useState('')
  const [competitors, setCompetitors] = useState('')
  const [error, setError] = useState('')
  const [token, setToken] = useState('')
  const [round, setRound] = useState(0)

  function handleSubmit(event) {
    event.preventDefault()

    if (!companyName.trim() || !domain.trim()) {
      setError('Enter a company name and domain first')
      return
    }

    if (countCompetitors(competitors) > MAX_COMPETITORS) {
      setError(`Add at most ${MAX_COMPETITORS} competitors`)
      return
    }

    if (turnstileEnabled && !token) {
      setError('Please confirm that you are a person first')
      return
    }

    setError('')
    onSubmit(companyName.trim(), domain.trim(), competitors.trim(), token)
    // A token works once: the next check gets a new one.
    setRound((value) => value + 1)
  }

  return (
    <form className="search-form" onSubmit={handleSubmit}>
      <div className="form-field">
        <label htmlFor="company-name">Company name</label>
        <input
          id="company-name"
          type="text"
          value={companyName}
          onChange={(event) => setCompanyName(event.target.value)}
          disabled={loading}
          placeholder="e.g. Acme Inc."
        />
      </div>

      <div className="form-field">
        <label htmlFor="domain">Website</label>
        <input
          id="domain"
          type="text"
          value={domain}
          onChange={(event) => setDomain(event.target.value)}
          disabled={loading}
          placeholder="e.g. acme.com"
        />
        <p className="form-hint">For example yourcompany.com. No need for https://</p>
      </div>

      <div className="form-field">
        <label htmlFor="competitors">Competitors, optional</label>
        <input
          id="competitors"
          type="text"
          value={competitors}
          onChange={(event) => setCompetitors(event.target.value)}
          disabled={loading}
          placeholder="e.g. HubSpot, Pipedrive"
        />
        <p className="form-hint">Up to 5 names, separated by commas.</p>
      </div>

      {error && <p className="form-error">{error}</p>}

      <Turnstile onToken={setToken} resetKey={round} />

      <button type="submit" className="btn-mechanical" disabled={loading}>
        {loading ? 'Running...' : 'Run diagnosis'}
      </button>
    </form>
  )
}
