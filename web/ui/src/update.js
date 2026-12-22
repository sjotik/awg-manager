// Обновления: последняя проверка (без сети), проверка по кнопке, установка с проверкой подписи
import { reactive } from 'vue'
import { api } from './api.js'

export const upd = reactive({ info: null, waiting: false })

export async function loadUpdate() {
  try { upd.info = (await api('update')).update } catch { /* панель перезапускается или нет доступа */ }
  return upd.info
}
