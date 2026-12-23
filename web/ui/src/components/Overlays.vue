<script setup>
// Shared layers: confirmations, toasts, long operation bar
import { ref, watch } from 'vue'
import { dialog, answer, toasts, dismiss } from '../ui.js'
import { t } from '../i18n.js'
import { busy } from '../store.js'
import { jobState } from '../jobs.js'
import Modal from './Modal.vue'
import Icon from './Icon.vue'

const typed = ref('')
const choice = ref(null)
const secret = ref('')
watch(() => dialog.open, (o) => { if (o) { typed.value = ''; secret.value = ''; choice.value = dialog.choices ? dialog.choices[0][0] : null } })
// strictly boolean: Vue treats '' as disabled
const okDisabled = () => (!!dialog.word && typed.value.trim() !== dialog.word) || (dialog.password && !secret.value)
function ok() {
  const v = dialog.choices ? choice.value : true
  answer(dialog.password ? { value: v, password: secret.value } : v)
}
</script>

<template>
  <Modal v-if="dialog.open" :title="dialog.text" @close="answer(dialog.buttons ? 'stay' : false)">
    <p v-if="dialog.warn" class="dialog-warn">{{ dialog.warn }}</p>
    <div v-if="dialog.choices" class="field">
      <label v-for="[v, label, hint] in dialog.choices" :key="v" class="radio" :class="{ on: choice === v }">
        <input v-model="choice" type="radio" :value="v" />
        <span><b>{{ label }}</b><br v-if="hint" /><span v-if="hint" class="muted small">{{ hint }}</span></span>
      </label>
    </div>
    <div v-if="dialog.word" class="field">
      <label>{{ t('typeToConfirm', dialog.word) }}</label>
      <input v-model="typed" class="input mono" autocomplete="off" @keydown.enter="!okDisabled() && ok()" />
    </div>
    <div v-if="dialog.password" class="field">
      <label>{{ t('confirmPassword') }}</label>
      <input v-model="secret" type="password" class="input" autocomplete="current-password" @keydown.enter="!okDisabled() && ok()" />
    </div>
    <template #foot>
      <template v-if="dialog.buttons">
        <button v-for="[v, label, kind] in dialog.buttons" :key="v" class="btn" :class="kind" @click="answer(v)">{{ label }}</button>
      </template>
      <template v-else>
        <button class="btn" @click="answer(false)">{{ t('cancel') }}</button>
        <button class="btn" :class="dialog.danger ? 'danger solid' : 'primary'" :disabled="okDisabled()" @click="ok">{{ t('yes') }}</button>
      </template>
    </template>
  </Modal>

  <div v-if="jobState.op || busy" class="busybar glass" role="status">
    <span class="spinner"></span>
    <span>{{ jobState.offline ? t('reconnecting') : t('job.' + (jobState.op || busy.op)) }}</span>
  </div>

  <div class="toasts" aria-live="polite">
    <div v-for="x in toasts" :key="x.id" class="toast" :class="{ err: x.err }">
      <span>{{ x.text }}</span>
      <button :aria-label="t('close')" @click="dismiss(x.id)"><Icon name="x" :size="16" /></button>
    </div>
  </div>
</template>
