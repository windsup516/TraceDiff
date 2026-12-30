import { execFileSync } from 'node:child_process'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/vite'

export default defineConfig(({ mode }) => {
  const offline = mode === 'standalone'
  const samples = offline
    ? execFileSync(
        process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3'),
        [
          '-c',
          'from tracediff.demo import samples;import json;print(json.dumps(samples(),separators=(",",":")))',
        ],
        { cwd: '..', encoding: 'utf8' },
      ).trim()
    : '[]'
  return {
    plugins: [react(), tailwind()],
    define: { __TRACEDIFF_SAMPLES__: samples },
    build: {
      outDir: offline ? '../dist/web' : '../tracediff/static',
      emptyOutDir: true,
      target: 'es2022',
      license: { fileName: 'THIRD_PARTY_LICENSES.md' },
      ...(offline
        ? {
            assetsInlineLimit: 1_000_000,
            modulePreload: false,
            rolldownOptions: { output: { codeSplitting: false } },
            chunkSizeWarningLimit: 900,
          }
        : {}),
    },
    server: {
      host: '127.0.0.1',
      proxy: {
        '/api': {
          target: 'http://127.0.0.1:8765',
          changeOrigin: true,
          configure(proxy) {
            proxy.on('proxyReq', (request) => request.setHeader('Origin', 'http://127.0.0.1:8765'))
          },
        },
      },
    },
  }
})
