<script setup>
// Сервисы под управлением панели: состояние, установка из релиза (подпись, суммы и место проверяет сервер)
// и первичная настройка. Тот же экран — вместо панели, пока не настроен ни один сервис.
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { t } from '../i18n.js'
import { api, fileUrl, session, selectService } from '../api.js'
import { refresh, switchService } from '../store.js'
import { ask, attempt, notify } from '../ui.js'
import { go } from '../router.js'
import Icon from './Icon.vue'
import { POLL_INSTALL_MS } from '../limits.js'

defineProps({ first: Boolean })             // первый запуск: ни одного настроенного сервиса

const list = computed(() => session.services)
const installing = ref('')                  // id сервиса, который ставится
const removing = ref('')                    // id сервиса, который удаляется
const failed = ref('')
const form = reactive({ id: '', subnet: '', port: '', iface: '', endpoint: '', dns: '', ifaces: [] })
const busy = ref('')
let timer = null
onUnmounted(() => clearInterval(timer))
onMounted(async () => {
  const u = await api('update').catch(() => null)          // установка могла идти до открытия страницы
  const inst = u?.update?.install
  if (u?.update?.installing && inst?.kind === 'service') { installing.value = idOf(inst.packages?.[0]); watch() }
  if (u?.update?.installing && inst?.kind === 'remove') { removing.value = idOf(inst.packages?.[0]); watch() }
})
// свежий список сервисов (без кэша панели) — после установки и настройки
async function reload() {
  const r = await api('services').catch(() => null)
  if (r) { session.services = r.services || []; selectService(session.svc) }
}
const idOf = (pkg) => list.value.find((x) => x.package === pkg)?.id || ''

function state(s) {
  if (!s.installed) return ['idle', t('svc.notInstalled')]
  if (!s.configured) return ['warn', t('svc.notConfigured')]
  return s.active ? ['ok', t('running')] : ['bad', t('stopped')]
}

async function install(s) {
  if (!(await ask(t('svc.installQ', s.package, session.version), { warn: t('svc.installWarn') }))) return
  busy.value = s.id
  failed.value = ''
  const r = await attempt(() => api(`services/${s.id}/install`, { method: 'POST', body: {}, timeout: 170000 }))
  busy.value = ''
  if (r) { installing.value = s.id; watch() }
}

// установка идёт отдельной службой: ждём, пока пакет появится или установка закончится неудачей
function watch() {
  clearInterval(timer)
  timer = setInterval(async () => {
    const u = await api('update').catch(() => null)
    const inst = u?.update?.install
    if (!u || u.update.installing) return
    clearInterval(timer)
    if (removing.value) { await removed(inst); return }
    const id = installing.value
    installing.value = ''
    await reload()
    if (inst?.result === 'failed') { failed.value = t('updFailed', inst.log || ''); return }
    notify(t('svc.installed', list.value.find((x) => x.id === id)?.package || id))
    const s = list.value.find((x) => x.id === id)
    if (s && s.installed && !s.configured) openSetup(s)
  }, POLL_INSTALL_MS)
}

// удаление: purge пакета отдельной службой; резервная копия — по выбору, скачивается до удаления
async function remove(s) {
  const choices = s.configured ? [['backup', t('svc.removeBackup'), t('svc.removeBackupHint')], ['plain', t('svc.removePlain'), '']] : null
  const v = await ask(t('svc.removeQ', s.package), { danger: true, word: s.package, warn: t('svc.removeWarn'), choices })
  if (!v) return
  busy.value = s.id
  failed.value = ''
  if (v === 'backup' && !(await saveBackup(s))) { busy.value = ''; return }
  const r = await attempt(() => api(`services/${s.id}/remove`, { method: 'POST', body: {} }))
  busy.value = ''
  if (r) { removing.value = s.id; watch() }
}
async function saveBackup(s) {
  try {
    const res = await fetch(fileUrl('backup', { svc: s.id }), { credentials: 'same-origin' })
    if (!res.ok) throw new Error(String(res.status))
    const name = (res.headers.get('Content-Disposition') || '').match(/filename="?([^";]+)/)?.[1] || `${s.package}-backup.tar.gz`
    const a = document.createElement('a')
    a.href = URL.createObjectURL(await res.blob())
    a.download = name
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 1000)
    return true
  } catch { notify(t('svc.backupFailed'), true); return false }
}
async function removed(inst) {
  const id = removing.value
  removing.value = ''
  await reload()                              // текущий сервис удалён — selectService выберет оставшийся
  if (inst?.result === 'failed') { failed.value = t('svc.removeFailed', inst.log || ''); return }
  notify(t('svc.removed', list.value.find((x) => x.id === id)?.package || id))
  if (session.svc) switchService(session.svc); else refresh()
}

async function openSetup(s) {
  busy.value = s.id
  const r = await attempt(() => api(`services/${s.id}/suggest`))
  busy.value = ''
  if (!r) return
  Object.assign(form, { id: s.id, ...r.suggest, ifaces: r.suggest.ifaces || [] })
}

async function setup() {
  busy.value = 'setup'
  const body = { subnet: form.subnet, port: form.port, iface: form.iface, endpoint: form.endpoint, dns: form.dns }
  const r = await attempt(() => api(`services/${form.id}/setup`, { method: 'POST', body, timeout: 170000 }))
  busy.value = ''
  if (!r) return
  const id = form.id
  form.id = ''
  await reload()
  notify(t('svc.ready', list.value.find((x) => x.id === id)?.package || id))
  switchService(id)
  go('/overview')
}

function open(s) { switchService(s.id); go('/overview') }
</script>

<template>
  <div class="card svc-list">
    <h2 class="m0">{{ first ? t('svc.welcome') : t('svc.title') }}</h2>
    <p class="hint">{{ first ? t('svc.welcomeHint') : t('svc.hint') }}</p>
    <div v-for="s in list" :key="s.id" class="svc-row">
      <div class="svc-name">
        <b>{{ s.title }}</b> <span class="muted mono small">{{ s.package }}<template v-if="s.version"> v{{ s.version }}</template></span>
        <div class="small"><span class="pill" :class="state(s)[0]">{{ state(s)[1] }}</span></div>
      </div>
      <div class="row gap">
        <span v-if="installing === s.id" class="upd-line small"><span class="spinner" /> {{ t('svc.installing') }}</span>
        <span v-else-if="removing === s.id" class="upd-line small"><span class="spinner" /> {{ t('svc.removing') }}</span>
        <button v-else-if="!s.installed" class="btn" :class="{ busy: busy === s.id }" :disabled="!!busy || !!installing" @click="install(s)">
          <Icon name="download" :size="16" />{{ t('svc.install') }}</button>
        <button v-else-if="!s.configured" class="btn primary" :class="{ busy: busy === s.id }" :disabled="!!busy || form.id === s.id" @click="openSetup(s)">
          {{ t('svc.setup') }}</button>
        <button v-else-if="session.svc !== s.id || first" class="btn" @click="open(s)">{{ t('svc.open') }}</button>
        <span v-else class="muted small">{{ t('svc.current') }}</span>
        <button v-if="s.installed && installing !== s.id && removing !== s.id" class="btn danger" :class="{ busy: busy === s.id }"
                :disabled="!!busy || !!installing || !!removing" :title="t('svc.remove')" @click="remove(s)"><Icon name="trash" :size="16" /></button>
      </div>
    </div>
    <p v-if="failed" class="error">{{ failed }}</p>

    <form v-if="form.id" class="svc-form" @submit.prevent="setup">
      <h3>{{ t('svc.setupTitle', list.find((x) => x.id === form.id)?.title || '') }}</h3>
      <div class="grid2">
        <div class="field"><label>{{ t('subnet') }}</label><input v-model.trim="form.subnet" class="input mono" required /></div>
        <div class="field"><label>{{ t('svc.port') }}</label><input v-model.trim="form.port" class="input mono" inputmode="numeric" required /></div>
        <div class="field"><label>{{ t('svc.iface') }}</label>
          <select v-model="form.iface" class="input"><option v-for="i in form.ifaces" :key="i" :value="i">{{ i }}</option></select></div>
        <div class="field"><label>{{ t('svc.endpoint') }}</label><input v-model.trim="form.endpoint" class="input mono" required /></div>
        <div class="field"><label>DNS</label><input v-model.trim="form.dns" class="input mono" /></div>
      </div>
      <p class="hint">{{ t('svc.setupHint') }}</p>
      <div class="row gap">
        <button class="btn primary" :class="{ busy: busy === 'setup' }" :disabled="!!busy">{{ t('svc.setupGo') }}</button>
        <button type="button" class="btn" :disabled="busy === 'setup'" @click="form.id = ''">{{ t('cancel') }}</button>
      </div>
    </form>
  </div>
</template>

<style>
.svc-list .svc-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding: 12px 0; border-top: 1px solid var(--line); }
.svc-list .svc-row:first-of-type { border-top: 0; }
.svc-list .svc-name .pill { margin-top: 4px; display: inline-block; }
.svc-list .svc-form { margin-top: 16px; padding-top: 16px; border-top: 1px solid var(--line); }
.svc-list .svc-form h3 { margin: 0 0 12px; }
.svc-list .grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 0 16px; }
.svc-list .upd-line { display: inline-flex; align-items: center; gap: 8px; }
.svc-list .spinner { width: 14px; height: 14px; border-radius: 50%; border: 2px solid var(--line); border-top-color: var(--accent); animation: updspin .8s linear infinite; }
</style>
