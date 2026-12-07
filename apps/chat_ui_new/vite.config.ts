import { defineConfig, loadEnv, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';

function externalizeReactRefreshPreamble(): Plugin {
  let base = '/';
  let preamblePath = '/@react-refresh-preamble';

  return {
    name: 'externalize-react-refresh-preamble',
    apply: 'serve',
    configResolved(config) {
      const rawBase = config.base || '/';
      base = rawBase;
      const withTrailing = rawBase.endsWith('/') ? rawBase : `${rawBase}/`;
      const normalizedBase = withTrailing.startsWith('/') ? withTrailing : `/${withTrailing}`;
      preamblePath = `${normalizedBase}@react-refresh-preamble`;
    },
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const reqUrl = (req as { url?: string }).url;
        if (reqUrl === preamblePath || reqUrl?.startsWith(`${preamblePath}?`)) {
          const response = res as {
            statusCode: number;
            setHeader: (name: string, value: string) => void;
            end: (body: string) => void;
          };
          response.statusCode = 200;
          response.setHeader('Content-Type', 'application/javascript; charset=utf-8');
          response.end(react.preambleCode.replace('__BASE__', base));
          return;
        }
        next();
      });
    },
    transformIndexHtml: {
      order: 'post',
      handler(html) {
        return html.replace(
          /<script type="module">\s*import\s*\{\s*injectIntoGlobalHook\s*\}\s*from\s*["'][^"']*\/@react-refresh["'];[\s\S]*?<\/script>/,
          `<script type="module" src="${preamblePath}"></script>`,
        );
      },
    },
  };
}

// Dev server MUST stay on 127.0.0.1:5173.
// The backend allow-lists http://127.0.0.1:5173 and http://localhost:5173 for CORS and WebSocket
// origins (makima/api/app.py::_allowed_ui_origins). Changing the port requires setting
// MAKIMA_UI_ALLOWED_ORIGINS on the backend. Stop any other dev server using 5173 first.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', '');
  const apiPort = (env.MAKIMA_API_PORT || '').trim() || '8080';
  const httpTarget = `http://127.0.0.1:${apiPort}`;
  const wsTarget = `ws://127.0.0.1:${apiPort}`;

  return {
    plugins: [react(), externalizeReactRefreshPreamble()],
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy: {
        '/api': { target: httpTarget, changeOrigin: true },
        '/health': { target: httpTarget, changeOrigin: true },
        // Also covers /ws/voice and /ws/hud (prefix match).
        '/ws': { target: wsTarget, ws: true, changeOrigin: true },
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
  };
});
