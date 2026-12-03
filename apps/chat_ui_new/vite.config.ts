import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Dev server MUST stay on 127.0.0.1:5173.
// The backend allow-lists http://127.0.0.1:5173 and http://localhost:5173 for CORS and WebSocket
// origins (makima/api/app.py::_allowed_ui_origins). Changing the port requires setting
// MAKIMA_UI_ALLOWED_ORIGINS on the backend. Stop any other dev server using 5173 first.
export default defineConfig(({ mode }) => ({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true },
      '/health': { target: 'http://127.0.0.1:8000', changeOrigin: true },
      // Also covers /ws/voice (prefix match).
      '/ws': { target: 'ws://127.0.0.1:8000', ws: true, changeOrigin: true },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 600,
  },
  esbuild: {
    drop: mode === 'production' ? ['console', 'debugger'] : [],
  },
}));
