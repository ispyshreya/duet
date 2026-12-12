/// <reference types="vitest/config" />
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const BACKEND = 'http://127.0.0.1:8765'

// `npm run dev` serves the app with hot reload on :5173 and forwards /api and /auth to the backend.
// The backend only accepts its own Host and Origin, so the proxy presents those.
const forward = {
  target: BACKEND,
  changeOrigin: true,
  headers: { Origin: BACKEND },
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { host: '127.0.0.1', port: 5173, proxy: { '/api': forward, '/auth': forward } },
  build: { outDir: 'dist', sourcemap: false },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    restoreMocks: true,
  },
})
