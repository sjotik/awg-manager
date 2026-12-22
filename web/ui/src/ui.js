// Общее для экранов: сообщения, подтверждения, несохранённые правки, вызов с обработкой ошибок.
import { reactive, onUnmounted, onMounted } from 'vue'
import { t } from './i18n.js'
import { TOAST_MS } from './limits.js'

// ---------- сообщения ----------
export const toasts = reactive([])
let seq = 0
export function notify(text, err = false) {
  const id = ++seq
  toasts.push({ id, text, err })
  if (!err) setTimeout(() => dismiss(id), TOAST_MS)       // ошибка висит, пока не закроют
}
export function dismiss(id) {
  const i = toasts.findIndex((x) => x.id === id)
  if (i >= 0) toasts.splice(i, 1)
}

// ---------- подтверждения ----------
// ask(text, {danger, word, warn, choices, buttons}): word — нужно ввести слово; choices — выбор варианта
export const dialog = reactive({ open: false, text: '', danger: false, word: '', warn: '', choices: null, buttons: null, resolve: null })
export function ask(text, opts = {}) {
  return new Promise((resolve) => Object.assign(dialog, {
    open: true, text, danger: !!opts.danger, word: opts.word || '', warn: opts.warn || '',
    choices: opts.choices || null, buttons: opts.buttons || null, resolve,
  }))
}
export function answer(v) {
  const r = dialog.resolve
  Object.assign(dialog, { open: false, resolve: null })
  r && r(v)
}

// ---------- несохранённые правки ----------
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
// уход со страницы или закрытие формы: Сохранить / Отбросить / Остаться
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

// ---------- вызов с обработкой ошибок ----------
export async function attempt(fn, ok) {
  try {
    const r = await fn()
    if (ok) notify(ok)
    return r ?? true
  } catch (e) {
    if (e.status === 401) return null
    notify(e.key === 'locked' ? t('busyLocked') : e.message, true)
    return null
  }
}

// ---------- опрос, пока экран открыт и вкладка видна ----------
export function usePoll(fn, period) {
  let timer = null
  const tick = () => { if (!document.hidden) fn() }
  const vis = () => { if (!document.hidden) fn() }
  onMounted(() => { fn(); timer = setInterval(tick, period); document.addEventListener('visibilitychange', vis) })
  onUnmounted(() => { clearInterval(timer); document.removeEventListener('visibilitychange', vis) })
}
