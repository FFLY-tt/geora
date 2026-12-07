// A very small stand in for a browser, so a test can press the buttons of a real page.
// It runs the real components of a page (their hooks included), keeps what they hold in state, and lets a test find a button
// by its words, type into a field and press it. It has no layout and no real DOM: it is only for checking that a press
// sends the right request. Page text rules are checked elsewhere, by rendering to HTML.
import React from 'react'

const internals = React.__CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE
const sameDeps = (a, b) => Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((value, index) => Object.is(value, b[index]))

export function flush(times = 6) {
  return new Promise((resolve) => {
    const step = (left) => (left === 0 ? resolve() : setTimeout(() => step(left - 1), 0))
    step(times)
  })
}

export function mount(Component, props = {}) {
  const store = new Map() // path of a component in the page -> its hooks
  let tree = null
  let dirty = false
  let effects = []
  let current = null

  const hooksOf = (path) => {
    if (!store.has(path)) store.set(path, [])
    return store.get(path)
  }
  const dispatcher = {
    useState(initial) {
      const hooks = current.hooks
      const index = current.index++
      if (!(index in hooks)) hooks[index] = { value: typeof initial === 'function' ? initial() : initial }
      const slot = hooks[index]
      const set = (next) => {
        const value = typeof next === 'function' ? next(slot.value) : next
        if (Object.is(value, slot.value)) return
        slot.value = value
        schedule()
      }
      return [slot.value, set]
    },
    useRef(initial) {
      const hooks = current.hooks
      const index = current.index++
      if (!(index in hooks)) hooks[index] = { value: { current: initial } }
      return hooks[index].value
    },
    useMemo(make, deps) {
      const hooks = current.hooks
      const index = current.index++
      if (!hooks[index] || !sameDeps(hooks[index].deps, deps)) hooks[index] = { deps, value: make() }
      return hooks[index].value
    },
    useCallback(callback, deps) {
      return dispatcher.useMemo(() => callback, deps)
    },
    useEffect(run, deps) {
      const hooks = current.hooks
      const index = current.index++
      const before = hooks[index]
      if (!before || !sameDeps(before.deps, deps)) {
        const slot = { deps, cleanup: before?.cleanup }
        hooks[index] = slot
        effects.push(() => {
          slot.cleanup?.()
          slot.cleanup = run()
        })
      }
    },
    useId: () => 'id',
  }
  dispatcher.useLayoutEffect = dispatcher.useEffect

  function expand(node, path) {
    if (node === null || node === undefined || typeof node === 'boolean') return []
    if (Array.isArray(node)) return node.flatMap((child, index) => expand(child, `${path}.${index}`))
    if (typeof node === 'string' || typeof node === 'number') return [String(node)]
    const { type, props } = node
    if (typeof type === 'function') {
      const before = current
      current = { hooks: hooksOf(path), index: 0 }
      let output
      try {
        output = type(props)
      } finally {
        current = before
      }
      return expand(output, `${path}/${type.name}`)
    }
    const kids = expand(props.children, path)
    if (typeof type === 'symbol') return kids
    return [{ type, props, children: kids }]
  }

  function render() {
    dirty = false
    const before = internals.H
    internals.H = dispatcher
    try {
      tree = expand(React.createElement(Component, props), 'root')
    } finally {
      internals.H = before
    }
    const run = effects
    effects = []
    run.forEach((effect) => effect())
  }
  function schedule() {
    if (dirty) return
    dirty = true
    queueMicrotask(render)
  }

  const walk = (nodes, visit) =>
    nodes.forEach((node) => {
      if (typeof node === 'string') return
      visit(node)
      walk(node.children, visit)
    })
  const textOf = (node) => (typeof node === 'string' ? node : node.children.map(textOf).join(' ')).replace(/\s+/g, ' ').trim()

  const page = {
    render,
    text: () => tree.map(textOf).join(' ').replace(/\s+/g, ' ').trim(),
    find(type, words) {
      const found = []
      walk(tree, (node) => node.type === type && (words === undefined || textOf(node).includes(words)) && found.push(node))
      return found
    },
    one(type, words) {
      const found = page.find(type, words)
      if (found.length !== 1) throw new Error(`Expected one <${type}> with "${words ?? ''}", found ${found.length}. The page says: ${page.text()}`)
      return found[0]
    },
    /** Press a button. A button that is switched off does nothing, like in a browser. */
    async click(button) {
      if (!button.props.disabled) button.props.onClick?.({ preventDefault() {} })
      await flush()
    },
    async type(field, value) {
      field.props.onChange({ target: { value } })
      await flush()
    },
    async submit(form) {
      form.props.onSubmit({ preventDefault() {} })
      await flush()
    },
  }
  render()
  return page
}
