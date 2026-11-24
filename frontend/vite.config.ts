import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';

const port = process.env.DIDI_PRINT_PORT || '8080';
const backend = process.env.DIDI_PRINT_BACKEND_URL || `http://127.0.0.1:${port}`;

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': { target: backend, changeOrigin: false },
      '/healthz': { target: backend, changeOrigin: false },
      '/ws': { target: backend.replace(/^http/, 'ws'), ws: true },
    },
  },
  build: {
    outDir: '../backend/app/web/static',
    emptyOutDir: true,
  },
});
