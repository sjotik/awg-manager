// Долгие операции из интерфейса: подтверждение, задание, плашка, итог
import { reactive } from 'vue'
import { runJob } from './api.js'
import { t } from './i18n.js'
import { notify } from './ui.js'
import { refresh } from './store.js'

export const jobState = reactive({ op: null, offline: false })

export async function job(op, opts = {}) {
  if (jobState.op) return null
  jobState.op = op
  jobState.offline = false
  try {
    const r = await runJob(op, opts, (offline) => { jobState.offline = offline })
    notify(t('done'))
    return r || true
  } catch (e) {
    notify(e.message, true)
    return null
  } finally {
    jobState.op = null
    jobState.offline = false
    refresh()
  }
}
