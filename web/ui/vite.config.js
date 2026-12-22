import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath } from 'node:url'

// документация лежит в docs/ репозитория; при сборке в контейнере она подключена как /docs
const docs = process.env.DOCS_DIR || fileURLToPath(new URL('../../docs', import.meta.url))

export default defineConfig({
  plugins: [vue()],
  base: './',
  resolve: { alias: { '@docs': docs } },
  server: { fs: { allow: ['.', docs] } },
  build: { outDir: 'dist', emptyOutDir: true, assetsDir: 'assets', sourcemap: false, assetsInlineLimit: 0 },
})
