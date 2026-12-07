import react from '@vitejs/plugin-react'
import { resolve } from 'node:path'
import { defineConfig, loadEnv } from 'vite'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  // In development the page asks its own address for /api and the dev server passes it on to the backend.
  // DEV_API_TARGET changes where it goes. It is only read here and never reaches the page.
  const env = loadEnv(mode, process.cwd(), '')
  return {
    plugins: [react()],
    // Three pages: the free diagnosis page, the customer's own pages at /workspace/, and the internal approval page at /admin/.
    build: { rollupOptions: { input: { main: resolve(import.meta.dirname, 'index.html'), admin: resolve(import.meta.dirname, 'admin/index.html'), workspace: resolve(import.meta.dirname, 'workspace/index.html') } } },
    server: { proxy: { '/api': env.DEV_API_TARGET || 'http://127.0.0.1:8000' } },
  }
})
