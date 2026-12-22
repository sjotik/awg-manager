// Updates: last check (offline), check on demand, install with signature verification
import { reactive } from 'vue'
import { api } from './api.js'

export const upd = reactive({ info: null, waiting: false })

export async function loadUpdate() {
  try { upd.info = (await api('update')).update } catch { /* the panel is restarting or access is denied */ }
  return upd.info
}
