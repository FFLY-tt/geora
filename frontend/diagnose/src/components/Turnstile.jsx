import { useEffect, useRef } from 'react'

// The Cloudflare check that tells a person from a script. The site key comes from the environment (VITE_TURNSTILE_SITE_KEY). With no site key
// nothing is shown and no token is sent, which the backend accepts only in development. A token works once, so `resetKey` makes a new one.
const SITE_KEY = import.meta.env?.VITE_TURNSTILE_SITE_KEY ?? ''
const SCRIPT = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit'

let scriptLoading = null
function loadScript() {
  if (window.turnstile) return Promise.resolve()
  if (!scriptLoading) {
    scriptLoading = new Promise((resolve, reject) => {
      const tag = document.createElement('script')
      tag.src = SCRIPT
      tag.async = true
      tag.onload = resolve
      tag.onerror = () => {
        scriptLoading = null
        reject(new Error('The check could not be loaded'))
      }
      document.head.appendChild(tag)
    })
  }
  return scriptLoading
}

export const turnstileEnabled = Boolean(SITE_KEY)

export default function Turnstile({ onToken, resetKey = 0 }) {
  const box = useRef(null)
  const widget = useRef(null)

  useEffect(() => {
    if (!SITE_KEY) return undefined
    let gone = false
    loadScript()
      .then(() => {
        if (gone || !box.current || widget.current !== null) return
        widget.current = window.turnstile.render(box.current, {
          sitekey: SITE_KEY,
          callback: (token) => onToken(token),
          'expired-callback': () => onToken(''),
          'error-callback': () => onToken(''),
        })
      })
      .catch(() => onToken(''))
    return () => {
      gone = true
      if (widget.current !== null && window.turnstile) window.turnstile.remove(widget.current)
      widget.current = null
    }
    // The widget is made once. The callbacks only call onToken.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    if (resetKey > 0 && widget.current !== null && window.turnstile) {
      onToken('')
      window.turnstile.reset(widget.current)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resetKey])

  if (!SITE_KEY) return null
  return <div className="form-field" ref={box} data-testid="turnstile" />
}
