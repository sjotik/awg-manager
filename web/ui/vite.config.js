import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath } from 'node:url'

// docs live in the repository's docs/; the container build mounts them as /docs
const docs = process.env.DOCS_DIR || fileURLToPath(new URL('../../docs', import.meta.url))

export default defineConfig({
  plugins: [vue()],
  base: './',
  resolve: { alias: { '@docs': docs } },
  server: { fs: { allow: ['.', docs] } },
  build: { outDir: 'dist', emptyOutDir: true, assetsDir: 'assets', sourcemap: false, assetsInlineLimit: 0 },
})
