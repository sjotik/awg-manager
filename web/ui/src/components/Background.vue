<script setup>
// Фон как в утверждённом макете: «Аврора» — четыре больших размытых пятна медленно переливаются (canvas);
// на странице входа поверх — «Созвездие»: плывущие точки, близкие соединены линиями, курсор притягивает связи.
// Анимация останавливается, когда вкладка скрыта, при «уменьшить движение» и при паузе (класс paused).
import { onMounted, onUnmounted, ref, watch } from 'vue'

const props = defineProps({ stars: Boolean })
const cv = ref(null)
let ctx, W = 0, H = 0, raf = 0, blobs = [], pts = []
const t0 = performance.now()
const mouse = { x: 0, y: 0 }
const rnd = (a, b) => a + Math.random() * (b - a)
const dark = () => document.documentElement.classList.contains('dark')
const PAL = { light: ['#3b6ef5', '#12b5a6', '#8b5cf6'], dark: ['#5b8cff', '#2dd4bf', '#a78bfa'] }
const rgba = (hex, a) => { const n = parseInt(hex.slice(1), 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})` }
const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches || document.documentElement.classList.contains('paused')

function initStars() {
  const n = Math.round(Math.min(140, (W * H) / 11000))
  pts = Array.from({ length: n }, () => ({ x: rnd(0, W), y: rnd(0, H), vx: rnd(-0.25, 0.25), vy: rnd(-0.25, 0.25) }))
}
function resize() {
  const dpr = Math.min(2, devicePixelRatio || 1)
  W = innerWidth; H = innerHeight
  cv.value.width = W * dpr; cv.value.height = H * dpr
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  if (props.stars) initStars()
  draw(performance.now() - t0, true)
}
function aurora(t, d, c) {
  const cols = [c[0], c[1], c[2], c[0]]
  ctx.globalCompositeOperation = d ? 'lighter' : 'multiply'
  for (const b of blobs) {
    const x = W * (0.5 + 0.38 * Math.sin(t * b.sx + b.ph)), y = H * (0.5 + 0.38 * Math.cos(t * b.sy + b.ph * 1.3))
    const r = Math.max(W, H) * b.r
    const g = ctx.createRadialGradient(x, y, 0, x, y, r)
    g.addColorStop(0, rgba(cols[b.k], d ? 0.32 : 0.22)); g.addColorStop(1, rgba(cols[b.k], 0))
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H)
  }
  ctx.globalCompositeOperation = 'source-over'
}
function stars(d, c, move) {
  const R = 130
  if (move) for (const p of pts) { p.x += p.vx; p.y += p.vy; if (p.x < 0 || p.x > W) p.vx *= -1; if (p.y < 0 || p.y > H) p.vy *= -1 }
  const all = mouse.x ? [...pts, mouse] : pts
  ctx.lineWidth = 1
  for (let i = 0; i < all.length; i++) for (let j = i + 1; j < all.length; j++) {
    const dist = Math.hypot(all[i].x - all[j].x, all[i].y - all[j].y)
    if (dist < R) { ctx.strokeStyle = rgba(c[0], (1 - dist / R) * (d ? 0.35 : 0.25)); ctx.beginPath(); ctx.moveTo(all[i].x, all[i].y); ctx.lineTo(all[j].x, all[j].y); ctx.stroke() }
  }
  ctx.fillStyle = rgba(c[0], d ? 0.8 : 0.6)
  for (const p of pts) { ctx.beginPath(); ctx.arc(p.x, p.y, 1.8, 0, 7); ctx.fill() }
}
function draw(t, force) {
  if (!force && (document.hidden || still())) return
  const d = dark(), c = d ? PAL.dark : PAL.light
  ctx.clearRect(0, 0, W, H)
  aurora(t, d, c)
  if (props.stars) stars(d, c, !force)
}
function loop(now) { draw(now - t0); raf = requestAnimationFrame(loop) }
const move = (e) => { mouse.x = e.clientX; mouse.y = e.clientY }
const out = () => { mouse.x = 0; mouse.y = 0 }
const redraw = () => draw(performance.now() - t0, true)
let mo
onMounted(() => {
  ctx = cv.value.getContext('2d')
  blobs = [0, 1, 2, 3].map((k) => ({ k, r: rnd(0.35, 0.55), sx: rnd(0.00006, 0.00012), sy: rnd(0.00005, 0.0001), ph: rnd(0, 6) }))
  resize()
  addEventListener('resize', resize); addEventListener('mousemove', move); document.addEventListener('mouseleave', out)
  mo = new MutationObserver(redraw)           // смена темы — перерисовать сразу, даже если анимация на паузе
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
  raf = requestAnimationFrame(loop)
})
onUnmounted(() => {
  cancelAnimationFrame(raf); mo?.disconnect()
  removeEventListener('resize', resize); removeEventListener('mousemove', move); document.removeEventListener('mouseleave', out)
})
watch(() => props.stars, (s) => { if (s) initStars(); redraw() })
</script>

<template>
  <canvas ref="cv" class="bg-canvas" aria-hidden="true"></canvas>
</template>

<style>
.bg-canvas { position: fixed; inset: 0; width: 100vw; height: 100vh; z-index: -1; pointer-events: none; display: block; }
</style>
