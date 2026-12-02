// Every method the admin page calls on the api must exist in api.js. The page tests render static markup and never click,
// so a call to a missing method would only fail in a real browser. This reads the source files and checks the names.
import { describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { adminApi } from './api.js'

const folder = dirname(fileURLToPath(import.meta.url))
const sources = readdirSync(folder).filter((name) => name.endsWith('.jsx'))

describe('the calls of the admin page', () => {
  const defined = Object.keys(adminApi('token'))

  test('the page files are found', () => {
    assert.ok(sources.includes('AdminApp.jsx'))
    assert.ok(defined.length > 10)
  })

  for (const name of sources) {
    test(`every api method used in ${name} exists in api.js`, () => {
      const text = readFileSync(join(folder, name), 'utf8')
      const used = [...text.matchAll(/\bapi(?:\.current)?\.([A-Za-z_]\w*)\s*\(/g)].map((match) => match[1])
      for (const method of used) assert.ok(defined.includes(method), `${name} calls api.${method}, which api.js does not define`)
    })
  }

  test('a missing method would be found', () => {
    const used = [...'api.current.nothingLikeThis(1)'.matchAll(/\bapi(?:\.current)?\.([A-Za-z_]\w*)\s*\(/g)].map((match) => match[1])
    assert.ok(!defined.includes(used[0]))
  })
})
