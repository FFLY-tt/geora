// What the page keeps in its own address, so a reload picks the same check up again:
//   ?d=<id of the check>&c=<the competitors the person typed>&t=<the token of a share link>
// The competitors are only text typed by the person. They are not secret, and they are cut to a safe length.

const MAX_COMPETITOR_TEXT = 500
const MAX_TOKEN_TEXT = 200

/** { id, competitors, token } from the query part of an address (the text after the question mark, or the whole address). */
export function readAddress(search) {
  const params = new URLSearchParams(String(search || '').replace(/^.*\?/, ''))
  return {
    id: params.get('d') || '',
    competitors: (params.get('c') || '').slice(0, MAX_COMPETITOR_TEXT),
    token: (params.get('t') || '').slice(0, MAX_TOKEN_TEXT),
  }
}

/** The address with the id and the competitors set, or removed when they are empty. Other parts are kept. */
export function withAddress(href, id, competitors) {
  const url = new URL(href)
  if (id) url.searchParams.set('d', id)
  else url.searchParams.delete('d')
  const text = String(competitors || '').trim().slice(0, MAX_COMPETITOR_TEXT)
  if (id && text) url.searchParams.set('c', text)
  else url.searchParams.delete('c')
  return url.toString()
}
