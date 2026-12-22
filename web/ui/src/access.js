// Panel access: mode, port, allow list and trial change (shared by the Access section and the confirm banner)
import { reactive } from 'vue'
import { api } from './api.js'

export const access = reactive({ info: null, skew: 0 })

export async function loadAccess() {
  try {
    const r = await api('access')
    access.info = r.access
    access.skew = r.access.now ? r.access.now - Math.floor(Date.now() / 1000) : 0   // server vs browser clock
  } catch { /* the section shows the error */ }
  return access.info
}

export const serverNow = () => Math.floor(Date.now() / 1000) + access.skew
