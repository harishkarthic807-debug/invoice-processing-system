import process from 'node:process'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  const fileEnv = loadEnv(mode, process.cwd(), 'VITE_')
  const allowedHost = (process.env.VITE_ALLOWED_HOST || fileEnv.VITE_ALLOWED_HOST || '').trim()
  const apiProxyTarget = (process.env.VITE_API_PROXY_TARGET || fileEnv.VITE_API_PROXY_TARGET || '').trim()
  const server = {
    strictPort: true,
    proxy: {
      '/api': {
        target: apiProxyTarget || 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  }

  if (allowedHost) {
    server.allowedHosts = [allowedHost]
  }

  return {
    plugins: [react()],
    server,
  }
})
