# 06 — Native Polyglot Sidecars & React/TypeScript Frontends

This document covers Makima's compiled native Rust/Node workers under `native/`, the visual design system specification, and a structural engineering breakdown of both frontends (`apps/chat_ui` and `apps/chat_ui_new`).

---

## 1. Native Polyglot Sidecars (`native/`)

To bypass Python GIL, GC pause, regex backtracking, or DOM/process-enumeration overhead on hot desktop paths, Makima delegates performance-critical tasks to standalone native binaries/ESM scripts and gracefully falls back to pure-Python equivalents if binaries are absent or mocked in unit tests.

```text
Python Caller                         Native Worker                      Fallback
makima/tools/os/processes.py   ───►   native/makima_proc (Rust)    ───►  psutil
makima/tools/desktop/screen.py ───►   native/makima_screen (Rust)  ───►  Win32 ctypes/Pillow
makima/tools/filesystem/safe_io───►   native/makima_search (Rust)  ───►  Python os.walk + re
makima/tools/web_search.py &   ───►   (No runtime Node call)      ───►  DNS-pinned httpx +
  makima/tools/browser/fetcher.py     fetcher.mjs is legacy-only          BeautifulSoup4 +
                                                                          sanitize_untrusted_html()
makima/overlay/main.py         ───►   makima_island.exe (Rust)     ───►  hud_native_island.py (Tkinter)
```

| Sidecar | Toolchain & Crates/Libs | Interface & Internal Design | Observed Implementation Notes |
| :--- | :--- | :--- | :--- |
| **`makima_island`** | Rust 2021 (`windows-sys 0.59`, `serde`, `serde_json`) | `#![windows_subsystem = "windows"]` pure Win32 popup window (`WS_EX_LAYERED \| WS_EX_TOPMOST \| WS_EX_TOOLWINDOW`). Uses `SetLayeredWindowAttributes(..., 0x00010101, 0, LWA_COLORKEY)`, double-buffered GDI (`CreateCompatibleDC` + `BitBlt`), global hotkey `Alt+Space` (`RegisterHotKey`), `Esc`/`Space` `WM_KEYDOWN`, drag via `SC_MOVE \| 2`, 30ms `WM_TIMER` loop with 10s inactivity collapse, and persistent `~/.makima/island_settings.json` for 7 BGR swatches. | `State::Thinking` and `smoothed_volume` exist in `AppState`, **but `makima_island/src/main.rs` has no WebSocket or audio input loop wired yet**—waveform bars stay at flat 4px dots until live audio/WS IPC is added. |
| **`makima_proc`** | Rust 2021 (`windows-sys 0.59`, `serde`, `serde_json`) | Subcommands: `list --limit N --sort-by cpu\|mem\|pid\|name`, `info --pid\|--name`, `terminate --pid\|--name [--force]`. Uses `CreateToolhelp32Snapshot`, `OpenProcess`, `K32GetProcessMemoryInfo`, `GetProcessTimes`, `QueryFullProcessImageNameW`, `TerminateProcess`. | Explicitly guards PID `0`, PID `4` (System), and `GetCurrentProcessId()`. Outputs structured JSON (`ProcessItem[]`, `ProcessDetailResponse`, `TerminateResponse`). |
| **`makima_screen`** | Rust 2021 (`windows-sys 0.59`, `serde`, `serde_json`, `png 0.18`) | Flags: `--title`, `--hwnd`, `--output`, `--desktop`, `--screen\|--active`. Enables Per-Monitor DPI v2 (`SetProcessDpiAwarenessContext(-4)`) and attaches via `OpenInputDesktop` / `OpenDesktopA("default")`. Capture cascade: `PrintWindow(PW_RENDERFULLCONTENT=2)` -> `PrintWindow(0)` -> `BitBlt`. Extracts 32-bit DIB bits, swaps BGRA->RGBA (`alpha=255`), and writes fast PNGs to `~/.makima/captures/`. | Guarantees GDI DC/bitmap cleanup on every exit path and returns `CaptureResult` JSON with elapsed milliseconds and `WindowRect`. |
| **`makima_search`** | Rust 2021 (`regex 1.10`, `glob 0.3`, `serde`) | Args: `--query/-q`, `--path/-p`, `--workspace/-w`, `--pattern`, `--max-results/-m` (default `50`), `--case-sensitive`. Walks filesystem skipping `DEFAULT_IGNORED_DIRS` (`.git`, `node_modules`, `target`, `dist`, `.snapshots`, `__pycache__`, `.venv`, etc.), streams files via 64KB `BufReader`, compiles regex DFA (falling back to escaped literal), and emits JSON `[{file, line, content}]`. | Truncates matched previews via UTF-8 character boundary iteration (`chars().take(200)`) so multi-byte UTF-8 lines never panic. |
| **`makima_web/fetcher.mjs`** | Node.js ESM (zero external npm packages; `node:util` `parseArgs` + built-in `fetch`) | Args: `-u/--url`, `-m/--max-length`, `--max-chars`, `-t/--timeout`, `--raw-html`, `--mock-html`. Strips comments, `<script>`, `<style>`, `<nav>`, `<header>`, `<footer>`, `<aside>`, `<form>`, `<svg>`, `<iframe>`, `<noscript>`; prefers `<article>`/`<main>` if `> 100` chars; preserves block newlines; decodes HTML entities and strips invisible codepoints (`\u200B-\u200D\uFEFF\u2060\u00AD`). | **Standalone/legacy script only**: Python `makima/tools/browser/fetcher.py` (`execute_node_fetcher`, `fetch_web_page`) and `makima/tools/web_search.py` (`fetch_page`) no longer spawn `fetcher.mjs`; they route directly through DNS-pinned `_safe_http_get()` + `sanitize_untrusted_html()` so all fetches enforce SSRF IP blocking, `browser.allowed_domains`, and hidden-CSS sanitization consistently. |

---

## 2. Design Systems (`design-system/makima/MASTER.md` vs `apps/chat_ui_new`)

Two visual specifications exist in the repository:
1. **`design-system/makima/MASTER.md`** ("Swiss Precision Architectural Instrument"): Top bar chrome eliminated (`y = 0`), 240px obsidian rail, deep obsidian dark (`#09090B`) / platinum zinc light (`#F4F4F5`) with crimson accent (`#F43F5E` / `#BE123C`), typography `Space Grotesk` + `IBM Plex Sans` + `JetBrains Mono`.
2. **`apps/chat_ui_new/UI_SPEC.md` & `src/styles/tokens.css`**: Implements its own semantic RGB-channel token system supporting dark/light themes (`--c-canvas` `#0B0B0D` dark / warm off-white `#F6F4EF` light, gold accent `232 197 71` dark / `138 95 0` light, `--topbar-h: 44px`, `--threads-w: 280px`, `--inspector-w: 400px`, `--measure: 72ch`), typography `Geist Variable` / `Inter` / `Noto Sans Devanagari` + `Geist Mono` / `JetBrains Mono`, WCAG AA contrast targets, and UI UX Pro Max skill governance in `AGENTS.md`.

---

## 3. Production Frontend (`apps/chat_ui/`)

FastAPI mounts `apps/chat_ui/dist` at `/` by default (configurable via `MAKIMA_UI_DIST_DIR` and `MAKIMA_SERVE_UI`).

### 3.1 Stack & Modules (`apps/chat_ui/`)
- **Dependencies**: React `^18.3.1`, TypeScript `^5.6`, Vite `^5.4`, Tailwind CSS `^3.4`, `lucide-react`, `dompurify`, `mermaid`, `react-markdown`, `remark-gfm`, Vitest + Playwright (`@axe-core/playwright`).
- **Dev Proxy (`vite.config.ts`)**: Listens on `127.0.0.1:5173`, proxying `/api`, `/health`, and WebSocket `/ws` (including `/ws/voice`) to `127.0.0.1:8000`.
- **File Map**:
  - `src/App.tsx` (~2,631 lines): Monolithic application shell coordinating sessions, settings modal, plugins modal, 3 main views (`chat`, `artifacts`, `telemetry`), demo mode, keyboard shortcuts, command bar, Canvas split panel, and WebSocket event dispatch (`message`, `chunk` with `requestAnimationFrame` delta batching, `permission_request`, `tool_call`, `tool_result`, `thought`, `status`, `artifact_ready`, `error`, `task_cancelled`).
  - `src/api.ts`: Envelope-aware typed REST wrapper matching `makima/api/app.py` (`{settings}`, `{sessions}`, `{connectors}`, `{tools}`, `{plugins}`, `{catalog}`) + `ApiError` / `userFacingError()`.
  - `src/hooks/useMakimaSocket.ts`: Manages `/ws` lifecycle with exponential reconnect (`min(8000, 750 * 2^retry)`), 20s `ping` heartbeat, `activeTaskId`/`interruptedTaskId` tracking, and `cancel_task`.
  - `src/session.ts`: Persists versioned `makima.session` in `localStorage` capped at `MAX_SESSION_BYTES = 2_000_000` (trims to last 20 messages cleanly and clears `pending: true` stubs on cold load), plus `generateChatTitle()` heuristic preserving technical uppercase acronyms.
  - `src/artifacts.ts` & `src/components/ArtifactCard.tsx`: Normalizes 14 artifact kinds, sanitizes HTML/SVG with `DOMPurify`, restricts URL schemes (`https:`, localhost `http:`, `blob:`, `data:image|audio|video`), detects fenced code/Mermaid/CSV/JSON/Markdown tables and workspace file links (`.pdf`, `.docx`, `.xlsx`, `.pptx`, `.html` -> `/api/workspace/files/...`).
  - `src/components/VoiceControl.tsx`: Implements a 6-state **Jarvis Voice State Machine** (`off`, `ambient`, `live`, `speaking`, `followup`, `error`):
    - **`ambient`**: Continuous Web Speech API (`SpeechRecognition`/`webkitSpeechRecognition`) scanning English/Hindi recognition transcripts for configurable `wake_words` (`makima`, `hey makima`, `jarvis`, `suno makima`). Plays WebAudio wake/standby sine chimes.
    - **`live` & `speaking`**: Captures mic via `AudioContext` + `ScriptProcessorNode(4096)`, downsamples PCM16 to **16 kHz**, streams over `/ws/voice`, and plays downstream **24 kHz PCM16** chunks sequentially (`AudioBufferSourceNode` scheduling). Includes client-side RMS barge-in (`rms > 0.22` cancels audio playback immediately) and **follow-up countdown window** (`rms > 0.035` re-triggers live listening; timeout returns to `ambient`).
  - `src/components/WorkspacePanels.tsx`: Houses `ArtifactWorkspace`, `TelemetryWorkspace` (live CPU/RAM/disk gauges + prompt cache hit/savings banner + provider/connector status + pausable event stream), and `CanvasPanel` (edit/preview/split editor with debounced Mermaid/chart preview and "Ask Makima" inline refactor bar).
  - `src/components/ModelPicker.tsx`, `PluginsModal.tsx`, `SettingsModal.tsx`, `ChatMessage.tsx`.

---

## 4. Next-Gen Frontend Rewrite (`apps/chat_ui_new/`)

`apps/chat_ui_new` is a modular, strict-TypeScript + Zustand rebuild governed by `UI_SPEC.md` and `AGENTS.md`.

### 4.1 Architecture (`apps/chat_ui_new/src/`)
- **Dependencies**: React `^18.3.1`, Zustand `^5.0.2`, `clsx`, `lucide-react`, `mermaid` `^12.3.0`, `react-markdown` `^10.1.0`, `rehype-sanitize` `^6.0.0`, `remark-gfm` `^4.0.1`, Vitest + Testing Library + jsdom.
- **State Store Decomposition (`src/state/`)**:
  - `ui.ts`: Layout & navigation (`view`: `chat` | `library` | `system` | `extensions` | `settings`, dark/light theme in `nx:theme`, responsive `< 1100px` mutually exclusive drawers, `activeSessionId`, `selectedMessage`).
  - `connection.ts`: `ConnectionManager` singleton with exponential backoff (`1s..15s + jitter`), `25s` ping / `10s` pong timeout watchdog, `document.hidden` timer pause, single-item `offlineQueue`, and **strict `session_id` invariant** throwing on empty `session_id` in `user_message`.
  - `runs.ts`: Pure `runReducer(state, event)` mapping `ServerEvent`s cleanly to `RunState` per `task_id` (`steps`, `thought`, `finalMessage`, `permissionRequest`, `error`, `cancelled`).
  - `sessions.ts`: Normalized `{ byId, ids }` store with abortable search (`AbortController`) and optimistic `patchSession` / `deleteSession` with rollback snapshots.
  - `settings.ts` & `artifacts.ts`: Differential-patch settings store (422 rollback) and artifact collection store.
- **Feature Views (`src/features/`)**:
  - `chat/`: `ChatView`, `MessageList`, `Message`, `EmptyChat`, `RunIndicator`, `Composer` (per-session drafts in `nx:draft:<id>`, IME `isComposing` guard, queued follow-up message while running, Fast/Deep & Thinking toggles), and `ApprovalCard` (`role="alertdialog"`, risk badge, monotonic 120s countdown, initial focus on **Deny** for high-risk calls, single-response lock).
  - `inspector/`: `InspectorPanel` (Trace & Artifacts tabs), `TraceView` (steps summary + >150 step pagination), `StepRow`, and `ArtifactView` (200 KB truncation guard, lazy-loaded `ChartViewer` & `DiagramViewer`, `HtmlViewer` using strict `<iframe sandbox="" referrerpolicy="no-referrer" srcDoc={...}>` with opt-in `allow-scripts` only—never `allow-same-origin`—plus `CodeViewer`, `DiffViewer`, `JsonViewerWrapper`, `TableViewer`, `MarkdownViewer`, `MediaViewer`).
  - `threads/`, `library/`, `extensions/` (`ConnectorsTab`, `ToolsTab`, `PluginsTab`), `system/`, `settings/` (`General`, `Model`, `Voice`, `Advanced`), and lazy-loaded `dev/Gallery.tsx` (excluded in production builds via `import.meta.env.DEV` + `?dev`).
- **Hardening**: `index.html` ships a strict `Content-Security-Policy`, Vite strips `console`/`debugger` in production, and theme flashes are prevented by pre-paint inline `<script>`.

### 4.2 Verified Gaps & Status in `apps/chat_ui_new`
1. **REST Envelope Unwrapping (`src/protocol/api.ts`) — Resolved**:
   - `api.ts` now unwraps the backend envelope objects (`{ settings }`, `{ sessions }`, `{ session }`, `{ connectors }`, `{ tools }`, `{ plugins }`, `{ catalog }`) via `unwrap<T>` matching `makima/api/app.py`.
2. **Polling Hook (`src/features/system/SystemView.tsx`) — Resolved**:
   - `SystemView.tsx` now tracks `lastUpdatedRef` with an empty `[]` `useEffect` dependency array so the 10s interval and 1s ticker do not reset/churn on state updates.
3. **Voice Streaming Not Yet Wired**:
   - `VoiceServerEvent`/`VoiceClientFrame` types and `/api/voice/capabilities` are defined in `src/protocol/`, and `VoiceSettings.tsx` configures preferences, but no `/ws/voice` WebSocket audio capture/playback client is wired into `ChatView`/`Composer` yet.
