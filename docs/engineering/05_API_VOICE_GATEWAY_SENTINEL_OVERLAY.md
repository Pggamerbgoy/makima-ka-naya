# 05 — API Server, Voice Live Pipeline, Gateway Daemon, Sentinel & Dynamic Island

This document covers Makima's control plane and always-on services: FastAPI/WebSocket endpoints, SQLite session store, bidirectional Gemini Live voice streaming, multi-platform messaging gateway, reactive Sentinel OS observers, and the Python Dynamic Island HUD.

---

## 1. FastAPI Backend & WebSocket Bridges (`makima/api/`)

### 1.1 Application Factory & Lifespan (`makima/api/app.py`)
`create_app(engine, registry, ui_state_path, ui_dist_path, plugin_manager, session_db_path)` constructs the production ASGI server:
- **Startup (`lifespan`)**:
  - On Windows (`os.name == "nt"`), clears `ENABLE_QUICK_EDIT_MODE` (`~0x0040`) via `kernel32.SetConsoleMode` so clicking the terminal window cannot freeze the asyncio event loop.
  - Loads all enabled/trusted plugins via `plugin_manager.load_all(registry)`.
  - Loads `.env` (`MAKIMA_ENV_FILE`), persists UI control-plane state (`ui_state.json`: default `thinking_mode="auto"`, UI settings, connector toggles, `disabled_tools`—never provider secrets), auto-detects env-configured connectors (`GITHUB_TOKEN`, `WHATSAPP_PHONE`, `DISCORD_BOT_TOKEN`, `TELEGRAM_BOT_TOKEN`, `SPOTIFY_CLIENT_ID`), and spawns a deferred (`0.25s`) background warmup (`_warmup_runtime()`) plus a periodic idle `SleepTimeConsolidator.sweep_idle_sessions()` loop (`_idle_consolidation_loop()`) when `type(router) is ParetoRouter` (tracked in `app.state.active_tasks` for clean teardown cancellation).
- **Teardown (`lifespan`)**: Cancels active WS tasks, closes shared `http_pool`, router pools, `EpisodicMemory` WAL DB, Playwright `BrowserController`, `ConPTYManager` terminals, and `PluginManager`.
- **Origin & Auth Boundaries**:
  - `CORSMiddleware` allows explicit local origins (`_allowed_ui_origins()`: gateway port, `MAKIMA_PORT`, `PORT`, `8000`, `5173` on `127.0.0.1` / `localhost`, or `MAKIMA_UI_ALLOWED_ORIGINS`).
  - WebSocket routes call `validate_ws_security()`: checks `Origin` against `allowed_ui_origins` and optionally enforces `MAKIMA_AUTH_TOKEN` when `MAKIMA_REQUIRE_WS_TOKEN` is truthy (`?token=`, `x-makima-token`, or `Authorization: Bearer`).

### 1.2 REST Endpoints Surface (`app.py`)

| Group | Endpoints | Key Implementation Details |
| :--- | :--- | :--- |
| **System** | `GET /health`, `GET /api/status`, `GET /api/diagnostics`, `GET /api/telemetry` | `/api/status` reports `psutil` CPU/RAM/Disk, triggers `discover_live_models()`, exposes per-backend status/circuit-breaker/cache strategy, and `PromptCacheMetrics`. `/api/diagnostics` exports credential-free state. |
| **Settings** | `GET /api/settings`, `POST /api/settings` | `SettingsPatch` Pydantic validation (`422` on invalid `theme`/`language`/`thinking_mode`/ranges); atomically persists to `ui_state.json`. |
| **Sessions** | `GET /api/sessions`, `GET /api/sessions/search`, `POST /api/sessions`, `GET/PATCH/DELETE /api/sessions/{id}`, `GET /api/sessions/{id}/export` | Backed by `SessionStore` (`sessions.sqlite3`). |
| **Connectors** | `GET /api/connectors`, `POST /api/connectors/{id}`, `/check`, `/configure`, `/disconnect` | `github` verifies tokens live against `https://api.github.com/user`. Credentials write to server `.env` via `python-dotenv`, never sent back to browser. |
| **Tools** | `GET /api/tools`, `POST /api/tools/{name}/enabled`, `POST /api/tools/{name}/check` | Shows all primary tools (even disabled) and surfaces `fallback_for` tools dynamically when their primary is disabled. |
| **Plugins** | `GET /api/plugins`, `/catalog`, `POST /discover`, `/install`, `/{id}/toggle`, `/{id}/configure`, `DELETE /{id}`, `POST /import/claude`, `/sync` | Uses `_serialize_plugin()` so tokens remain redacted (`auth_configured: bool`). `import/claude` stages servers untrusted until toggled enabled. |
| **Voice & Chat** | `GET /api/voice/capabilities`, `POST /api/chat` | `voice/capabilities` dynamically lists Gemini Live models (`bidiGenerateContent`), sample rates (`16000` in / `24000` out), `credentials_exposed: false`. `POST /api/chat` wraps tools in `ToolExecutionGateway(..., approval_policy="fail_closed")`. |
| **Files & UI** | `GET /api/workspace/files/{file_path:path}`, `StaticFiles /` | Serves workspace files inline with strict traversal/drive-letter/credential blocks + `resolve_safe_path()`. Mounts built UI bundle (`apps/chat_ui_new/dist` by default, legacy `apps/chat_ui/dist` fallback if needed, or `MAKIMA_UI_DIST_DIR`, toggleable via `MAKIMA_SERVE_UI`). |

### 1.3 Session Store (`makima/api/sessions.py`)
Lightweight relational store in `~/.makima/state/sessions.sqlite3` with foreign keys enabled:
- Tables: `projects`, `sessions(id, title, project_id, active_backend, pinned, archived, created_at, updated_at)`, `messages(id, session_id, role, content, parent_message_id, variant_id, metadata, created_at)`.
- All timestamps are **epoch seconds (float)** (`time.time()`), content bounded to `MAX_CONTENT = 500_000`, titles to `MAX_TITLE = 180`. Note: message metadata persists `model`, `finish_reason`, `suggestions`, `tool_trace`, and `steps` (not top-level `artifacts`).

### 1.4 Chat WebSocket Bridge (`makima/api/ws.py`)
Non-blocking `/ws` multiplexer handling concurrent/isolated client tasks:
- **Client Frames**: `ping`, `user_message` (up to 5 bounded text attachments `<= 120,000` chars each), `cancel_task`, `permission_response`.
- **Server Events**: `pong`, `status`, `thought`, `chunk`, `tool_call`, `tool_result`, `permission_request`, `message`, `error`, `task_cancelled` (incremental `chunk` deltas with `{"type": "chunk", "delta": ..., "session_id": ..., "task_id": ...}` are emitted in real time via `ws_on_chunk`, preceded by `status(stage="generating_response")` once per turn and `\n\n`-separated across multi-turn streamed output).
- **Rehydration & Backend Parity (`ws.py` & `POST /api/chat`)**: Both paths resolve `preferred_backend` (`payload`/`ChatRequest` -> `ui_settings["active_backend"]`), fall back to `ui_settings["system_prompt"]` when request `system_prompt` is omitted (appended inside `<user_custom_instructions>` rather than replacing core rules), pass `active_task`, `preferred_backend`, and `tool_schemas` into `makima.runtime.rehydrate_combined_session_history()` inside defensive `try/except` guards (flushing pending `EpisodicMemory` writes, replacing poisoned `POISON_RESPONSE_PREFIXES` assistant stubs with `POISON_RECOVERY_PLACEHOLDER` while retaining user context, excluding current `user_message_id` cleanly, folding `[System Telemetry: ...]` onto `assistant` turns, and preserving tool-only + cancelled/error `ws.py` `SessionStore` `tool_trace[:12]` metadata before `strip_empty` checks), and set `history_preloaded=bool(session_messages)` (`bool(parsed_messages or body.messages is not None)` in REST `/api/chat`) so `engine.run()` can fall back to `EpisodicMemory` (filtered via `filter_poisoned_history()`) whenever rehydration returns empty or raises.
- **Interactive HITL Approval (`ws_approval_handler`)**: Creates a per-request `asyncio.Future` stored in `pending_permissions` + connection-scoped `conn_perms`, emits `permission_request`, and **fails closed** on 120s timeout or socket disconnect.
- **Disconnect Decoupling**: In-flight `running[task_id]` tasks are intentionally **not** cancelled on transient socket disconnects (refresh/back navigation); they continue executing in the background and persist the final reply to `SessionStore`.

### 1.5 Voice WebSocket Bridge (`makima/api/voice_ws.py`)
Proxies `/ws/voice` so `GEMINI_API_KEY` never reaches the browser:
- Receives JSON control frames (`start`, `stop`, `ping`) and raw **16 kHz PCM16 mono** binary audio frames from the browser.
- Spawns `GeminiLiveSession` with a small media/memory/discovery voice registry plus `run_background_task`; supports optional `{"type": "start", "session_id": "..."}` binding to preload `<recent_conversation>` from `EpisodicMemory` and mirror finalized voice transcriptions into `SessionStore` when bound to a UI session (cancelling voice-owned tasks on stop/disconnect).
- On `go_away`, resumes with the last resumable session handle and retries up to three times with short jittered backoff. Voice session credentials remain server-side.
- Automatically links `SentinelEventDaemon.set_live_dispatcher(session.send_text_prompt)` while active.

---

## 2. Gemini Live Full-Duplex Voice Pipeline (`makima/voice/`)

| Module | Design & Mechanics |
| :--- | :--- |
| **`__init__.py`** | Lazily imports `AudioIO`, `GeminiLiveSession`, and `LiveVoiceController` via `__getattr__` so headless/container deployments work without PortAudio (`sounddevice`). |
| **`gemini_live.py`** | Wraps `client.aio.live.connect()` with live-capable catalog fallback, a voice-tool allowlist, SDK-specific serialized send methods, transcription, expanded `ContextWindowCompressionConfig` (`trigger_tokens=32768`, `target_tokens=16384`), session-resumption config, asynchronous/cancellable tool workers, and `ToolExecutionGateway` enforcement. `go_away` is surfaced for the bridge/controller to reconnect. |
| **`audio_io.py`** | Uses `sounddevice` + `numpy`: 16 kHz mono recording and continuous PCM playback backed by a bounded deque. The callback keeps split-frame remainder locally to preserve FIFO order; deque operations avoid a blocking application lock in the callback. `flush_playback()` discards queued audio without tearing down PortAudio; `stop_playback()` is reserved for shutdown. |
| **`controller.py`** | `LiveVoiceController` uses a bounded microphone queue, server interruption events for playback flush, resumable reconnect handling, and optional engine-backed background tasks. Completed voice transcriptions are persisted to episodic memory. |
| **Browser capture (`apps/chat_ui/public/voice-capture.worklet.js`)** | `AudioWorklet` downsamples microphone frames to 16 kHz PCM off the UI thread; `getUserMedia` requests browser echo cancellation, noise suppression, and automatic gain control. |

---

## 3. Messaging Gateway, Security, Scheduler & Inbox (`makima/gateway/`)

### 3.1 `GatewayDaemon` (`daemon.py`) & `GatewayScheduler` (`scheduler.py`)
- **`GatewayDaemon`**: Supervises `GatewaySecurityManager`, `GatewayScheduler`, registered messaging adapters, and Sentinel crons (`observer` every 1 min, `habit_engine_daily` at 03:00, `proactive_daemon` every 5 min) + `SentinelEventDaemon`. Registers `SIGINT`/`SIGTERM` handlers when run on the main thread and drains tracked `_background_tasks` cleanly on `stop()`.
- **`GatewayScheduler`**: Wraps APScheduler `AsyncIOScheduler` with `resolve_scheduler_timezone()` (IANA/`local`/`UTC±HH:MM`) and dual jobstores: picklable top-level wrappers (`_run_reminder_job`, `_run_cron_job`) persist to `SQLAlchemyJobStore` (`~/.makima/state/scheduler.db`), while unpicklable closures automatically route to `MemoryJobStore` (`_select_jobstore`).

### 3.2 `GatewaySecurityManager` (`security.py`)
- Enforces platform authorization across three checks: `allow_all_users`/`"*"`, static `allowlist_user_ids` (matching either `<id>` or `<platform>:<id>`), and persistently paired users in `~/.makima/security/authorized_users.json`.
- **Ephemeral CSPRNG Pairing**: Generates single-use 6-character codes (`MK-XXXX`, uppercase alphanumeric via `secrets.choice`) with **15-minute TTL**.
- **Brute-Force Lockout**: Tracks failed verification attempts per user key; **5 failed attempts** within 300s triggers a **300-second lockout**. Uses `secrets.compare_digest` for constant-time code comparison.

### 3.3 Priority Inbox (`inbox.py`)
- **`PriorityClassifier`**: **0 LLM tokens, <0.05 ms** deterministic classifier evaluating VIP senders, `CRITICAL_REGEX` (outages/emergencies), `URGENCY_REGEX` (English & Hinglish keywords like `jaldi`/`zaroori`/`turant`), `OTP_REGEX`, `FINANCE_REGEX`, `MARKETING_REGEX` (`LOW`), casual greetings, and unmentioned group chatter.
- **`InboxStore` & `InboxManager`**: Persists messages and VIP contacts into `~/.makima/state/inbox.sqlite3` (WAL mode) and dispatches native `win11toast` Action Center alerts for `HIGH`/`CRITICAL` messages.

### 3.4 Messaging Adapters (`gateway/adapters/`)
All adapters inherit `BaseAdapter` (providing lazy `CapabilityToolRegistry(profile="chat")` + `ToolExecutionGateway(approval_policy="fail_closed")`, session key `gateway:<platform>:<user_id>`, and smart paragraph/line/space `split_message()`):
- **`TelegramAdapter` (`telegram.py`)**: `python-telegram-bot` v20+ polling for `/start`, `/pair`, text, voice, and photos (4,000 char split), enforcing `require_mention_in_groups` and safe Markdown fallback.
- **`DiscordAdapter` (`discord.py`)**: `discord.py` client (1,950 char split, `message_content` intent), `!pair`/`/pair`, DM or mention gating in guild channels.
- **`WhatsAppAdapter` (`whatsapp.py`)**: Async `httpx` Baileys bridge client (`/send-message`, `/send-media`) + webhook receiver (`handle_incoming_message`) with constant-time **HMAC-SHA256** signature validation (`verify_webhook_signature`), group `@g.us` participant normalization (`normalize_whatsapp_jid`), and auto `MK-XXXX` pairing extraction.
- **`EmailAdapter` (`email_daemon.py`)**: Stdlib `imaplib` + `smtplib` polling daemon (exponential backoff up to 300s on IMAP errors). Fetches non-destructively via **`(BODY.PEEK[])`** and sets `\Seen` only after successful processing; decodes RFC 2047 headers + strips hidden HTML (`sanitize_untrusted_html`) and invisible Unicode smuggling (`strip_invisible_text`) via `parse_email_message()`, threading replies via `In-Reply-To`/`References`.

---

## 4. Sentinel Behavioral & Reactive Daemons (`makima/sentinel/`)

| Component | Cadence / Trigger | Behavior & Safeguards |
| :--- | :--- | :--- |
| **`observer.py`** | Every 60s (`take_snapshot`) | Uses Win32 `_open_interactive_desktop()` + `GetForegroundWindow` + `psutil` + `GetLastInputInfo` + `GetSystemMetrics` fullscreen check + DLP-masked clipboard preview (skipping `BLOCKED_SENSITIVE_PROCESSES` password managers). Appends JSON lines to `~/.makima/observations.jsonl`, rotating at **10,000 lines**. |
| **`habit_engine.py`** | Daily 03:00 (`run_habit_analysis`) | Analyzes last 30 days of non-idle snapshots (`user_idle_seconds <= 300`); confirms recurring `(weekday, hour, process)` patterns appearing on **`>= 3` distinct days**, applies **-0.2 confidence decay per rejection** (suppressing at `>= 3` rejections), and writes `~/.makima/HABITS.json` without auto-mutating `USER.md`. |
| **`proactive_daemon.py`** | Every 5m (`evaluate_and_act`) | Runs sequential gates before acting: **Gate 1** (30m anti-fatigue cooldown), **Gate 2** (4h user snooze in `sentinel_state.json`), **Gate 3** (DND fullscreen or `GAME_PROCESSES` check). Triggers on **User Return** (`prev_idle > 300s -> curr_idle < 10s`) or **Habit Window** (`-15m` pre-window / active hour with midnight wrap-around). Calls `POST /api/chat` for a short Hinglish suggestion and shows a `win11toast` notification (`Haan, Karo` launches/focuses app; `Abhi Nahi` logs rejection & 4h snooze). |
| **`event_daemon.py`** | Real-time OS hooks ("The Listening Devil") | Combines 3 background watchers under `SentinelEventDaemon`:<br/>1. **`ClipboardEventWatcher`** (250ms polling of zero-cost `GetClipboardSequenceNumber()`, skips `BLOCKED_SENSITIVE_PROCESSES`, runs `StackTraceAnalyzer` across Python/JS/TS/Rust/Go/Java/C++, pushes actionable clipboard/traces to Gemini Live or `win11toast` + auto-fix).<br/>2. **`FileSystemWatcher`** (`watchdog` monitoring `~/Downloads` for completed archives/installers/crash logs with 6×0.5s file-size stabilization debouncing).<br/>3. **`SystemResourceWatcher`** (10s `psutil` monitor flagging `>90%` system RAM or `>85%` normalized CPU per process with 15m per-PID cooldown and PID-name reuse check before termination). |

---

## 5. Overlay Launcher & Python Dynamic Island (`makima/overlay/`)

- **`makima/overlay/main.py`**: Launches Priority 1 compiled Rust binary `makima/overlay/bin/makima_island.exe` unless `--python` is passed or the executable is missing, falling back to `launch_native_dynamic_island()`.
- **`makima/overlay/hud_native_island.py`**: Pure Win32/Tkinter hardware-transparent pill (`-transparentcolor "#000001"`, `-topmost`, Per-Monitor DPI v2 aware):
  - **States**: `idle` (330×52 pill), `listening` (480×76 capsule with **15 symmetrical Siri-style visualizer bars** driven by real `sounddevice` 16 kHz RMS volume + 10s auto-silence collapse), and `thinking` (380×64 progress bar fed by a background `websockets` listener on `ws://127.0.0.1:8080/ws`).
  - **Customization**: 7 clickable waveform swatches persisted in `~/.makima/island_settings.json`.
