// Shared by views: toasts, confirmations, unsaved edits, calls with error handling.
import { reactive, onUnmounted, onMounted } from 'vue'
import { t } from './i18n.js'
import { TOAST_MS } from './limits.js'

// ---------- toasts ----------
export const toasts = reactive([])
let seq = 0
export function notify(text, err = false) {
  const id = ++seq
  toasts.push({ id, text, err })
  if (!err) setTimeout(() => dismiss(id), TOAST_MS)       // errors stay until dismissed
}
export function dismiss(id) {
  const i = toasts.findIndex((x) => x.id === id)
  if (i >= 0) toasts.splice(i, 1)
}

// ---------- confirmations ----------
// ask(text, {danger, word, warn, choices, buttons}): word must be typed; choices offers options
// opts.password: also ask the panel password; the answer is then { value, password }
export const dialog = reactive({ open: false, text: '', danger: false, word: '', warn: '', choices: null, buttons: null, password: false, resolve: null })
export function ask(text, opts = {}) {
  return new Promise((resolve) => Object.assign(dialog, {
    open: true, text, danger: !!opts.danger, word: opts.word || '', warn: opts.warn || '',
    choices: opts.choices || null, buttons: opts.buttons || null, password: !!opts.password, resolve,
  }))
}
export function answer(v) {
  const r = dialog.resolve
  Object.assign(dialog, { open: false, resolve: null })
  r && r(v)
}

// ---------- unsaved edits ----------
const forms = new Set()          // { dirty(): bool, save(): Promise<bool>, reset() }
export function useDirtyGuard(form) {
  onMounted(() => forms.add(form))
  onUnmounted(() => forms.delete(form))
  return form
}
export function anyDirty() {
  for (const f of forms) if (f.dirty()) return true
  return false
}
// leaving the page or closing a form: Save / Discard / Stay
export async function confirmLeave(only) {
  const dirty = [...forms].filter((f) => (!only || only.includes(f)) && f.dirty())
  if (!dirty.length) return true
  const v = await ask(t('unsaved'), { buttons: [['stay', t('stay')], ['discard', t('discard')], ['save', t('save'), 'primary']] })
  if (v === 'discard') { dirty.forEach((f) => f.reset && f.reset()); return true }
  if (v === 'save') {
    for (const f of dirty) if (!(await f.save())) return false
    return true
  }
  return false
}
addEventListener('beforeunload', (e) => { if (anyDirty()) { e.preventDefault(); e.returnValue = '' } })

// ---------- calls with error handling ----------
export async function attempt(fn, ok) {
  try {
    const r = await fn()
    if (ok) notify(ok)
    return r ?? true
  } catch (e) {
    if (e.status === 401) return null
    const known = { locked: 'busyLocked', bad_password: 'badPassword', too_many_attempts: 'tooMany' }[e.key]
    notify(known ? t(known) : e.message, true)
    return null
  }
}
