<script setup>
// Panel docs: the same files as in the repository (docs/panel.md, docs/panel.en.md), with screenshots
import { computed, nextTick, ref, watch } from 'vue'
import { prefs, t } from '../i18n.js'
import { session } from '../api.js'
import { render } from '../md.js'
import ru from '@docs/panel.md?raw'
import en from '@docs/panel.en.md?raw'

const imgs = import.meta.glob('@docs/img/*.webp', { eager: true, query: '?url', import: 'default' })
const byName = Object.fromEntries(Object.entries(imgs).map(([k, v]) => [k.split('/').pop(), v]))
const img = (src) => byName[src.split('/').pop()] || src
// <!-- awg --> … <!-- /awg -->: AmneziaWG-only parts (cascade, engine), hidden while WireGuard is open
const AWG_ONLY = /^<!-- awg -->\n[\s\S]*?^<!-- \/awg -->\n?/gm
const MARKS = /^<!-- \/?awg -->\n?/gm
const scoped = (src) => (session.cascade ? src : src.replace(AWG_ONLY, '')).replace(MARKS, '')
// the command name follows the open service; "(`awg-manager`)" names the AmneziaWG package itself and stays
const PKG = /(?<!\(`)awg-manager(?![-\w)])/g
const doc = computed(() => render(scoped(prefs.lang === 'en' ? en : ru).replace(PKG, session.package || 'awg-manager'), img))
const body = ref(null)
const zoomed = ref(null)
function jump(id) { document.getElementById('doc-' + id)?.scrollIntoView({ behavior: 'smooth', block: 'start' }) }
function click(e) {
  const im = e.target.closest('img')
  if (im) { zoomed.value = im.src; return }
  const a = e.target.closest('a[href^="#doc-"]')
  if (a) { e.preventDefault(); jump(a.getAttribute('href').slice(5)) }
}
watch(() => prefs.lang, () => nextTick(() => window.scrollTo(0, 0)))
</script>

<template>
  <div class="docs">
    <nav class="docs-toc card" :aria-label="t('docs')">
      <a v-for="h in doc.toc" :key="h.id" href="#" :class="'lv' + h.level" @click.prevent="jump(h.id)">{{ h.text }}</a>
    </nav>
    <article ref="body" class="docs-body card" @click="click" v-html="doc.html"></article>
    <div v-if="zoomed" class="overlay center docs-zoom" @click="zoomed = null"><img :src="zoomed" alt="" /></div>
  </div>
</template>

<style>
.docs { display: grid; grid-template-columns: minmax(0, 1fr) 240px; gap: 16px; align-items: start; }
.docs-toc { order: 2; position: sticky; top: 16px; display: flex; flex-direction: column; gap: 2px; padding: 14px; max-height: calc(100vh - 32px); overflow: auto; }
.docs-toc a { color: var(--muted); padding: 4px 8px; border-radius: 8px; font-size: 13px; text-decoration: none; }
.docs-toc a:hover { color: var(--text); background: color-mix(in srgb, var(--accent) 10%, transparent); }
.docs-toc a.lv3 { padding-left: 20px; font-size: 12.5px; }
.docs-body { padding: 26px 32px; line-height: 1.6; font-size: 14.5px; min-width: 0; }
.docs-body h1 { font-size: 26px; margin: 0 0 12px; }
.docs-body h2 { font-size: 20px; margin: 34px 0 10px; padding-top: 18px; border-top: 1px solid var(--line); }
.docs-body h3 { font-size: 16px; margin: 22px 0 8px; }
.docs-body p, .docs-body ul, .docs-body ol { margin: 0 0 12px; }
.docs-body li { margin: 3px 0; }
.docs-body li > ul, .docs-body li > ol { margin: 4px 0 2px; }
.docs-body b { font-weight: 650; color: var(--text); }
.docs-body code { font-family: var(--mono, ui-monospace, monospace); font-size: .92em; padding: 1px 5px; border-radius: 5px; background: color-mix(in srgb, var(--text) 8%, transparent); }
.docs-body pre { background: color-mix(in srgb, var(--text) 6%, transparent); border: 1px solid var(--line); border-radius: 10px; padding: 12px 14px; overflow: auto; }
.docs-body pre code { background: none; padding: 0; }
.docs-body img { display: block; max-width: 100%; height: auto; margin: 10px 0 16px; border-radius: 12px; border: 1px solid var(--line-strong); cursor: zoom-in; box-shadow: var(--shadow); }
.docs-body blockquote { margin: 0 0 12px; padding: 10px 14px; border-left: 3px solid var(--accent); border-radius: 0 10px 10px 0; background: color-mix(in srgb, var(--accent) 8%, transparent); }
.docs-zoom { cursor: zoom-out; padding: 24px; align-items: center; justify-content: center; }
.docs-zoom img { max-width: 100%; max-height: 100%; border-radius: 12px; box-shadow: var(--shadow); }
@media (max-width: 1100px) { .docs { grid-template-columns: 1fr; } .docs-toc { order: 0; position: static; max-height: none; flex-direction: row; flex-wrap: wrap; } .docs-toc a.lv3 { display: none; } }
</style>
