# Makima Chat UI: Build Spec

Location: `apps/chat_ui_new/`. This is a fresh UI. It shares no code, styles, assets or naming with any previous UI. Do not look for or reuse anything outside this folder except the backend contract in section 7.

Stack (already scaffolded): React 18, TypeScript (strict), Vite 5, Tailwind 3 (token-driven), Zustand, lucide-react, clsx, Vitest.

Contents
- Part A: How the build is run with Antigravity (rules in AGENTS.md, prompts in GEMINI_PROMPTS.md)
- Part B: Full specification (sections 1 to 13)

---

# Part A: How the build is run (Antigravity)

The agent rules and prompts are in separate files so they stay short and are not ignored:

- `AGENTS.md`: permanent rules (anti-hallucination protocol, hard rules, workflow). Antigravity loads it automatically when this folder is the workspace.
- `GEMINI_PROMPTS.md`: how to run it, the kickoff line, one prompt per phase (section 12), and repair prompts.

Install the UI UX Pro Max skill once (`GEMINI_PROMPTS.md` section 0), open `apps/chat_ui_new` as the workspace, start each conversation with the kickoff line, paste one phase prompt, review the plan, then verify with `npm run lint`, `npm run test`, `npm run build` yourself.

---

# Part B: Full specification

## 1. Product summary

Makima is a personal AI assistant. The UI is a single-page workbench with:
- a conversation list (threads),
- a chat area with a composer,
- an inspector showing the execution trace and artifacts of the selected message,
- secondary views: Library, System, Extensions, Settings.

Primary user: one power user on a desktop, sometimes on a phone or tablet. Languages: English and Hindi (Hinglish common). The assistant can run tools, some of which need explicit approval.

Principles
1. Trust: always show what the assistant is doing (trace) and ask before risky actions.
2. Recoverability: nothing is lost on disconnect; the UI re-syncs from the server.
3. Density with clarity: many things visible, one thing emphasized.
4. Honest states: never fake streaming, never hide errors.

## 2. Information architecture

| View | Purpose | Entry |
|---|---|---|
| chat | Converse, approve tool calls, see suggestions | default |
| library | Browse artifacts and workspace files | top bar |
| system | Backend health, latency, cache, resources | top bar |
| extensions | Connectors, tools, plugins | top bar |
| settings | Preferences, model, voice, advanced | top bar |

Navigation state is in `src/state/ui.ts` (`view`). Deep links are optional (phase 6).

## 3. Layout and responsiveness

Shell grid (already in `src/styles/index.css`):
- Top bar: 44 px (`--topbar-h`).
- Threads: 280 px (`--threads-w`). Inspector: 400 px (`--inspector-w`). Main: flexible.
- Width >= 1100 px: three columns, threads and inspector collapsible.
- Width < 1100 px: threads and inspector become overlay drawers (max 92vw / 380 px) with a scrim; opening one closes the other; Escape closes.
- Width < 640 px: top bar nav shows icons only; composer sticks to the bottom with safe-area padding (`viewport-fit=cover`).
- Reading column in chat is capped at `--measure` (72ch) and centered.

Panel rules
- Collapsed state of threads and inspector persists in localStorage (`nx:threadsOpen`, `nx:inspectorOpen`) on wide screens only.
- Inspector opens automatically when a message with steps or artifacts is selected, never steals focus.

## 4. Design system

### 4.1 Color tokens
Defined in `src/styles/tokens.css` as RGB channels. Use Tailwind names: `canvas`, `panel`, `raised`, `overlay`, `line`, `line-strong`, `ink`, `ink-dim`, `ink-faint`, `accent`, `accent-ink`, `ok`, `warn`, `danger`, `info`.
- Surfaces: canvas (page) < panel (sidebars, top bar) < raised (cards, inputs) < overlay (menus, dialogs).
- Accent (gold) is used for: primary button, focus ring, selected item marker, link underline hover. Never for large fills in the reading area.
- Semantic colors always pair with an icon or label, never color alone.

### 4.2 Shape, elevation, motion
- Radius: 6 / 10 / 14 px (`rounded-sm|md|lg`). Dialogs and popovers use `shadow-pop`.
- Motion: `--dur-fast` 120 ms for hover and press, `--dur-base` 180 ms for panels and menus, `--ease-out`. Reduced motion disables transitions (already in base CSS).

### 4.3 Typography
- Sans: Geist Variable, then Inter, then system and Noto Sans Devanagari. Mono: Geist Mono, JetBrains Mono, system mono.
- Self-host fonts (woff2, `font-display: swap`, subset Latin + Devanagari). Add `@font-face` in `src/styles/fonts.css` and import it before tokens.
- Scale (px / line-height): 12/16 caption, 13/20 small, 14/22 body (default), 16/26 chat message, 18/26 heading S, 22/30 heading M, 28/36 heading L.
- Chat message text uses 16/26 at `--measure`. UI chrome uses 13 to 14.

### 4.4 Iconography
lucide-react only, 14 or 16 px, stroke 1.75. Icon-only buttons need `aria-label` and a tooltip.

### 4.5 Core components (build in `src/components/`)
Button (primary, secondary, ghost, danger; sizes sm and md; loading state), IconButton, Input, Textarea (autosize), Select, Switch, Slider (with numeric input), Tabs, Dialog (focus trap, Escape, restore focus), Drawer, Popover and Menu (roving tabindex), Tooltip (delay 400 ms), Toast (aria-live polite, max 3, auto-dismiss 5 s, errors persist), Badge, Skeleton, EmptyState, ErrorState (message + retry), CodeBlock (copy button, language label), Markdown (sanitized), RelativeTime (updates each minute, title shows absolute time), Kbd.

Each component ships with: props table in a comment, all states (hover, active, focus-visible, disabled, loading), and a unit test for its key behavior.

### 4.6 Design intelligence (UI UX Pro Max skill)

The build uses the UI UX Pro Max skill (installed in `.agents/skills/ui-ux-pro-max/`, see `GEMINI_PROMPTS.md` section 0) as an advisor for UX rules, layout, accessibility, interaction states, charts, icons and anti-patterns.

- Precedence: backend contract, this spec, `AGENTS.md` and `tokens.css` always win. Palette, fonts and libraries suggested by the skill are proposals only; changes need explicit user approval.
- Artifacts: `design-system/makima/MASTER.md` (generated by the skill's `--design-system --persist`), `design-system/makima/DECISIONS.md` (skill output compared with our tokens, with a verdict per row), optional per-page overrides in `design-system/makima/pages/`.
- Every phase reports "skill evidence": the exact search commands run, the rules applied, and the pre-delivery checklist result.
- Definition of done for any UI work includes the skill's pre-delivery checklist plus: no emoji icons, `cursor-pointer` on clickable elements, visible focus, 4.5:1 contrast in both themes, reduced-motion respected, text and chips reflow without clipping, layouts verified at 375 / 768 / 1024 / 1440 px.
- Tone stays calm and dense (section 1). No decorative effects unless approved.

## 5. Features and component states

### 5.1 Threads (`src/features/threads/`)
Data: `GET /api/sessions` (SessionSummary[]), `GET /api/sessions/search?q=`.
- Header: "New chat" button (primary), search input (debounce 250 ms, aborts previous request).
- Groups: Pinned, Today, Yesterday, Previous 7 days, Older. Archived behind a collapsed group.
- Row: title (1 line, ellipsis), preview (1 line, clamp to 120 chars), relative time, pin marker. Active row has an accent bar on the left and `aria-current="true"`.
- Row menu (button + right click + `Shift+F10`): Rename (inline edit, Enter saves, Escape cancels), Pin/Unpin, Archive/Unarchive, Export (opens `exportSessionUrl`), Delete (confirm dialog, undo toast for 6 s is optional; the server delete is final).
- New chat: `POST /api/sessions`, then select it, focus the composer. If the current thread is empty, reuse it instead of creating another.
- States: loading (6 skeleton rows), empty ("No conversations yet" + New chat), search-empty ("No matches for ..."), error with retry, offline banner.
- Keyboard: Up/Down moves, Enter opens, `Ctrl/Cmd+K` focuses search, `Ctrl/Cmd+Shift+O` new chat.

### 5.2 Chat (`src/features/chat/`)
Transport: WebSocket `/ws` (see section 6). History: `GET /api/sessions/{id}`.

Message list
- User message: right-aligned bubble (`raised`), attachments as chips above text.
- Assistant message: full-width, no bubble. Markdown (GFM tables, task lists, code with copy button, math optional). Footer: model name, latency, copy, regenerate (re-send previous user message with `operation: "regenerate"`), "Inspect" (selects the message in the inspector).
- System/error message: inline notice with icon.
- Suggestions (`metadata.suggestions` or `message.suggestions`): up to 4 chips under the last assistant message; click fills and sends.
- Auto-scroll: stick to bottom only if the user is within 80 px of the bottom; otherwise show a "Jump to latest" pill. Never yank scroll while reading.
- Large histories: window the list (render only visible rows plus overscan) once a thread passes 200 messages.

Live run indicator (non-streaming backend)
The server currently sends the full message at once, so do not fake token streaming. While a task runs show an assistant placeholder with: a status line mapped from `status.stage` (planning = "Planning", dispatching_tools = "Using tools", generating_response = "Writing the answer", other free-form stages shown as is), the current tool name, elapsed timer, and a Cancel button. Thought and tool steps appear live in the inspector trace. If `chunk` events ever arrive, append `delta` to the placeholder (already typed in events.ts).

Approval card (event `permission_request`)
- Inline card in the message flow, `role="alertdialog"` semantics without trapping focus.
- Shows: tool name, risk level badge (`risk_level`: low = info, medium = warn, high = danger; unknown = warn), reason, arguments in a collapsible JSON viewer (collapsed by default, long values truncated with "show more").
- Buttons: Allow (`permission_response` allowed true), Deny (allowed false). Deny is the default focus target for high risk.
- Countdown: 120 s from receipt, visible as text and a thin progress bar. At zero the card turns to "Expired (auto-denied)". Disable buttons after a response.
- If the socket drops while pending, mark the card "Connection lost, auto-denied" and re-sync.

Composer
- Autosizing textarea (1 to 10 lines), Enter sends, Shift+Enter newline, `Ctrl/Cmd+Enter` also sends. IME composition must not send.
- Attachments: drag and drop, paste, file picker. Only text-like files are sent (as `text_preview`, max 120,000 chars each, max 5). Non-text files are rejected with a clear message. Show name, size, remove button, truncation warning.
- Mode toggle: Fast (`fast_chat`) or Deep (`deep_reasoning`). Thinking: off, auto, on (maps to `thinking_mode`).
- Backend picker: Automatic (empty string) or a specific backend from `/api/status`; disabled and annotated when a backend is unavailable.
- While a task runs: send becomes Cancel; the textarea stays editable; sending a second message queues it locally (show "Queued") and sends after completion.
- Draft per thread persisted in memory and localStorage (`nx:draft:<id>`).
- Character guard: warn above 100,000 characters.

Empty state: greeting, 4 starter prompts, keyboard hints.

### 5.3 Inspector: Trace (`src/features/inspector/`)
Shows `ExecutionStep[]` for the selected assistant message (from the live run or `metadata.steps`).
- Timeline list: icon by type (thought, tool, status), name, status chip (running, completed, failed, awaiting_approval), duration (`durationMs`).
- Expand a step to see arguments and result as a JSON viewer, errors in `danger` with copy.
- Live: running steps pulse (disabled under reduced motion). Auto-select the newest running step unless the user pinned one.
- Summary header: total steps, total time, failed count.
- Empty state: "Select a message to see how it was made".
- `tool_trace` (string[]) is a fallback list when `steps` is missing.

### 5.4 Inspector: Artifacts
Artifacts come from the `message` event (`artifacts[]`). Known backend gap: they are not saved in message metadata, so after a reload only artifacts detectable from message content (code fences, tables, mermaid, html blocks, image/file URLs) are available. Build a `detectArtifacts(content)` helper for this and mark detected ones with a "from content" badge.

Viewers by `kind`:
- markdown, document: sanitized Markdown view.
- code, diff, log, json: monospace, line numbers, copy, wrap toggle; diff with +/- coloring; json collapsible.
- table, chart: data table with sticky header and sort; chart as a lightweight SVG renderer for `data` (bar, line); fall back to the table.
- diagram: render Mermaid lazily (dynamic import) in strict security mode; on failure show source.
- html: sandboxed iframe only (see section 8), with "Open in new tab" as a download link, never `window.open` of same-origin content.
- image, video, audio, pdf: native elements from `url` (same-origin or `/api/workspace/files/...`), alt text from `title`.
Common: title, kind badge, copy, download (if `downloadable`), fullscreen, "Edit in canvas" only for markdown, code and html (sends `operation: "canvas_edit"`).
Multiple artifacts: tab strip with overflow menu.

### 5.5 Library (`src/features/library/`)
Grid and list toggle of all artifacts known client-side plus workspace files. Filters: kind, session, search. Click opens in the inspector (or a full dialog on narrow screens). Empty state explains that artifacts appear as the assistant creates them. Note the persistence gap from 5.4 in a footnote in the UI.

### 5.6 System (`src/features/system/`)
Data: `GET /api/status`, `GET /api/diagnostics`, `GET /api/telemetry`. Poll every 10 s while the view is visible, pause when hidden.
- Backends table: id, model, adapter, status, availability dot + text, circuit breaker, latency tier and ms, quota exhausted warning.
- Resources: CPU % and RAM % meters (if present).
- Cache: hit rate, requests, cached tokens, estimated savings.
- Diagnostics: collapsible JSON with copy.
- States: loading, error with retry, stale-data indicator ("Updated 40 s ago").

### 5.7 Settings (`src/features/settings/`)
Data: `GET /api/settings`, `POST /api/settings` (send only changed keys). Autosave on blur or change with an "Saved" indicator; revert on 422 and show the server message.
Groups and exact ranges (client validation must match the server):
- General: theme (dark, light), language (en, hi, auto), persona (text), response density (compact, balanced, detailed), local session persistence (switch).
- Model: active backend ('' = automatic), thinking mode (off, auto, on), max turns 1..100, temperature 0..2 (step 0.1), system prompt (<= 8000 chars with counter).
- Voice: read aloud, wake word enabled, wake words (chips), jarvis mode, follow-up window 1..30 s, auto listen on start, voice name (<= 64), voice model (<= 128), voice speed 0.5..2. Options from `/api/voice/capabilities`.
- Advanced: ws_url (<= 512, must start with ws:// or wss://, with "Test connection"), reset to defaults (confirm).
Theme changes apply instantly via the store and are also saved to the server.

### 5.8 Extensions (`src/features/extensions/`)
Three tabs.
- Connectors (`/api/connectors`): card per connector with name, category, health badge (ready, not_configured, checking, disabled, error), enable switch, Check, Configure (dialog with secret fields masked, never echoed back), Disconnect (confirm).
- Tools (`/api/tools`): searchable table by category, enabled switch, destructive badge, live badge, Check. Destructive tools show a warning tooltip when enabled.
- Plugins (`/api/plugins`, `/catalog`, `/discover`, `/install`): installed list (toggle, configure, delete with confirm, health and last error), catalog grid with Install, "Add from URL" wizard (discover, review endpoints, auth, install), Sync, Import.
Every mutation shows pending state on the control, then success toast or inline error, and refetches.

## 6. Flows and realtime behavior

### 6.1 Connection manager (`src/state/connection.ts`, to build)
- One WebSocket to `resolveWsUrl(settings.ws_url)`. States: connecting, connected, reconnecting, offline (mirrors `ConnectionState`).
- Reconnect with exponential backoff 1, 2, 4, 8, 15 s (cap 15 s) plus jitter. Reset on success.
- Heartbeat: send `{type:"ping"}` every 25 s, expect `pong` within 10 s, else close and reconnect.
- Pause reconnect attempts while `document.hidden`, resume on visibility.
- Offline banner in the chat view; composer stays usable and queues the message.

### 6.2 Sending a message
1. Generate `task_id` (uuid) and `message_id` (uuid). Optimistically add the user message.
2. Send `UserMessageFrame` with `session_id` always set.
3. Track the run by `task_id`: collect `status`, `thought`, `tool_call`, `tool_result`, `permission_request` into steps.
4. On `message`: replace the placeholder with the final assistant message, attach `artifacts`, `suggestions`, `steps`, `message_id`.
5. On `error`: show an inline error with Retry (re-sends the same content with a new `task_id`).
6. On `task_cancelled`: mark the run cancelled, keep collected steps.
7. Never reuse a `task_id` while it is running (server rejects it).

### 6.3 Creating a new chat
Create the session via REST first, set `activeSessionId`, and only then allow sending. The first user message may rename the thread: after the first assistant reply, refetch the session summary (the server may auto-title).

### 6.4 Disconnect during a run
The task keeps running on the server and the result is saved. On disconnect: show "Reconnecting, your task continues on the server". After reconnect, refetch `GET /api/sessions/{id}`; if a new assistant message exists for the run, show it; otherwise keep the run in "unknown" state with a manual Refresh. Never show a hard error for a plain disconnect.

### 6.5 Switching threads during a run
Runs are per `task_id` and keyed by session. Switching threads does not cancel. A thread with a running task shows a spinner in the list. Events for a non-visible thread update its store silently.

### 6.6 Regenerate, edit, copy
- Copy: copies the message markdown.
- Regenerate: sends the previous user content again with `operation: "regenerate"`, as a new variant when the server returns `variant_id` (show variant switcher "1/2" if present).
- Edit user message (optional, phase 6): sends a new message with `parent_message_id`.

### 6.7 Keyboard shortcuts
`Ctrl/Cmd+K` search threads, `Ctrl/Cmd+Shift+O` new chat, `Ctrl/Cmd+/` focus composer, `Esc` cancel menus or close drawers, `Ctrl/Cmd+.` cancel running task, `Ctrl/Cmd+B` toggle threads, `Ctrl/Cmd+I` toggle inspector, `?` shortcut help dialog.

### 6.8 Voice (optional, phase 6)
`/ws/voice`: send `{type:"start"}`, stream PCM16 mono 16 kHz binary frames, play PCM16 mono 24 kHz binary frames. Handle `voice_ready`, `voice_stopped`, `voice_error`, `text`, `turn_complete`, `interrupted`. Mic button in the composer with a level meter, a clear listening/speaking indicator, and explicit permission error handling. Use an AudioWorklet, not ScriptProcessor.

## 7. Backend contract (source of truth)

Base: same origin. Dev proxy forwards `/api`, `/health`, `/ws` (incl. `/ws/voice`) to `127.0.0.1:8000`.

REST (typed in `src/protocol/api.ts`)
| Method | Path | Notes |
|---|---|---|
| GET | /health | liveness |
| GET | /api/status | `SystemStatus` (providers, backends, cache, settings) |
| GET / POST | /api/settings | POST validates ranges; unknown theme gives 422 |
| GET | /api/sessions | list of `SessionSummary` |
| GET | /api/sessions/search?q= | search |
| POST | /api/sessions | create |
| GET | /api/sessions/{id} | `Session` with messages |
| PATCH | /api/sessions/{id} | `SessionPatch` |
| DELETE | /api/sessions/{id} | final |
| GET | /api/sessions/{id}/export | download |
| GET | /api/connectors | list |
| POST | /api/connectors/{id}, /check, /configure, /disconnect | mutations |
| GET | /api/tools | list |
| POST | /api/tools/{name}/enabled, /check | mutations |
| GET | /api/plugins, /api/plugins/catalog | lists |
| POST | /api/plugins/discover, /install, /sync, /import/claude | actions |
| POST | /api/plugins/{id}/toggle, /configure | mutations |
| DELETE | /api/plugins/{id} | remove |
| GET | /api/voice/capabilities | voice options |
| GET | /api/diagnostics, /api/telemetry | system |
| POST | /api/chat | non-WebSocket chat fallback (use only if WS is unavailable) |
| GET | /api/workspace/files/{path} | workspace files; HTML is served same-origin inline |

WebSocket `/ws`: frames and events are fully typed in `src/protocol/events.ts`.

Facts the UI must respect
1. Session ID: the server remembers the last session per socket. Always send `session_id`.
2. Timestamps: session and message `created_at` / `updated_at` are epoch seconds. Steps and latencies are milliseconds.
3. Artifacts are not stored in assistant metadata (only model, finish_reason, suggestions, tool_trace, steps). Use `detectArtifacts` after reload.
4. No streaming today: `message` arrives whole. Handle optional `chunk` defensively.
5. Approvals: `permission_request` carries `risk_level` and `reason`; the server auto-denies after 120 s or on socket close.
6. Disconnects do not stop the task; re-fetch the session.
7. Workspace HTML is same-origin: sandbox it.
8. Attachments: text only, max 5, 120,000 chars each.
9. Origin allow-list is `http://127.0.0.1:5173` and `http://localhost:5173`.

Backend gaps to report (do not work around silently)
- Persist `artifacts` in assistant message metadata (one-line server change).
- Optional: emit `chunk` events for real streaming.
- Optional: a `run_state` endpoint to query a task by `task_id` after reconnect.

## 8. Security

- Never use `dangerouslySetInnerHTML` with model or server text. Markdown goes through a sanitizing renderer (strip scripts, event handlers, `javascript:` URLs; links get `rel="noopener noreferrer" target="_blank"`).
- Untrusted HTML artifact: `<iframe sandbox="" referrerpolicy="no-referrer" srcDoc=...>`. Offer an explicit "Run scripts" toggle that adds `allow-scripts` only (never `allow-same-origin`). Do not load workspace HTML by `src` from the app origin without the sandbox attribute.
- Images from artifacts: only same-origin, `data:image/*` and `blob:` URLs; block remote trackers by default with an "Allow external images" per-message toggle.
- Secrets: connector and plugin secrets are write-only inputs (`type="password"`, `autocomplete="off"`), cleared after save, never stored in localStorage, never logged.
- localStorage holds only: theme, panel state, drafts. No tokens.
- Add a strict CSP in `index.html` for production (default-src 'self'; connect-src 'self' ws: wss:; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; frame-src 'self' blob: data:).
- Strip `console` and `debugger` in production (already configured).
- Validate every server payload at the boundary with narrow type guards; unknown event types are ignored, logged in dev only.

## 9. Accessibility (WCAG 2.2 AA)

- Landmarks: header, nav, aside (conversations, inspector), main. One `h1` per view (visually hidden where needed).
- All controls reachable by keyboard in a logical order; visible focus (2 px accent outline). Dialogs trap focus and restore it on close.
- Live regions: assistant replies and status changes announced with `aria-live="polite"`; approval cards use `role="alertdialog"` with `aria-labelledby` and `aria-describedby`; errors use `role="alert"`.
- Contrast: text >= 4.5:1, UI components and focus >= 3:1 in both themes. Verify with axe.
- Targets >= 32 px on desktop, >= 44 px on touch.
- No information by color alone; status badges include text.
- Respect `prefers-reduced-motion` and `prefers-color-scheme` (initial theme only).
- Zoom to 200 percent and text spacing overrides without loss of content. RTL is not required; Devanagari must render correctly.

## 10. Performance budget

- Initial JS <= 220 kB gzip; lazy-load Mermaid, chart renderer, syntax highlighter, and the Settings, Extensions and System views (`React.lazy`).
- First contentful paint < 1.2 s on a mid laptop; interaction latency < 100 ms.
- Window long lists (threads > 100, messages > 200, trace > 150 steps).
- Memoize message rows by id + version; keep stores normalized (`byId` maps) so one event re-renders one row.
- Debounce search, throttle scroll handlers with `requestAnimationFrame`.
- Poll only the visible view; pause when `document.hidden`.
- Fonts: preload the two primary weights, subset to Latin + Devanagari.

## 11. Testing and verification

Unit (Vitest + Testing Library)
- Event reducer: status, thought, tool_call, tool_result, permission_request, message, error, task_cancelled, unknown event.
- Timestamp helper (seconds to Date), relative time grouping, `detectArtifacts`, settings range validation, countdown logic (fake timers).
- Components: Dialog focus trap, Menu keyboard, Composer Enter/Shift+Enter/IME, ApprovalCard states.

Integration
- Mock WebSocket: send flow, reconnect with backoff, queue while offline, cancel, permission allow and deny, expiry.
- REST error mapping (422, 404, network).

Manual checklist
- New chat then send: message lands in the new thread (session_id present).
- Dates look right (not 1970).
- Kill the backend mid-run, restart: UI reconnects and shows the saved result.
- Approval card: countdown, Allow, Deny, expiry.
- HTML artifact cannot read cookies or call `/api` (sandbox check in devtools).
- Both themes pass axe with zero serious issues; keyboard-only run through all views.
- 320 px, 768 px, 1280 px, 1920 px widths.

## 12. Implementation phases and acceptance criteria

Phase 0: Design system (no feature code). Install the UI UX Pro Max skill, generate and persist `design-system/makima/MASTER.md`, write `DECISIONS.md` comparing the skill output with `tokens.css`. Accept: both files exist and the master was produced by the script; every decision row is sourced; no file outside `design-system/` changed; the user approves or rejects the proposed changes before Phase 1.

Phase 1: Foundation. Fonts, core components (4.5), toasts, error boundary, API hook with abort and retry. Accept: components render all states in a temporary `/dev` gallery view (remove before release); lint and tests pass.

Phase 2: Threads. Full 5.1. Accept: create, rename, pin, archive, delete, search work against the real backend; list states complete; keyboard works.

Phase 3: Chat core. Connection manager, message list, composer, send, cancel, run indicator, history load, reconnect. Accept: 6.2 to 6.5 behave as written; no 1970 dates; session_id always sent.

Phase 4: Approvals and trace. Approval card, inspector trace, step viewer. Accept: approval flow incl. expiry; trace updates live; failed steps readable.

Phase 5: Artifacts and Library. All viewers in 5.4, `detectArtifacts`, Library. Accept: every kind renders; HTML sandboxed; Mermaid lazy; large artifacts do not freeze the UI.

Phase 6: Settings, System, Extensions, shortcuts, optional voice and variants. Accept: every field validated with server ranges; mutations show pending, success and error; shortcuts listed in `?` dialog.

Phase 7: Polish and hardening. Accessibility audit, performance budget, empty and error copy, CSP, production build served by FastAPI.

Serving the finished UI from the backend: build with `npm run build`, then start the backend with `MAKIMA_UI_DIST_DIR=<path>\apps\chat_ui_new\dist`.

## 13. Suggested folder structure

```text
src/
  protocol/    types.ts  events.ts  api.ts  guards.ts
  state/       ui.ts  connection.ts  sessions.ts  runs.ts  settings.ts
  styles/      tokens.css  index.css  fonts.css
  components/  Button.tsx  Dialog.tsx  Menu.tsx  Toast.tsx  Markdown.tsx  CodeBlock.tsx  ...
  lib/         time.ts  id.ts  detectArtifacts.ts  json.ts
  features/
    threads/     ThreadList.tsx  ThreadRow.tsx  useThreads.ts
    chat/        ChatView.tsx  MessageList.tsx  Message.tsx  Composer.tsx  ApprovalCard.tsx  RunIndicator.tsx
    inspector/   InspectorPanel.tsx  TraceView.tsx  ArtifactView.tsx  viewers/*
    library/     LibraryView.tsx
    system/      SystemView.tsx
    settings/    SettingsView.tsx  sections/*
    extensions/  ExtensionsView.tsx  Connectors.tsx  Tools.tsx  Plugins.tsx
```

Naming: components PascalCase, hooks `useX`, stores `useXStore`, no default exports except lazy-loaded views.
