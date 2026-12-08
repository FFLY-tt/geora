import { useCallback, useEffect, useState } from 'react'
import { External } from '../admin/Markdown'
import DraftPage from './DraftPage'
import Home from './Home'
import SignIn from './SignIn'
import TicketPage from './TicketPage'
import { CustomerError, authStatus, customerApi as api, signOut } from './api'
import { REFUSALS, clean } from './words'

const draftFromAddress = () => new URLSearchParams(window.location.hash.slice(1)).get('draft') ?? ''
const refusalFromAddress = () => REFUSALS[new URLSearchParams(window.location.hash.slice(1)).get('login') ?? ''] ?? ''

function putDraftInAddress(id) {
  window.history.replaceState(null, '', id ? `#draft=${encodeURIComponent(id)}` : window.location.pathname)
}

export default function CustomerApp() {
  const [login, setLogin] = useState(null)
  const [me, setMe] = useState(null)
  const [workspaceId, setWorkspaceId] = useState(null)
  const [home, setHome] = useState(null)
  const [openId, setOpenId] = useState(draftFromAddress)
  const [draft, setDraft] = useState(null)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice] = useState(refusalFromAddress)

  // A refused request that means "sign in again" (401) or "not yours" (403) sends the person back to the sign in page.
  const leave = useCallback((error) => {
    if (error instanceof CustomerError && (error.status === 401 || error.status === 403)) {
      setMe(null)
      setHome(null)
      setDraft(null)
      return true
    }
    return false
  }, [])

  useEffect(() => {
    let live = true
    authStatus().then((status) => live && setLogin(status))
    api
      .me()
      .then((found) => {
        if (!live) return
        setMe(found)
        setWorkspaceId(found.workspaces[0]?.id ?? null)
      })
      .catch((error) => live && !leave(error) && setMessage(error.message))
    return () => {
      live = false
    }
  }, [leave])

  const loadHome = useCallback(async () => {
    if (workspaceId === null) return
    try {
      setHome(await api.home(workspaceId))
    } catch (error) {
      if (!leave(error)) setMessage(error.message)
    }
  }, [workspaceId, leave])

  useEffect(() => {
    loadHome()
  }, [loadHome])

  useEffect(() => {
    if (!openId || workspaceId === null) {
      setDraft(null)
      return
    }
    let live = true
    api
      .draft(workspaceId, openId)
      .then((found) => live && (setDraft(found), setMessage('')))
      .catch((error) => {
        if (!live || leave(error)) return
        setMessage(error.message)
        setDraft(null)
      })
    return () => {
      live = false
    }
  }, [openId, workspaceId, leave])

  const open = (id) => {
    setMessage('')
    setOpenId(id)
    putDraftInAddress(id)
  }
  const back = () => {
    open('')
    loadHome()
  }
  const act = async (work) => {
    setBusy(true)
    setMessage('')
    try {
      setDraft(await work())
    } catch (error) {
      if (!leave(error)) setMessage(error.message)
    } finally {
      setBusy(false)
    }
  }

  if (me === null) return <SignIn login={login} notice={notice || message} />

  if (me.workspaces.length === 0) {
    return (
      <main className="page narrow">
        <h1>Your workspace</h1>
        <p className="notice" role="status">
          We could not find a workspace for this account. Please ask us for an invite.
        </p>
        <button type="button" className="link-button" onClick={() => signOut().then(() => setMe(null))}>
          Sign out
        </button>
      </main>
    )
  }

  const current = me.workspaces.find((workspace) => workspace.id === workspaceId) ?? me.workspaces[0]
  return (
    <main className="page">
      <div className="top">
        <h1>
          <External>{clean(current.name)}</External>
        </h1>
        <div className="actions">
          {me.workspaces.length > 1 ? (
            <label className="inline-field">
              Company
              <select
                value={workspaceId ?? ''}
                onChange={(event) => {
                  setHome(null)
                  open('')
                  setWorkspaceId(Number(event.target.value))
                }}
              >
                {me.workspaces.map((workspace) => (
                  <option key={workspace.id} value={workspace.id}>
                    {clean(workspace.name)}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          <button type="button" className="link-button" onClick={() => signOut().then(() => (setMe(null), setHome(null), setDraft(null)))}>
            Sign out
          </button>
        </div>
      </div>
      {openId && draft && draft.ticket ? (
        <TicketPage
          draft={draft}
          busy={busy}
          message={message}
          onBack={back}
          onApprove={() => act(() => api.approve(workspaceId, openId, draft.version))}
          onReject={(reason) => act(() => api.reject(workspaceId, openId, draft.version, reason))}
          onDone={() => act(() => api.done(workspaceId, openId))}
        />
      ) : openId && draft ? (
        <DraftPage
          draft={draft}
          busy={busy}
          message={message}
          onBack={back}
          onApprove={() => act(() => api.approve(workspaceId, openId, draft.version))}
          onReject={(reason) => act(() => api.reject(workspaceId, openId, draft.version, reason))}
          onAddFact={(need, value) => act(() => api.addFact(workspaceId, openId, draft.version, need, value))}
          onAsk={(reason) => act(() => api.askForChanges(workspaceId, openId, draft.version, reason))}
        />
      ) : openId ? (
        message ? (
          <>
            <p className="notice notice-bad" role="alert">
              {message}
            </p>
            <button type="button" className="link-button" onClick={back}>
              Back to your work
            </button>
          </>
        ) : (
          <p className="hint" role="status">
            Opening your draft.
          </p>
        )
      ) : home ? (
        <>
          {message ? (
            <p className="notice notice-bad" role="alert">
              {message}
            </p>
          ) : null}
          <Home home={home} onOpen={open} />
        </>
      ) : message ? (
        <p className="notice notice-bad" role="alert">
          {message}
        </p>
      ) : (
        <p className="hint" role="status">
          Loading your work.
        </p>
      )}
    </main>
  )
}
