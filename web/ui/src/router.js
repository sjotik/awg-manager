// Hash routes (#/clients/alice?route=direct) work under any panel path; the server does not know them.
import { reactive } from 'vue'
import { confirmLeave } from './ui.js'

export const route = reactive({ path: '/', parts: [], query: {} })

function parse() {
  const h = location.hash.replace(/^#/, '') || '/'
  const [p, q = ''] = h.split('?')
  route.path = p
  route.parts = p.split('/').filter(Boolean).map(decodeURIComponent)
  route.query = Object.fromEntries(new URLSearchParams(q))
}
parse()

let current = location.hash
addEventListener('hashchange', async () => {
  if (location.hash === current) return
  const target = location.hash
  if (!(await confirmLeave())) {          // unsaved edits: on stay restore the previous address
    history.replaceState(null, '', current)
    return
  }
  current = target
  parse()
  window.scrollTo(0, 0)
})

export function href(path, query) {
  const q = query ? new URLSearchParams(Object.entries(query).filter(([, v]) => v != null && v !== '')).toString() : ''
  return `#${path}${q ? '?' + q : ''}`
}

export function go(path, query) {
  location.hash = href(path, query)
}

export function setQuery(patch) {
  const q = { ...route.query, ...patch }
  const h = href(route.path, q)
  history.replaceState(null, '', h)
  current = h
  parse()
}
