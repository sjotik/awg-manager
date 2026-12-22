// Form limits come from the server (/api/session → limits) so the UI and server check the same values.
// The values here only apply until the first server reply.
import { reactive } from 'vue'

export const limits = reactive({ user_min: 3, user_max: 32, password_min: 6, password_max: 200, port_min: 1024, port_max: 65535,
  allow_max: 32, trial_seconds: 120, online_seconds: 180 })

export const userOk = (v) => new RegExp(`^[A-Za-z0-9._-]{${limits.user_min},${limits.user_max}}$`).test(v)
export const passwordOk = (v) => v.length >= limits.password_min && v.length <= limits.password_max
export const portOk = (v) => /^\d+$/.test(String(v)) && +v >= limits.port_min && +v <= limits.port_max

// polling and waiting intervals, ms
export const POLL_INSTALL_MS = 3000          // package install or update
export const JOB_MAX_MS = 10 * 60 * 1000     // long operation (server job)
export const TOAST_MS = 3000                 // success toast
export const STATS_REFRESH_MS = 30000        // current-month totals on the Overview
export const TRAFFIC_REFRESH_MS = 15000      // Traffic page, current month: live numbers refresh by themselves
export const SNAPSHOT_POLL_MS = 5000         // server snapshot while a view is open
export const CLOCK_TICK_MS = 1000            // countdowns and "updated N s ago"
export const API_TIMEOUT_MS = 40000          // a normal API request
export const JOB_START_TIMEOUT_MS = 120000   // starting a job (may upload an archive)
export const JOB_POLL_TIMEOUT_MS = 8000      // one job status request
export const JOB_POLL_FIRST_MS = 1000        // first job status poll, then doubling
export const JOB_POLL_MAX_MS = 10000         // longest pause between job polls
export const INSTALL_TIMEOUT_MS = 170000     // install/setup request (the helper allows CLI_TIMEOUT + margin)
export const PROBE_RECHECK_MS = 2500         // refresh after probe targets change
export const GEO_RECHECK_MS = 8000           // refresh after switching a country to auto
export const RELOAD_DELAY_MS = 1200          // page reload after a panel update
export const REVOKE_URL_MS = 1000            // keep a download blob URL alive
