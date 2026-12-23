import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Vercel builds the frontend as a standalone static site (base `/`, output `dist`).
// Other builds are served by Django from /static/ (output backend/frontend_dist).
const isVercel = Boolean(process.env.VERCEL)

export default defineConfig(({ command }) => ({
  plugins: [react()],
  base: command === 'build' ? (isVercel ? '/' : '/static/') : '/',
  build: {
    outDir: isVercel ? 'dist' : '../backend/frontend_dist',
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/docs': 'http://127.0.0.1:8000',
    },
  },
}))
