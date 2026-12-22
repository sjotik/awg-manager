<script setup>
// Крупный QR-код клиента прямо из списка: сканировать телефоном, скопировать или скачать конфиг
import { onMounted, ref } from 'vue'
import { t } from '../i18n.js'
import { api, fileUrl } from '../api.js'
import { notify } from '../ui.js'
import Modal from './Modal.vue'
import Icon from './Icon.vue'

const props = defineProps({ name: String })
const emit = defineEmits(['close'])
const config = ref(null)
const qr = ref(null)
const failed = ref(false)               // картинка не пришла — убрать спиннер
onMounted(async () => {
  try {
    config.value = (await api(`clients/${props.name}/config`)).config
    qr.value = fileUrl(`clients/${props.name}/qr.svg`, { t: Date.now() })
  } catch (e) { config.value = ''; notify(e.message, true) }
})
async function copy() { await navigator.clipboard.writeText(config.value); notify(t('copied')) }
</script>

<template>
  <Modal :title="name" @close="emit('close')">
    <div class="qr-big">
      <img v-if="qr" :src="qr" :alt="'QR ' + name" @error="qr = null; failed = true" />
      <span v-else-if="!failed && config !== ''" class="spinner"></span>
    </div>
    <template #foot>
      <button class="btn" :disabled="!config" @click="copy"><Icon name="copy" :size="16" />{{ t('copy') }}</button>
      <a class="btn" :href="fileUrl(`clients/${name}/conf`)"><Icon name="download" :size="16" />{{ t('download') }}</a>
      <button class="btn primary" autofocus @click="emit('close')">{{ t('close') }}</button>
    </template>
  </Modal>
</template>

<style>
.qr-big { display: flex; justify-content: center; align-items: center; min-height: 200px; }
.qr-big img { width: min(420px, 78vw); height: auto; aspect-ratio: 1; background: #fff; border-radius: 16px; padding: 12px; }
</style>
