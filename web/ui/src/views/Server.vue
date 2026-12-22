<script setup>
// Сервер: состояние и службы, движок, настройки (формы с «Сохранить»), резервные копии, доступ к панели, диагностика
import Help from '../components/Help.vue'
import { computed, reactive, ref, watch } from 'vue'
import { t, ago } from '../i18n.js'
import { api, fileUrl, session, configured } from '../api.js'
import { route, href } from '../router.js'
import { status, viaVpn, refresh } from '../store.js'
import { ask, attempt, notify, useDirtyGuard } from '../ui.js'
import { job } from '../jobs.js'
import Icon from '../components/Icon.vue'
import AccessSettings from '../components/AccessSettings.vue'
import UpdateCard from '../components/UpdateCard.vue'
import Services from '../components/Services.vue'
import { limits, userOk, passwordOk } from '../limits.js'

// пока не настроен ни один сервис — только то, что относится к самой панели: сервисы (и обновления) и доступ
const none = computed(() => configured().length === 0 || (status.value && !status.value.configured))
const sections = computed(() => none.value ? ['services', 'access']
  : ['state', ...(session.engine ? ['engine'] : []), 'settings', 'backups', 'services', 'access', 'diagnostics'])
const sec = computed(() => (sections.value.includes(route.parts[1]) ? route.parts[1] : sections.value[0]))
const s = computed(() => status.value || {})

// ----- службы -----
async function svc(op) {
  if (op === 'restart' && !(await ask(t('restartQ'), { danger: true, warn: viaVpn.value ? t('viaVpnWarn') : '' }))) return
  if (op === 'stop' && !(await ask(t('stopQ'), { danger: true, word: viaVpn.value ? 'stop' : '', warn: viaVpn.value ? t('viaVpnWarn') : '' }))) return
  await job(op)
}

// ----- движок -----
async function engine(target) {
  if (!(await ask(t('engineQ', target), { danger: true, warn: viaVpn.value ? t('viaVpnWarn') : '' }))) return
  await job('engine', { params: { target } })
}

// ----- настройки -----
const KEYS = computed(() => ['endpoint', 'default_dns', 'keepalive', 'collect_interval', 'history_days', 'lang', 'qr'])
const cfg = ref(null)
const edit = reactive({})
const busy = ref('')
async function loadCfg() {
  const r = await attempt(() => api('config'))
  if (r) { cfg.value = r.config; for (const k of Object.keys(edit)) delete edit[k]; Object.assign(edit, r.config) }
}
watch(sec, (v) => { if (v === 'settings') loadCfg() }, { immediate: true })
const changed = (k) => cfg.value && edit[k] !== cfg.value[k]
const dirtyKeys = () => (cfg.value ? KEYS.value.filter(changed) : [])
async function saveAll() {
  const keys = dirtyKeys()
  if (keys.includes('endpoint') && !(await ask(t('cfgEndpointQ')))) return false
  busy.value = 'cfg'
  let ok = true
  for (const k of keys) {
    const r = await attempt(() => api('config', { method: 'POST', body: { key: k, value: String(edit[k]).trim() } }))
    if (!r) { ok = false; break }
  }
  busy.value = ''
  if (ok) notify(t('done'))
  await loadCfg()
  refresh()
  return ok
}
useDirtyGuard({ dirty: () => dirtyKeys().length > 0, save: saveAll, reset: () => cfg.value && Object.assign(edit, cfg.value) })

// ----- резервные копии -----
async function restore(e) {
  const f = e.target.files[0]
  e.target.value = ''
  if (!f) return
  if (!(await ask(t('restoreQ'), { danger: true, word: 'restore', warn: viaVpn.value ? t('viaVpnWarn') : '' }))) return
  await job('restore', { body: f })
}

// ----- логин и пароль -----
const pw = reactive({ old: '', user: session.user || '', n1: '', n2: '' })
const pwErr = computed(() => (pw.user && !userOk(pw.user) ? t('badUser', limits.user_min, limits.user_max)
  : pw.n1 && !passwordOk(pw.n1) ? t('weakN', limits.password_min, limits.password_max) : pw.n2 !== pw.n1 ? t('mismatch') : ''))
const pwChanged = computed(() => pw.user !== session.user || !!pw.n1)
async function changePw() {
  busy.value = 'pw'
  const r = await attempt(() => api('credentials', { method: 'POST', body: { old: pw.old, user: pw.user, new: pw.n1 } }), t('passwordChanged'))
  busy.value = ''
  if (r) { session.user = r.user; Object.assign(pw, { old: '', user: r.user, n1: '', n2: '' }) }
}
</script>

<template>
  <div class="server">
    <nav class="subnav">
      <a v-for="k in sections" :key="k" :href="href('/server/' + k)" :class="{ on: sec === k }">{{ t(k) }}</a>
    </nav>

    <section v-if="sec === 'state'" class="stack">
      <div v-if="!status" class="card loading-card"><span class="spinner"></span></div>
      <div v-else class="card">
        <div class="row between">
          <div class="row"><h2 class="m0">{{ t('service') }}</h2>
            <span class="pill" :class="s.service === 'active' ? 'ok' : 'bad'">{{ s.service === 'active' ? t('running') : t('stopped') }}</span></div>
          <div class="row">
            <button v-if="s.service !== 'active'" class="btn primary" @click="svc('start')"><Icon name="play" :size="16" />{{ t('start') }}</button>
            <button class="btn" @click="svc('restart')"><Icon name="restart" :size="16" />{{ t('restart') }}</button>
            <button v-if="s.service === 'active'" class="btn danger" @click="svc('stop')"><Icon name="stop" :size="16" />{{ t('stop') }}</button>
          </div>
        </div>
        <dl class="facts facts-wide">
          <dt>{{ t('version') }}</dt><dd>{{ s.package }} {{ s.version }}</dd>
          <dt>Endpoint</dt><dd class="mono">{{ s.endpoint }}:{{ s.port }}</dd>
          <dt>{{ t('subnet') }}</dt><dd class="mono">{{ s.subnet }}</dd>
          <dt>{{ t('interface') }}</dt><dd class="mono">{{ s.wan_iface }}</dd>
          <dt>{{ t('clients') }}</dt><dd>{{ s.clients }} · {{ s.online }} {{ t('online') }}</dd>
          <dt>{{ t('cfg.collect_interval') }}</dt><dd>{{ s.collect_interval }} · {{ t('lastCollect') }}: {{ s.last_collect || t('never') }}</dd>
        </dl>
      </div>
      <UpdateCard />
    </section>

    <section v-else-if="sec === 'engine' && !status" class="card loading-card"><span class="spinner"></span></section>
    <section v-else-if="sec === 'engine'" class="card">
      <h2>{{ t('engine') }}</h2>
      <dl class="facts facts-wide">
        <dt>{{ t('engine') }}</dt><dd><b>{{ s.engine }}</b><span v-if="s.engine_configured && s.engine_configured !== s.engine" class="muted"> ({{ s.engine_configured }})</span></dd>
        <dt>{{ t('version') }}</dt><dd class="mono"><div v-for="b in s.binaries || []" :key="b">{{ b }}</div></dd>
        <template v-if="s.kmod">
          <dt>kmod</dt><dd class="mono">{{ s.kmod.version || '—' }} · {{ s.kmod.kernel }} · {{ s.kmod.loaded ? 'loaded' : 'not loaded' }}</dd>
        </template>
      </dl>
      <div class="row">
        <button v-for="e in ['kernel', 'userspace', 'build']" :key="e" class="btn" :disabled="s.engine_configured === e" @click="engine(e)">{{ t('engineSet', e) }}</button>
      </div>
    </section>

    <section v-else-if="sec === 'settings'" class="card">
      <h2>{{ t('settings') }}</h2>
      <form v-if="cfg" class="settings" @submit.prevent="saveAll">
        <div v-for="k in KEYS" :key="k" class="field">
          <label>{{ t('cfg.' + k) }} <span class="mono muted small">{{ k }}</span> <span v-if="changed(k)" class="pill warn">{{ t('changed') }}</span></label>
          <select v-if="k === 'lang'" v-model="edit[k]" class="input"><option value="ru">ru</option><option value="en">en</option></select>
          <select v-else-if="k === 'qr'" v-model="edit[k]" class="input"><option value="yes">yes</option><option value="no">no</option></select>
          <input v-else v-model="edit[k]" class="input mono" />
          <span v-if="k === 'lang' || k === 'qr'" class="hint">{{ t('terminalOnly') }}</span>
        </div>
        <div class="row">
          <button class="btn primary" :class="{ busy: busy === 'cfg' }" :disabled="!dirtyKeys().length || !!busy">{{ t('save') }}</button>
          <button type="button" class="btn" :disabled="!dirtyKeys().length" @click="Object.assign(edit, cfg)">{{ t('cancel') }}</button>
        </div>
      </form>
    </section>

    <section v-else-if="sec === 'backups'" class="card">
      <h2>{{ t('backups') }}</h2>
      <p class="muted">{{ t('backupHint') }}</p>
      <div class="row">
        <a class="btn" :href="fileUrl('backup')"><Icon name="download" :size="16" />{{ t('downloadBackup') }}</a>
        <label class="btn danger"><Icon name="upload" :size="16" />{{ t('restore') }}
          <input type="file" accept=".gz,.tgz,application/gzip" class="hidden" @change="restore" /></label>
      </div>
    </section>

    <section v-else-if="sec === 'services'" class="stack"><Services :first="none" /><UpdateCard v-if="none" /></section>
    <section v-else-if="sec === 'access'" class="card">
      <h2>{{ t('access') }}</h2>
      <AccessSettings />
      <h3>{{ t('changePassword') }}</h3>
      <form class="settings" @submit.prevent="changePw">
        <div class="field"><label>{{ t('login') }}</label><input v-model.trim="pw.user" class="input" autocomplete="username" spellcheck="false" /></div>
        <div class="field"><label>{{ t('oldPassword') }}</label><input v-model="pw.old" type="password" class="input" autocomplete="current-password" /></div>
        <div class="field"><label>{{ t('newPassword', limits.password_min) }}</label><input v-model="pw.n1" type="password" class="input" autocomplete="new-password" /></div>
        <div class="field"><label>{{ t('repeatPassword') }}</label><input v-model="pw.n2" type="password" class="input" autocomplete="new-password" />
          <span v-if="pwErr" class="error">{{ pwErr }}</span></div>
        <button class="btn primary" :class="{ busy: busy === 'pw' }" :disabled="!pw.old || !pwChanged || !!pwErr || !!busy">{{ t('saveCredentials') }}</button>
      </form>
      <p class="hint">{{ t('forgotPassword', session.package) }}</p>
    </section>

    <section v-else-if="sec === 'diagnostics'" class="card">
      <h2>{{ t('diagnostics') }}</h2>
      <p class="muted">{{ t('diagIntro') }}</p>
      <dl class="facts facts-wide">
        <dt>{{ t('forwarding') }}<Help :text="t('helpForwarding')" /></dt>
        <dd><span class="pill" :class="s.ip_forward ? 'ok' : 'bad'">{{ s.ip_forward ? t('ok') : t('off') }}</span>
          <span v-if="!s.ip_forward" class="small c-warn block">{{ t('fixForwarding') }}</span></dd>
        <dt>{{ t('firewall') }}<Help :text="t('helpFirewall')" /></dt>
        <dd>
          <template v-if="!s.firewall?.manager">{{ t('fwNone') }}</template>
          <template v-else-if="s.ufw && !s.ufw.active">ufw · {{ t('fwInactive') }}</template>
          <template v-else-if="s.ufw">ufw ·
            <span class="pill" :class="s.ufw.port_rule ? 'ok' : 'bad'">{{ t('fwPort') }} {{ s.ufw.port_rule ? '✓' : '✕' }}</span>
            <span class="pill" :class="s.ufw.forward_rule ? 'ok' : 'bad'">{{ t('fwForward') }} {{ s.ufw.forward_rule ? '✓' : '✕' }}</span>
            <span v-if="!s.ufw.port_rule || !s.ufw.forward_rule" class="small c-warn block">{{ t('fixFirewall', session.package) }}</span>
          </template>
          <template v-else>{{ s.firewall.manager }}</template>
        </dd>
        <template v-if="s.firewall?.blockers?.length"><dt>{{ t('fwBlockers') }}<Help :text="t('helpBlockers')" /></dt>
          <dd><span v-for="b in s.firewall.blockers" :key="b" class="pill warn">{{ b }}</span></dd></template>
        <dt>{{ t('nextCollect') }}<Help :text="t('helpCollect')" /></dt><dd>{{ s.next_collect || '—' }}</dd>
        <dt>{{ t('lastCollect') }}<Help :text="t('helpLastCollect', session.package)" /></dt><dd>{{ s.last_collect || t('never') }}</dd>
      </dl>
    </section>
  </div>
</template>

<style>
.subnav { display: flex; gap: 4px; margin-bottom: 16px; overflow-x: auto; }
.subnav a { padding: 7px 14px; border-radius: 999px; color: var(--muted); white-space: nowrap; }
.subnav a.on { background: var(--card); color: var(--text); box-shadow: var(--glint), 0 1px 4px rgba(0, 0, 0, .08); }
.facts-wide { margin-top: 16px; }
.settings { max-width: 560px; }
</style>
