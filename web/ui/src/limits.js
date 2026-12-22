// Ограничения форм — от сервера (/api/session → limits), чтобы интерфейс и сервер проверяли одно и то же.
// Значения здесь — только до первого ответа сервера.
import { reactive } from 'vue'

export const limits = reactive({ user_min: 3, user_max: 32, password_min: 6, password_max: 200, port_min: 1024, port_max: 65535,
  allow_max: 32, trial_seconds: 120 })

export const userOk = (v) => new RegExp(`^[A-Za-z0-9._-]{${limits.user_min},${limits.user_max}}$`).test(v)
export const passwordOk = (v) => v.length >= limits.password_min && v.length <= limits.password_max
export const portOk = (v) => /^\d+$/.test(String(v)) && +v >= limits.port_min && +v <= limits.port_max

// интервалы опроса и ожидания, мс
export const POLL_INSTALL_MS = 3000          // установка пакета или обновления
export const JOB_MAX_MS = 10 * 60 * 1000     // долгая операция (задание на сервере)
export const TOAST_MS = 3000                 // сообщение об успехе
export const STATS_REFRESH_MS = 30000        // полосы трафика в списке клиентов
export const TRAFFIC_REFRESH_MS = 15000      // «Трафик» за текущий месяц: живые цифры обновляются сами
