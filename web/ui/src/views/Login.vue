<script setup>
import Brand from '../components/Brand.vue'
import { computed, ref } from 'vue'
import { api, login, loadSession, session } from '../api.js'
import { t, prefs } from '../i18n.js'
import { limits, userOk, passwordOk } from '../limits.js'

const user = ref('')
const password = ref('')
const error = ref('')
const busy = ref(false)
const password2 = ref('')
// first visit: the user sets login and password (minimum length from the server, typed twice)
const problem = computed(() => !session.setup ? ''
  : user.value && !userOk(user.value) ? t('badUser', limits.user_min, limits.user_max)
  : password.value && !passwordOk(password.value) ? t('weakN', limits.password_min, limits.password_max)
  : password2.value && password2.value !== password.value ? t('mismatch') : '')
const ready = computed(() => user.value && password.value && (!session.setup || (password2.value && !problem.value)))

async function submit() {
  busy.value = true
  error.value = ''
  try {
    if (session.setup) {
      await api('setup', { method: 'POST', body: { user: user.value, password: password.value } })
      await loadSession()
    } else {
      await login(user.value, password.value)
    }
  } catch (e) {
    error.value = e.status === 429 ? t('tooMany') : e.key === 'already_set' ? t('alreadySet')
      : session.setup ? (e.key === 'bad_user' ? t('badUser', limits.user_min, limits.user_max) : e.key === 'weak_password' ? t('weakN', limits.password_min, limits.password_max) : e.message) : t('badCredentials')
    if (e.key === 'already_set') await loadSession()
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="login-wrap">
    <form class="card login" @submit.prevent="submit">
      <div class="row between">
        <div class="login-brand">
          <Brand :size="46" />
          <span v-if="session.package === 'awg-manager'" class="wordmark">awg<em>-manager</em></span>
          <span v-else-if="session.package" class="wordmark">{{ session.package }}</span>
        </div>
        <div class="seg">
          <button type="button" :class="{ on: prefs.lang === 'ru' }" @click="prefs.lang = 'ru'">RU</button>
          <button type="button" :class="{ on: prefs.lang === 'en' }" @click="prefs.lang = 'en'">EN</button>
        </div>
      </div>
      <h1>{{ session.setup ? t('firstSetup') : t('signIn') }}</h1>
      <p v-if="session.setup" class="hint">{{ t('firstSetupHint') }}</p>
      <div class="field">
        <label for="user">{{ t('login') }}</label>
        <input id="user" v-model.trim="user" class="input" autocomplete="username" autocapitalize="none" spellcheck="false" autofocus />
      </div>
      <div class="field">
        <label for="pw">{{ t('password') }}</label>
        <input id="pw" v-model="password" class="input" type="password" :autocomplete="session.setup ? 'new-password' : 'current-password'" />
      </div>
      <div v-if="session.setup" class="field">
        <label for="pw2">{{ t('repeatPassword') }}</label>
        <input id="pw2" v-model="password2" class="input" type="password" autocomplete="new-password" />
      </div>
      <div v-if="problem" class="error-text">{{ problem }}</div>
      <button class="btn primary wide" :class="{ busy }" :disabled="busy || !ready">{{ session.setup ? t('firstSetupGo') : t('signIn') }}</button>
      <div v-if="error" class="error-text" role="alert">{{ error }}</div>
    </form>
  </div>
</template>

<style>
.login-wrap { min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 20px; }
.login { width: min(440px, 100%); display: flex; flex-direction: column; gap: 18px; padding: 34px 36px 36px; }
.login h1 { font-size: 24px; margin: 6px 0 0; }
.login .input { height: 44px; font-size: 15px; }
.login-brand { display: flex; align-items: center; gap: 12px; min-width: 0; }
/* as in the logo: "awg" in text color, "-manager" in lilac */
.wordmark { font-size: 26px; font-weight: 500; letter-spacing: -.01em; line-height: 1; white-space: nowrap; }
.wordmark em { font-style: normal; color: #8f9ee6; }
:root:not(.dark) .wordmark em { color: #6676d6; }
.btn.wide { width: 100%; height: 46px; font-size: 15px; }
.error-text { color: var(--bad); font-size: 13px; }
</style>
