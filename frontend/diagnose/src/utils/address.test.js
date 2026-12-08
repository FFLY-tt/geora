import { describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { readAddress, withAddress } from './address.js'

describe('the address of a check', () => {
  test('a share link adds a token, which is cut to a safe length and kept when the id changes', () => {
    assert.deepEqual(readAddress('?d=abc&t=tok_123'), { id: 'abc', competitors: '', token: 'tok_123' })
    assert.equal(readAddress(`?d=a&t=${'z'.repeat(900)}`).token.length, 200)
    assert.equal(new URL(withAddress('http://localhost/?d=old&t=tok', 'new', '')).searchParams.get('t'), 'tok')
  })

  test('the id and the competitors survive a reload', () => {
    const href = withAddress('http://localhost:5173/', 'abc-123', 'HubSpot, Pipedrive (pipedrive.com)')
    const back = readAddress(new URL(href).search)
    assert.deepEqual(back, { id: 'abc-123', competitors: 'HubSpot, Pipedrive (pipedrive.com)', token: '' })
  })

  test('no competitors leaves no c in the address, and no id leaves nothing', () => {
    assert.ok(!withAddress('http://localhost:5173/', 'abc', '').includes('c='))
    assert.ok(!withAddress('http://localhost:5173/', 'abc', '   ').includes('c='))
    const cleared = withAddress('http://localhost:5173/?d=abc&c=Rival', '', 'Rival')
    assert.ok(!cleared.includes('d=') && !cleared.includes('c='))
  })

  test('other parts of the address stay and old competitors are replaced', () => {
    const href = withAddress('http://localhost:5173/page?utm=x&d=old&c=Old', 'new', 'New One')
    assert.equal(new URL(href).searchParams.get('utm'), 'x')
    assert.deepEqual(readAddress(new URL(href).search), { id: 'new', competitors: 'New One', token: '' })
  })

  test('an empty or odd address gives empty values, and long text is cut', () => {
    assert.deepEqual(readAddress(''), { id: '', competitors: '', token: '' })
    assert.deepEqual(readAddress('?x=1'), { id: '', competitors: '', token: '' })
    assert.equal(readAddress(`?d=a&c=${'x'.repeat(900)}`).competitors.length, 500)
    assert.equal(new URL(withAddress('http://localhost/', 'a', 'y'.repeat(900))).searchParams.get('c').length, 500)
  })
})
