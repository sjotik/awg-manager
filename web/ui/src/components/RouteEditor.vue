<script setup>
// Выбор маршрута: каскад / напрямую / через outbound + резерв. names — один клиент или несколько (массово)
import { computed, reactive, watch } from 'vue'
import { t } from '../i18n.js'
import { api } from '../api.js'
import { outbounds, routeChoices, refresh, obHealth } from '../store.js'
import { attempt, useDirtyGuard } from '../ui.js'

const props = defineProps({ names: Array, current: Object, inline: Boolean })
const emit = defineEmits(['saved', 'cancel'])

const init = () => ({
  mode: props.current?.mode || 'cascade',
  outbound: props.current?.outbound || outbounds.value.find((o) => o.alive)?.name || outbounds.value[0]?.name || '',
  fallback: props.current?.fallback || 'blocked',
})
const form = reactive(init())
const saved = reactive({ ...form })
const busy = reactive({ v: false })
// данные с сервера приходят каждые несколько секунд: форму обновляем, только если маршрут правда изменился
// и в форме нет несохранённого выбора — иначе обновление сбросит выбор до «Сохранить»
watch(() => JSON.stringify(props.current || {}), (v, old) => {
  if (v === old || dirty()) return
  Object.assign(form, init()); Object.assign(saved, form)
})

const dirty = () => form.mode !== saved.mode || (form.mode === 'outbound' && (form.outbound !== saved.outbound || form.fallback !== saved.fallback))
const ob = computed(() => outbounds.value.find((o) => o.name === form.outbound))
const now = computed(() => {
  if (form.mode === 'direct') return t('t.seesServer')
  if (form.mode === 'cascade') return t('routeHint.cascade')
  if (!ob.value) return ''
  if (ob.value.alive) return `${ob.value.name}: ${t('alive')}${ob.value.latency_ms != null ? ', ' + ob.value.latency_ms + ' ms' : ''}. ${t('t.seesOutbound', ob.value.name)}`
  return `${ob.value.name}: ${t('dead')} → ${t('fb.' + form.fallback)}`
})

async function save() {
  busy.v = true                        // предупреждение о «напрямую» — подписью у варианта, без окна
  const body = { names: props.names, mode: form.mode, outbound: form.mode === 'outbound' ? form.outbound : null,
    fallback: form.mode === 'outbound' ? form.fallback : null }
  const r = await attempt(() => api('routes', { method: 'POST', body }), t('done'))
  busy.v = false
  if (!r) return false
  Object.assign(saved, form)
  refresh()
  emit('saved')
  return true
}
function reset() { Object.assign(form, saved) }
useDirtyGuard({ dirty, save, reset })
defineExpose({ dirty, save, reset })
</script>

<template>
  <div>
    <label v-for="m in ['cascade', 'direct', 'outbound']" :key="m" class="radio" :class="{ on: form.mode === m }">
      <input v-model="form.mode" type="radio" :value="m" :disabled="!routeChoices[m] && form.mode !== m" />
      <span class="grow">
        <b>{{ t('routeMode.' + m) }}</b> <span class="muted small">— {{ t('routeHint.' + m) }}</span>
        <span v-if="m === 'direct' && routeChoices.cascade" class="small c-warn block">⚠ {{ t('directWarn') }}</span>
        <span v-if="!routeChoices[m]" class="small muted block">{{ t('routeOff.' + m) }}</span>
        <template v-if="m === 'outbound' && form.mode === 'outbound'">
          <select v-model="form.outbound" class="input select-ob" @click.stop>
            <option v-for="o in outbounds" :key="o.name" :value="o.name">
              {{ o.name }} — {{ o.alive ? t('alive') + (o.latency_ms != null ? ' ' + o.latency_ms + ' ms' : '') : { dead: t('dead'), warn: t('probesFailShort') }[obHealth(o, true)] || t('unknown') }}
            </option>
          </select>
          <span class="label block fb-label">{{ t('fallback') }}</span>
          <span class="seg">
            <button v-for="f in ['blocked', 'cascade', 'direct']" :key="f" type="button" :class="{ on: form.fallback === f }" @click.prevent="form.fallback = f">
              {{ t('fb.' + f) }}<template v-if="f === 'direct'"> ⚠</template>
            </button>
          </span>
        </template>
      </span>
    </label>
    <p class="muted small"><b>{{ t('routeNow') }}:</b> {{ now }}</p>
    <div class="row route-foot">
      <span v-if="dirty()" class="pill warn">{{ t('changed') }}</span>
      <span class="grow"></span>
      <button v-if="!inline || dirty()" class="btn" @click="reset(); emit('cancel')">{{ t('cancel') }}</button>
      <button class="btn primary" :class="{ busy: busy.v }" :disabled="busy.v || (inline && !dirty())" @click="save">{{ t('save') }}</button>
    </div>
  </div>
</template>

<style>
.block { display: block; margin-top: 4px; }
.select-ob { margin-top: 8px; width: 100%; }
.fb-label { margin: 10px 0 6px; }
.route-foot { margin-top: 8px; }
</style>
