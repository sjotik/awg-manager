// Доступ к панели: режим, порт, список IP и пробная смена (общая для раздела «Доступ» и баннера подтверждения)
import { reactive } from 'vue'
import { api } from './api.js'

export const access = reactive({ info: null, skew: 0 })

export async function loadAccess() {
  try {
    const r = await api('access')
    access.info = r.access
    access.skew = r.access.now ? r.access.now - Math.floor(Date.now() / 1000) : 0   // часы сервера и браузера
  } catch { /* раздел покажет ошибку сам */ }
  return access.info
}

export const serverNow = () => Math.floor(Date.now() / 1000) + access.skew
