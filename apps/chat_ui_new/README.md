# Makima Chat UI (`chat_ui_new`)

A standalone desktop and tablet chat interface for the Makima Agentic Workspace. Built with React 18, TypeScript (strict mode), Vite, Zustand, and Tailwind CSS using semantic design tokens.

---

## Getting Started

### Prerequisites
- Node.js 18+
- npm 9+

### Installation
From this directory (`apps/chat_ui_new`):
```bash
npm install
```

---

## Development

Start the local Vite development server:
```bash
npm run dev
```
The application will be available at `http://127.0.0.1:5173`.

> **Note**: The backend WebSocket and API origin whitelist includes `http://127.0.0.1:5173` and `http://localhost:5173`. The dev server binds strictly to port 5173.

### Dev Gallery
To inspect foundation UI components, design tokens, and state variations during development:
```
http://127.0.0.1:5173/?dev
```
*(The dev gallery is tree-shaken and excluded from production bundles).*

---

## Testing & Quality

### Type Check & Linting
```bash
npm run lint
```
Runs `tsc --noEmit` in strict mode with zero implicit any and strict null checks.

### Unit & Integration Tests
```bash
npm run test
```
Runs the full Vitest suite (all protocol, state reducers, viewers, settings, extensions, and hardening tests).

---

## Production Build

To produce the optimized production assets in `dist/`:
```bash
npm run build
```

The production build includes:
- Strict Content Security Policy (`index.html`)
- Code-split dynamic chunks (`Mermaid`, `SettingsView`, `SystemView`, `ExtensionsView`)
- Zero console statements or development galleries
- Sandboxed artifact viewers (`iframe sandbox="" referrerpolicy="no-referrer"`)

---

## Serving via Makima Backend

To serve this production build directly from the Makima FastAPI backend:

1. Build the production assets:
   ```bash
   npm run build
   ```
2. Point the backend environment variable `MAKIMA_UI_DIST_DIR` to the absolute path of the `dist` folder:

   **Windows (PowerShell):**
   ```powershell
   $env:MAKIMA_UI_DIST_DIR = "C:\code\makima_v2\apps\chat_ui_new\dist"
   python -m makima.api.app
   ```

   **Linux / macOS:**
   ```bash
   export MAKIMA_UI_DIST_DIR="/path/to/makima_v2/apps/chat_ui_new/dist"
   python -m makima.api.app
   ```

3. Open your browser to the Makima backend URL (e.g., `http://127.0.0.1:8080`).
