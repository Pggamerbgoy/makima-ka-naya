# Makima v2 — Engineering Build & Architecture Reference

> **Purpose**: Complete, build-level engineering documentation for `makima_v2` (`makima==2.0.0`), written directly from the implementation on disk across Python, Rust, Node.js, and React/TypeScript.
> **Scope**: Runtime topology, internal algorithms, state machines, wire contracts, security boundaries, polyglot sidecars, frontend architectures, and verified code-vs-legacy-doc drift.

---

## 1. Document Map

| File | Subsystem Coverage | Key Modules Documented |
| :--- | :--- | :--- |
| [00_INDEX.md](./00_INDEX.md) | Master build map, repo layout, tech stack, startup flows, doc-vs-code drift matrix | `pyproject.toml`, `README.md`, `configs/`, `.env.example`, `docs/` |
| [01_CORE_ENGINE_AND_RUNTIME.md](./01_CORE_ENGINE_AND_RUNTIME.md) | Config hierarchy, app wiring, CLI/Desktop launchers, core execution loop, compression, guardrails, telemetry, prompts | `makima/config.py`, `makima/runtime.py`, `makima/cli/main.py`, `makima/desktop/launcher.py`, `makima/core/*` |
| [02_PROVIDER_ROUTER_AND_CACHING.md](./02_PROVIDER_ROUTER_AND_CACHING.md) | Provider abstraction, Pareto latency/health router, circuit breaker FSM, KV prompt caching, Gemini & OpenAI-compatible adapters | `makima/provider/router.py`, `circuit_breaker.py`, `cache.py`, `adapters/base.py`, `adapters/gemini.py`, `adapters/openai_compatible.py` |
| [03_TOOLS_REGISTRY_AND_SUBSYSTEMS.md](./03_TOOLS_REGISTRY_AND_SUBSYSTEMS.md) | `@tool` discovery, two-path schema compiler, semantic tool selector, HITL execution gateway, all 10 tool subpackages | `makima/tools/registry.py`, `selection.py`, `contracts.py`, `terminal/`, `filesystem/`, `browser/`, `desktop/`, `documents/`, `media/`, `os/`, `messaging/`, `automation/` |
| [04_MEMORY_SKILLS_AND_PLUGINS.md](./04_MEMORY_SKILLS_AND_PLUGINS.md) | Bounded SQLite core blocks/facts, episodic FTS history, on-demand hybrid retrieval, sleep-time consolidation, compatibility APIs, Markdown skills, MCP/OpenAPI plugin hub | `makima/memory/*`, `makima/skills/*`, `makima/plugins/*` |
| [05_API_VOICE_GATEWAY_SENTINEL_OVERLAY.md](./05_API_VOICE_GATEWAY_SENTINEL_OVERLAY.md) | FastAPI REST/WS server, session SQLite store, Gemini Live voice pipeline, messaging gateway & pairing security, Sentinel behavioral daemon, Tkinter island | `makima/api/*`, `makima/voice/*`, `makima/gateway/*`, `makima/sentinel/*`, `makima/overlay/*` |
| [06_NATIVE_SIDECARS_AND_FRONTENDS.md](./06_NATIVE_SIDECARS_AND_FRONTENDS.md) | 5 polyglot native Rust/Node workers, design system, and `apps/chat_ui` vs `apps/chat_ui_new` React workbenches | `native/makima_*`, `design-system/makima/MASTER.md`, `apps/chat_ui/`, `apps/chat_ui_new/` |
| [07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md](./07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md) | OSWorld/Daytona & Windows Safe evaluation harnesses, pytest offline/live/`tests_fresh` structure, CI gates, engineering debt & drift register | `benchmarks/*`, `tests/*`, `tests_fresh/*`, `.github/workflows/tool-selection-tests.yml` |

---

## 2. Repository Directory Architecture

```text
c:\code\makima_v2\
├── pyproject.toml                  # Package metadata (makima==2.0.0, Python >=3.11), extras, CLI script `makima`
├── .env.example                    # Provider API keys, live model/voice overrides, OAuth & bot tokens
├── configs/
│   ├── settings.yaml               # Primary runtime YAML (27 LLM backends, 7 cascades, gateway/memory/skills/voice)
│   └── osworld_makima.yaml         # OSWorld/Daytona benchmark metadata (agent: Makima, task_cascade: osworld, max_turns: 15)
├── makima/                         # Core Python package (async multi-provider agent runtime)
│   ├── __init__.py                 # Exports __version__ = "2.0.0"
│   ├── __main__.py                 # Module runner delegating to makima.cli.main:cli_main
│   ├── config.py                   # Pydantic Settings (MakimaSettings), env/YAML merge, thread-safe get_settings()
│   ├── runtime.py                  # Factory wiring: build_engine(), load_session_messages(), build_registry(), build_plugin_manager()
│   ├── cli/main.py                 # Rich interactive CLI REPL + subcommands (chat, tools list, gateway run, status, overlay, desktop)
│   ├── desktop/launcher.py         # Native desktop host: spawns uvicorn + attaches Win32 Job Object + PyWebView/Edge/Chrome app window
│   ├── core/                       # ReAct agent loop, token/context compression, DLP/safety guardrails, HTTP pool, telemetry, prompts
│   ├── provider/                   # Multi-LLM ParetoRouter, CircuitBreaker, UnifiedPromptCacheManager, Gemini + OpenAI adapters
│   ├── tools/                      # @tool registry, contracts, semantic selector, HITL gateway, 10 execution subsystems
│   ├── memory/                     # Bounded core blocks + archival facts, episodic FTS history, on-demand hybrid retrieval, sleep-time consolidation, optional vectors
│   ├── skills/                     # YAML-frontmatter Markdown SOP loader
│   ├── plugins/                    # Extensibility Hub: manifest, OpenAPI auto-discovery, marketplace catalog, Claude importer, MCP stdio/SSE, REST generator
│   ├── api/                        # FastAPI factory (app.py), /ws agent socket (ws.py), /ws/voice PCM proxy (voice_ws.py), SessionStore SQLite
│   ├── voice/                      # GeminiLiveSession (bidiGenerateContent), LiveVoiceController (barge-in), sounddevice AudioIO
│   ├── gateway/                    # GatewayDaemon, 6-char pairing security, APScheduler cron/reminders, Priority Inbox, Telegram/Discord/WhatsApp/Email adapters
│   ├── sentinel/                   # "Listening Devil" reactive OS watchers + 60s Observer + 3 AM HabitEngine + 5m ProactiveDaemon
│   └── overlay/                    # Dynamic Island launcher (Rust binary primary, Tkinter DWM colorkey fallback)
├── native/                         # Polyglot performance & native-OS sidecars
│   ├── makima_island/              # Rust + Win32 GDI/DWM hardware-layered floating Dynamic Island binary
│   ├── makima_proc/                # Rust + Win32 ToolHelp32/PSAPI process inspection/termination CLI
│   ├── makima_screen/              # Rust + Win32 PrintWindow/BitBlt + pure-Rust PNG encoder CLI
│   ├── makima_search/              # Rust ripgrep-inspired regex/glob codebase search CLI
│   └── makima_web/                 # Legacy zero-dep Node.js ESM HTML text extractor (fetcher.mjs; standalone only)
├── apps/
│   ├── chat_ui/                    # Production React 18 + Vite + Tailwind web workbench (served by FastAPI at `/`)
│   └── chat_ui_new/                # Fresh ground-up TypeScript/Zustand workbench (spec-driven rebuild)
├── benchmarks/                     # OSWorld/Daytona adapter, bounded Windows Safe OSWorld benchmark, DashScope model probe
├── design-system/makima/MASTER.md  # "Swiss Precision Architectural Instrument" palette, typography & spatial tokens
├── docs/                           # Legacy/high-level project docs + docs/engineering/ (this suite)
├── tests/                          # Consolidated offline pytest suites, standalone verify_*.py scripts, tests/live/
├── tests_fresh/                    # Newer verification suites (Boost Option 1 & 2, polyglot workers, prompt hardening)
└── .github/workflows/              # CI workflow (tool-selection-tests.yml)
```

---

## 3. End-to-End System Architecture

```mermaid
flowchart TB
    subgraph Entrypoints["1. User & System Surfaces"]
        CLI["CLI REPL<br/>makima/cli/main.py"]
        Desktop["Desktop Wrapper<br/>makima/desktop/launcher.py"]
        WebUI["React Command Deck<br/>apps/chat_ui & chat_ui_new"]
        Island["Dynamic Island HUD<br/>makima_island.exe / Tkinter"]
        Messaging["Gateway Platforms<br/>Telegram / Discord / WhatsApp / Email"]
        VoiceHW["Voice Mic/Speaker<br/>LiveVoiceController / /ws/voice"]
    end

    subgraph ControlPlane["2. Transport & Orchestration Layer"]
        FastAPI["FastAPI Server (app.py)<br/>REST + /ws + /ws/voice + Static UI"]
        Daemon["GatewayDaemon + Security + APScheduler"]
        Sentinel["Sentinel Observer / Habit / Listening Devil"]
    end

    subgraph RuntimeCore["3. Cognitive & Execution Core"]
        Engine["HermesAgentEngine (engine.py)<br/>Turn Loop · Memory/Skill Injection · Loop Guard"]
        Context["ContextCompressor + TokenCounter"]
        Guardrails["Guardrails (DLP, Presidio/Regex, Entropy, HTML Sanitizer)"]
        Gateway["ToolExecutionGateway (HITL, Dry-Run, Idempotency, Verifiers)"]
        Selector["ToolSelectionService + discover_tools<br/>(Multi-Intent + Synthetic Index + Self-Healing Directory)"]
    end

    subgraph Routing["4. Provider & Cache Mesh"]
        Router["ParetoRouter (EWMA + Cascade)"]
        CB["CircuitBreaker (CLOSED/OPEN/HALF_OPEN)"]
        Cache["UnifiedPromptCacheManager"]
        Gemini["GeminiProvider (+ Context Cache + TPM Tracker)"]
        OpenAI["OpenAICompatibleProvider (DashScope / Groq / OpenRouter / Ollama)"]
    end

    subgraph Capabilities["5. State, Plugins & OS Sidecars"]
        Memory["CoreMemoryStore (bounded SQLite blocks/facts) · EpisodicMemory (FTS5) · HybridRetriever · optional VectorSearchEngine"]
        Plugins["PluginManager (MCP stdio/SSE + OpenAPI + Catalog)"]
        Tools["ToolRegistry (terminal, safe_io/saga, browser, desktop UIA/SoM, docs, media, os, cronjob)"]
        Native["Native Sidecars (makima_proc, makima_screen, makima_search; fetcher.mjs legacy-only)"]
    end

    CLI --> Engine
    Desktop --> FastAPI
    WebUI <-->|REST + WS| FastAPI
    Island <-->|WS| FastAPI
    FastAPI --> Engine
    Messaging <--> Daemon --> Engine
    VoiceHW <--> FastAPI
    Sentinel -->|Toast / HTTP /api/chat / Live| FastAPI

    Engine <--> Context
    Engine --> Guardrails
    Engine --> Memory
    Engine <--> Gateway
    Gateway --> Selector
    Gateway --> Tools
    Tools --> Plugins
    Tools --> Native

    Engine --> Router
    Router --> CB
    Router --> Cache
    Router --> Gemini
    Router --> OpenAI
```

---

## 4. Tech Stack & Dependency Inventory

From `pyproject.toml` (`makima==2.0.0`, `requires-python = ">=3.11"`):

| Layer | Libraries / Tooling | Purpose |
| :--- | :--- | :--- |
| **Core & Config** | `pydantic>=2.6`, `pydantic-settings>=2.2`, `pyyaml>=6.0`, `python-dotenv>=1.0` | Typed YAML/ENV configuration hierarchy and JSON schema synthesis |
| **LLM SDKs & HTTP** | `google-genai>=1.0`, `openai>=1.30`, `httpx>=0.27`, `aiohttp>=3.9` | Gemini native + Live API, OpenAI-compatible async clients, HTTP/2 pooled clients |
| **Tokenization & Context** | `tiktoken>=0.7` (`o200k_base` / `cl100k_base`) | Budgeted episodic history loading & pre-dispatch context compression |
| **Storage & Vector Memory** | `aiosqlite>=0.20`, `fastembed>=0.3`, `sqlite-vec>=0.1.6` | SQLite WAL + FTS5 turn history, CPU ONNX embeddings (MiniLM-L12), KNN vector tables |
| **Web & Browser Automation** | `playwright>=1.44`, `beautifulsoup4>=4.12`, `duckduckgo-search>=6.0`, `tavily-python>=0.3`, `requests>=2.31` | Chromium controller, HTML sanitization/parsing, multi-source search |
| **Documents & Media** | `pypdf>=4.0`, `pymupdf>=1.24`, `markitdown>=0.0.1`, `python-docx>=1.1`, `openpyxl>=3.1`, `python-pptx>=0.6.23`, `pillow>=10.0` | Reading/creating PDF, Word, Excel, PowerPoint & screenshot/SoM processing |
| **API & Messaging** | `fastapi>=0.111`, `uvicorn[standard]>=0.30`, `websockets>=12.0`, `apscheduler>=3.10`, `python-telegram-bot>=21.0`, `discord.py>=2.3`, `sqlalchemy>=2.0` | REST + WS server, cron/reminder scheduler (persistent SQLAlchemy jobstore), bot transports |
| **Voice & Telemetry** | `sounddevice>=0.4.6`, `numpy>=1.26`, `rich>=13.7`, `psutil>=5.9`, `watchdog>=4.0` | 16kHz/24kHz PCM hardware audio I/O, Rich REPL, OS metrics & file watchers |
| **Windows-Specific** | `pywin32>=306`, `pywinpty>=2.0`, `uiautomation>=2.0`, `win11toast>=0.35`, `pywebview>=5.1` (`sys_platform == 'win32'`) | Win32 GDI/clipboard/windowing, ConPTY pseudo-terminals, UIA tree inspection, Action Center toasts, desktop shell |
| **Optional Extras** | `playwright-stealth`, `daytona-sdk`, `faster-whisper`, `slack-bolt`, `mcp>=1.0`, `pytest` suite (`[dev]`) | Stealth browsing, Daytona VM sandboxing, local STT, Slack, MCP client, dev testing |
| **Polyglot & Frontend** | Rust 2021 (`windows-sys 0.59`, `png 0.18`, `regex 1.10`, `glob 0.3`, `serde`), Node.js ESM, React 18, TypeScript 5.6, Vite 5, Tailwind CSS 3, Zustand 5, Mermaid | Low-latency OS/search/overlay workers + two React web workbenches |

---

## 5. Build, Launch & Development Commands

### Python Backend & Entrypoints
```powershell
# Editable install with dev tools (and MCP if using stdio/SSE plugins)
pip install -e ".[dev,mcp]"

# Interactive CLI REPL
makima chat
# Or directly as module:
python -m makima chat

# FastAPI backend server (binds gateway.host:gateway.port, e.g. 127.0.0.1:8080, serves built chat_ui)
uvicorn makima.api.app:create_app --factory --host 127.0.0.1 --port 8080

# Native desktop window (starts uvicorn + attaches Win32 kill-on-close Job Object + Edge/Chrome app window)
makima desktop

# Native Dynamic Island HUD overlay (launches makima_island.exe or falls back to Tkinter)
makima overlay

# Multi-platform Messaging + Sentinel Gateway Daemon
makima gateway run

# Health & tool inspection
makima status
makima tools list
```

### Frontend (`apps/chat_ui` and `apps/chat_ui_new`)
```powershell
# Production UI (apps/chat_ui) — served automatically by FastAPI at `/` when built
npm --prefix apps/chat_ui install
npm --prefix apps/chat_ui run build
npm --prefix apps/chat_ui run dev       # Vite dev server on 127.0.0.1:5173 (proxies to 127.0.0.1:8000)

# New Spec-Driven UI (apps/chat_ui_new) — serve via MAKIMA_UI_DIST_DIR
npm.cmd --prefix apps/chat_ui_new install
npm.cmd --prefix apps/chat_ui_new run build
$env:MAKIMA_UI_DIST_DIR = "C:\code\makima_v2\apps\chat_ui_new\dist"
```

### Native Rust Sidecars (`native/makima_*`)
Binaries are prebuilt/loaded from `native/<crate>/target/release/<crate>.exe` (or `makima/overlay/bin/makima_island.exe` for the overlay). Rebuilding any Rust crate uses standard `cargo build --release` inside `native/<crate>/`.

---

## 6. Observed Code vs Legacy Documentation Drift

During full-code inspection, several discrepancies between older markdown files (`README.md`, `docs/ARCHITECTURE.md`, `docs/DEVLOG.md`) and current code on disk were confirmed:

1. **Unified Assistant & UI Identity (`NEURIX AI`)**:
   - User-facing branding across `apps/chat_ui_new/`, `configs/settings.yaml` (`app.name`), `makima/config.py`, `makima/core/prompts.py` (`DEFAULT_HERMES_SYSTEM_PROMPT`), `makima/memory/state.py` (`DEFAULT_MEMORY_TEMPLATE`), `makima/provider/adapters/gemini.py` (`_compact_live_system_instruction`), `makima/api/app.py`, `makima/api/ws.py`, `makima/cli/main.py`, `makima/desktop/launcher.py`, `makima/overlay/*`, `makima/sentinel/*`, `makima/gateway/*`, and `makima/tools/automation/cronjob.py` is unified as **NEURIX AI** (replacing the earlier `Yukino Yukinoshita` / `Makima` split). Internal Python package names (`makima`), CLI binary (`makima`), env prefixes (`MAKIMA_*`), state directory (`~/.makima`), and OSWorld agent benchmark identifier (`agent_name="Makima"`) remain unchanged for backward compatibility.
2. **Removed/Absent Modules Still Mentioned in `DEVLOG.md` / `ARCHITECTURE.md`**:
   - `docs/DEVLOG.md` Entries 26–27 describe `makima/core/loop_breaker.py` (`ToolLoopCircuitBreaker`) and `computer_use` `batch` / `wait` / normalized coordinate scaling. `makima/core/loop_breaker.py` (along with its stale `.pyc`) has been removed; `makima/tools/desktop/computer_use.py` has neither `batch`, `wait`, nor normalized float scaling. Loop breaking lives inline inside `makima/core/engine.py`.
   - `docs/ARCHITECTURE.md` references `makima/plugins.py`, which was replaced by the 7-module `makima/plugins/` package.
   - `makima/overlay/hud.py` and `makima/overlay/bin/makima-native-overlay.exe` are deleted in git working state; `makima/overlay/hud_native_island.py` and `makima/overlay/bin/makima_island.exe` are the active implementations.
3. **Config Default vs `settings.yaml` Divergence**:
   - `makima/config.py` defaults `VoiceConfig.model` to `"gemini-2.0-flash-exp"`, `ProvidersConfig.cascades["fast_chat"]` to `["groq", ...]`, and `ToolSelectionConfig.llm_intent_decomposition` to `True`.
   - `configs/settings.yaml` overrides them to `"gemini-3.8-live"`, `["gemini", "groq", ...]`, adds `nvidia_nim`, and sets `llm_intent_decomposition: false` (saving a Turn-0 LLM hop while shortlist numerics `24/28/24/32` and `per_intent_candidates: 6` are aligned).
4. **Dual Frontends (`apps/chat_ui` vs `apps/chat_ui_new`)**:
   - `apps/chat_ui_new/src/protocol/api.ts` (`unwrap<T>`) and `SystemView.tsx` (ref-tracked poller) are now synchronized with `makima/api/app.py` REST envelopes (`{"settings": ...}`, `{"sessions": ...}`, etc.).
   - `apps/chat_ui` implements `/ws/voice` PCM audio streaming in `VoiceControl.tsx`; `apps/chat_ui_new` implements only `VoiceSettings.tsx` so far (voice WebSocket client is typed in `protocol/events.ts` as optional Phase 6).

---

## 7. Engineering Change Register

> **Mandatory Protocol (`.agents/rules/living_engineering_docs.md`)**: Every AI session must read `00_INDEX.md` + the relevant `01..07_*.md` file(s) at the start of the chat, and register all verified Makima changes below (plus sync affected `0X_*.md` docs) before finishing.

| Date (Local) | Summary of Change | Files / Modules Touched | Docs Synced | Verification |
| :--- | :--- | :--- | :--- | :--- |
| 2026-11-27 20:59 | Created full 8-file Makima v2 engineering build documentation suite (`00_INDEX.md` through `07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md`) from full-codebase inspection | `docs/engineering/00_INDEX.md`..`07_*.md` | `00_INDEX.md`..`07_*.md` | Verified all 8 files written on disk via `Get-ChildItem` |
| 2026-11-27 21:02 | Added mandatory always-on workspace rule enforcing start-of-chat reading of `docs/engineering/` and post-change registration in this register | `.agents/rules/living_engineering_docs.md`, `docs/engineering/00_INDEX.md` | `00_INDEX.md` | Verified rule frontmatter (`trigger: always_on`) & file presence on disk |
| 2026-11-27 21:30 | Integrated and verified OpenRouter free NVIDIA Nemotron reasoning backend (`nvidia/nemotron-3.5-lightning:free`), added `--backend` CLI flag and `:backend` REPL command, fixed loop cancellation in telemetry | `makima/cli/main.py`, `makima/core/telemetry.py`, `tests/verify_openrouter_nemotron.py` | `01_CORE_ENGINE_AND_RUNTIME.md`, `02_PROVIDER_ROUTER_AND_CACHING.md` | `python tests/verify_openrouter_nemotron.py` (17/17 passed) + full UI/CI pipeline |
| 2026-11-27 21:52 | Implemented zero-bloat proactive autonomous memory & conflict resolution: added `update_user_preference` to `StateMemory`, added `update_user_preference` & `update_fact` tools, unblocked HITL approval on memory cleanup, updated system prompt `<memory_rules>`, enabled `implicit_learning` in runtime & config, and refined reflection regex for dotted frameworks (`Next.js`) | `makima/memory/state.py`, `makima/tools/memory.py`, `makima/tools/__init__.py`, `makima/core/prompts.py`, `makima/config.py`, `configs/settings.yaml`, `makima/runtime.py`, `makima/memory/reflection.py`, `tests/verify_proactive_memory.py` | `04_MEMORY_SKILLS_AND_PLUGINS.md`, `00_INDEX.md` | `python -m pytest tests/verify_proactive_memory.py` (8/8 passed) + `test_memory_and_skills.py` (22/22 passed) |
| 2026-11-27 22:00 | Fixed Gmail/Chrome refusal anti-pattern: added explicit browser override rule & personal webapps/Gmail anti-refusal directive in system prompt, cleaned up misleading `(not Chrome)` memory clause in `~/.makima/USER.md` | `makima/core/prompts.py`, `~/.makima/USER.md` | `01_CORE_ENGINE_AND_RUNTIME.md`, `00_INDEX.md` | Verified prompt updates, dry-run `launch_application`, and clean `USER.md` re-read |
| 2026-11-27 22:06 | Systemic action-first architecture: pinned `ESSENTIAL_CORE_TOOLS` in `ToolSelectionService` (prevents core limbs like `launch_application` from being dropped), updated `launch_application` metadata, and added universal `<action_first_agent_mandate>` in system prompt eliminating all cloud AI disclaimers | `makima/tools/selection.py`, `makima/tools/os/app_opener.py`, `makima/core/prompts.py` | `01_CORE_ENGINE_AND_RUNTIME.md`, `03_TOOLS_REGISTRY_AND_SUBSYSTEMS.md`, `00_INDEX.md` | `pytest tests/test_tool_selection.py tests/verify_proactive_memory.py` (32/32 passed) + multi-query essential tools test |
| 2026-11-27 22:46 | Cleaned out hardcoded `ESSENTIAL_CORE_TOOLS`, ad-hoc keyword tags, and draft discovery patches; implemented zero-hardcoding `discover_tools(queries, names)` meta-tool with `_DISCOVERY_SCOPE` isolation, disk-cached `tool_intent_index.json` (`ensure_synthetic_index`), Turn-1 LLM + Hindi-safe multi-intent decomposition with isolated per-intent quotas, `<available_tool_directory>` transient emission, persistent `discovered_tool_names` hydration in `HermesAgentEngine`, and clean `<action_first_agent_mandate>` prompts (refactored all new functions to AST complexity <= 15) | `makima/tools/discovery.py`, `makima/tools/selection.py`, `makima/tools/__init__.py`, `makima/tools/os/app_opener.py`, `makima/core/engine.py`, `makima/core/prompts.py`, `makima/config.py`, `configs/settings.yaml`, `tests/verify_dynamic_tool_discovery.py` | `00_INDEX.md`, `01_CORE_ENGINE_AND_RUNTIME.md`, `03_TOOLS_REGISTRY_AND_SUBSYSTEMS.md` | `python -m compileall -q makima` clean; `pytest tests/verify_dynamic_tool_discovery.py tests/test_tool_selection.py tests/verify_proactive_memory.py tests/test_core_runtime.py tests/test_tools_desktop_os.py tests/test_memory_and_skills.py tests_fresh/test_prompt_hardening.py tests_fresh/test_boost_option2.py` (128/128 passed); AST complexity audit <= 15 |
| 2026-11-28 20:43 | Replaced `DEFAULT_HERMES_SYSTEM_PROMPT` in `makima/core/prompts.py` with consolidated cross-provider XML prompt (Tier 1/2/3 `<operating_authority_and_boundaries>`, `<agent_loop_and_context_gathering>`, `<runtime_protocol_and_grounding>`, `<memory_governance>`, `<web_verification_and_ecommerce>`, `<media_desktop_and_engineering>`, `<security_and_temporal_grounding>`, `<calibration_examples>`, `<output_and_platform_adaptation>` restricting suggestions to React Chat UI); completed truncated closing block + `TOOL_SELECTION_GUIDANCE` composition and preserved all hardening/parallel-affordance/DOM-extraction invariants | `makima/core/prompts.py` | `00_INDEX.md`, `01_CORE_ENGINE_AND_RUNTIME.md` | `python -m compileall -q makima` clean; XML tag balance & Guardrails secret scan clean (21,591 chars / 4,379 tokens); `python -m pytest tests/ --ignore=tests/live tests_fresh/test_prompt_hardening.py tests_fresh/test_boost_option2.py -q` (180 passed, 7 warnings in 55.72s) |
| 2026-11-28 | Synced the memory/runtime docs to bounded SQLite core blocks, on-demand hybrid recall, and idle consolidation; clarified that StateMemory/reflection remain compatibility APIs. Reviewed rollback and breaker ownership and removed only this pass's pytest temp output. | `docs/engineering/00_INDEX.md`, `01_CORE_ENGINE_AND_RUNTIME.md`, `04_MEMORY_SKILLS_AND_PLUGINS.md`, `07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md` | `00_INDEX.md`, `01_CORE_ENGINE_AND_RUNTIME.md`, `04_MEMORY_SKILLS_AND_PLUGINS.md`, `07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md` | `tests/test_memgpt_memory_v2.py`, `test_filesystem_and_saga_rollback_full_suite`, `test_circuit_breaker_and_message_contracts`: 7 passed; `git diff --check` clean. Broader run retained two noted mismatches: old prompt assertion and empty tool registry discovery test. |
| 2026-11-30 12:50 | Post-cleanup audit & regression fixes across Wave 2/3 & cleanup changes: restored missing `quote_plus` import in `web_search.py` (4 search sources) and `import re` in `plugins/catalog.py` (`fetch_external_catalog`); updated `ToolExecutionGateway._validate_args_with_contract` to keep `**kwargs` tools extensible while enforcing `model_validate(..., strict=True)` at the gateway and keeping Pydantic coercion on `ToolRegistry.execute()`; forwarded the 7 new contract parameters in `ToolRegistry.tool()`; removed unused `json` import in `core_store.py`; fixed `reset_registry()` test-order pollution and aligned legacy memory/E2E tests to MemGPT v2 (`HybridMemoryRetriever`, `CoreMemoryStore`, `SleepTimeConsolidator`) plus added regressions for `web_search` sources, `fetch_external_catalog`, `ToolRegistry.tool()`, and `**kwargs` HITL gateway flow | `makima/tools/web_search.py`, `makima/plugins/catalog.py`, `makima/tools/selection.py`, `makima/tools/registry.py`, `makima/memory/core_store.py`, `tests/test_core_runtime.py`, `tests/test_memory_and_skills.py`, `tests/test_tool_contracts.py`, `tests/test_tools_web_docs.py`, `tests/test_plugins_and_api.py`, `tests/test_voice_and_sentinel.py` | `00_INDEX.md`, `03_TOOLS_REGISTRY_AND_SUBSYSTEMS.md`, `07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md` | `pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests_fresh/test_live_openrouter_nemotron.py` (268 passed in 51.55s); order-sensitive subset (63 passed); CI scripts `verify_tool_registry.py` (6/6 suites), `verify_engine.py` (8/8), `verify_cronjob.py` (27/27), `verify_token_budget_history.py` (6/6); `vitest run --run` (13 passed); `ruff check --select E9,F821 makima tests tests_fresh` & `F401` on edited files clean |
| 2026-11-30 12:59 | Isolated `test_non_destructive_email_fetch` in `tests/test_gateway_messaging.py` with `_MockEngine`, isolated temp `InboxManager`, and mocked `show_desktop_notification` so offline gateway tests do not initialize `build_engine()` ONNX/aiosqlite workers or fire real Windows toasts | `tests/test_gateway_messaging.py` | `00_INDEX.md` | `pytest tests/test_memory_and_skills.py tests/test_tool_contracts.py tests/test_tools_web_docs.py tests/test_gateway_messaging.py -q --tb=short --timeout=20` (62 passed in 19.15s, clean exit 0) |
| 2026-11-30 13:13 | Audited & completed web fetch / guardrail hardening: reviewed `guardrails.py` (`PII_REGEX_PATTERNS`, `tool_short`, `sanitize_untrusted_html`, `validate_http_url`, `normalize_domain_allowlist`), `browser/fetcher.py` (`execute_node_fetcher` routing via `_canonical_fetch_page`), and `web_search.py` (`_PublicAddressNetworkBackend` + `_safe_http_get`); fixed missing `response.history` redirect allowlist check, added multi-IP failover across validated global DNS addresses, added deterministic `finally: _close_http_response()` cleanup, unified `final_url` & `truncated` fields across `fetch_page()` branches, and updated `test_polyglot_fetcher.py` + `test_tools_web_docs.py` for `.history` rejection, `169.254.169.254` / `127.0.0.1` SSRF blocking, and clean `<body>` extraction | `makima/core/guardrails.py`, `makima/tools/browser/fetcher.py`, `makima/tools/web_search.py`, `tests_fresh/test_polyglot_fetcher.py`, `tests/test_tools_web_docs.py` | `00_INDEX.md`, `01_CORE_ENGINE_AND_RUNTIME.md`, `03_TOOLS_REGISTRY_AND_SUBSYSTEMS.md`, `06_NATIVE_SIDECARS_AND_FRONTENDS.md` | `pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests_fresh/test_live_openrouter_nemotron.py` (268 passed in 42.50s); 4-file subset (62 passed in 19.32s); `test_polyglot_fetcher.py` (6 passed in 4.55s); `verify_tool_registry.py` (6/6), `verify_engine.py` (8/8), `verify_cronjob.py` (27/27), `verify_token_budget_history.py` (6/6), `verify_dynamic_tool_discovery.py` (7/7); `apps/chat_ui` Vitest (13 passed) & `apps/chat_ui_new` Vitest (136 passed); `ruff check` (`E9`, `F821`, edited `F401`) & `compileall` clean |
| 2026-12-02 21:58 | Fixed compound-task tool composition, shortlist retrieval, staged retry recovery, cross-provider `thought_signature` failover guard, terminal workspace alignment, and post-fix repo lint/orphan cleanup: raised semantic shortlist defaults (`16/20/20/32`, `per_intent_candidates: 5`), set runtime `llm_intent_decomposition: false` in `settings.yaml`, stripped hardcoded verb regexes from `decompose_intents_heuristic()`, added multi-intent expansion in `_compute_target_count()`, updated `TOOL_SELECTION_GUIDANCE` + `DEFAULT_HERMES_SYSTEM_PROMPT` to compose primitives (`execute_command` + file/doc/web tools) instead of refusing, added `staged_for_next_turn` (`retryable=True`) recovery in `HermesAgentEngine._execute_tool_call()`, upgraded `discover_tools` (`top_k=8`, `high_confidence_similarity` weak-match primitive promotion + `composition_hint`, descending sort), added `_history_has_unsigned_tool_calls()` Gemini cascade guard in `ParetoRouter`, enriched composable `@tool` metadata across `runner.py`/`safe_io.py`/`documents/*`/`web_search.py`, delegated `runner.get_workspace_dir()` to `safe_io.get_workspace_dir()` so `set_workspace_dir()` aligns terminal & filesystem tools, cleaned all 61 `ruff` (`F401`/`F841`) findings (`makima/`, `tests/`, `tests_fresh/`, `tests/live/`), removed orphan `synthesizer.cpython-314.pyc`, ignored `.pytest-temp`/`.pytest_tmp`, unstaged deleted `hud_webview.py`, fixed global registry cleanup in `test_tool_selection.py`, and added 5 offline regression tests | `configs/settings.yaml`, `makima/config.py`, `makima/core/tool_selection_policy.py`, `makima/core/prompts.py`, `makima/core/engine.py`, `makima/provider/router.py`, `makima/tools/selection.py`, `makima/tools/discovery.py`, `makima/tools/terminal/runner.py`, `makima/tools/filesystem/safe_io.py`, `makima/tools/documents/*.py`, `makima/tools/web_search.py`, `makima/gateway/adapters/telegram.py`, `makima/memory/episodic.py`, `.gitignore`, `tests/test_tool_selection.py`, `tests/verify_dynamic_tool_discovery.py`, `tests/test_core_runtime.py`, `tests/test_providers_and_router.py`, `tests/test_tools_desktop_os.py`, lint-cleaned files in `tests/` & `tests_fresh/` | `00_INDEX.md`, `01_CORE_ENGINE_AND_RUNTIME.md`, `02_PROVIDER_ROUTER_AND_CACHING.md`, `03_TOOLS_REGISTRY_AND_SUBSYSTEMS.md`, `07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md`, `docs/DEVLOG.md` | `pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests/verify_openrouter_nemotron.py --ignore=tests_fresh/test_live_openrouter_nemotron.py` (272 passed in 46.37s); standalone `verify_engine.py` (8/8), `verify_tool_registry.py` (6/6), `verify_cronjob.py` (27/27), `verify_token_budget_history.py` (6/6); `ruff check --select F401,F841,E9,F821 makima tests tests_fresh` (0 errors); `compileall -q makima` clean; live `gemini-2.5-flash` verification passed `zip_sha256` (4 turns, real `bundle.zip` + matching SHA-256) & `csv_excel` (3 turns, `sales.xlsx`), while `hinglish_chain` completed self-healing `discover_tools` + parallel reads + `summary.pdf` + `summary.txt` + readback verify through Turn 6 before Turn-7 final synthesis hit upstream `gemini 503`/`openrouter_free 429`/`alibaba 403` |
| 2026-12-03 14:44 | Fixed Windows `resolve_command_args()` quoting, unquoted shell-operator detection, and `cmd.exe /c` chained-`python3`/multiline payload truncation exposed during OpenRouter live runs: stripped outer `shlex(..., posix=False)` quotes uniformly for non-Python Windows executables (`powershell`), ignored operators inside quoted arguments via `_has_unquoted_shell_operators()` so PowerShell pipelines run directly, normalized chained `python`/`python3`/`cmd` tokens, encoded multiline/metachar `-c`/`-Command` scripts cleanly before `cmd.exe /c` (`_prepare_windows_shell_tokens()`, `_encode_windows_shell_payload()`, all AST complexity `<= 13`), and added Windows execution regressions (`Compress-Archive`, `Get-FileHash \| Select-Object`, `>` redirection, and chained `cd && python3 -c "\n..."`) | `makima/tools/terminal/runner.py`, `tests/test_tools_desktop_os.py` | `00_INDEX.md`, `03_TOOLS_REGISTRY_AND_SUBSYSTEMS.md`, `docs/DEVLOG.md` | `pytest tests/test_tools_desktop_os.py tests/test_core_runtime.py -q` (48 passed in 9.91s); full offline `pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests/verify_openrouter_nemotron.py --ignore=tests_fresh/test_live_openrouter_nemotron.py -q` (273 passed in 42.10s); `ruff check --select F401,F841,E9,F821` (0 errors); `compileall -q makima` & `git diff --check` clean; live OpenRouter (`nvidia/nemotron-3.5-lightning:free`) re-run of `Zip + SHA256` passed (`turns=8, calls=7, reason=stop`, real `bundle.zip` + exact SHA-256 match, completing `3/3` OpenRouter live compound cases alongside `CSV -> Excel` & `Hinglish Multi-Step`) |
| 2026-12-03 16:23 | Configured `nvidia_nim` backend (`nvidia/nemotron-3.5-super-vl-120b-a12b`, `latency_tier: "standard"`, `context_limit: 131072`) + fixed `tests/live/run_long_agentic_task.py` (`ToolExecutionGateway(approval_policy="interactive")`, headless Chrome cleanup, `workspace/github_trending_report.md` verification); restored `engine.py` `turn == 1` intent-decomposition gate; upgraded semantic tool selection to Anthropic/OpenAI/Cursor-aligned Always-Warm Core + Core-Only BM25 + zero-regex helpers: added `always_loaded: bool = False` across `Tool`/decorators in `makima/tools/registry.py` and marked 13 universal primitives (`read_file` with YAML/TOML/config metadata, `write_file`, `edit_file`, `list_directory`, `search_files`, `execute_command`, `web_search`, `fetch_page`, `browser_interact`, `launch_application`, `terminate_application`, `get_system_stats`, `show_desktop_notification`), removed all `re` usage in `makima/tools/selection.py` (`_strip_context_prefix`, `_split_clause_boundaries`, `_tokenize_retrieval_terms`), split `_schema_core_views`/`_schema_views` (`<=128`-token chunking + isolated per-phrase synthetic views, all new/edited helpers AST complexity `<=15`), isolated `_CatalogBM25Index` to core schema docs (`rank_schemas` kept calibrated to cosine scale `[-1, 1]`), cached per-view vectors in 2,048-entry `_view_vectors` LRU, fixed `_allocate_per_intent_slots` early-return bug, widened selection budgets (`24/28/24/32`, `per_intent_candidates: 6`), widened `discover_tools` primitive fallback `top_k`, and added 5 regression tests + updated `test_8` | `configs/settings.yaml`, `.env.example`, `makima/core/engine.py`, `makima/tools/registry.py`, `makima/tools/selection.py`, `makima/tools/discovery.py`, `makima/tools/filesystem/safe_io.py`, `makima/tools/terminal/runner.py`, `makima/tools/web_search.py`, `makima/tools/browser/automation.py`, `makima/tools/os/app_opener.py`, `makima/tools/os/system_info.py`, `makima/tools/os/notifications.py`, `tests/test_tool_selection.py`, `tests/verify_dynamic_tool_discovery.py`, `tests/live/run_long_agentic_task.py` | `00_INDEX.md`, `01_CORE_ENGINE_AND_RUNTIME.md`, `02_PROVIDER_ROUTER_AND_CACHING.md`, `03_TOOLS_REGISTRY_AND_SUBSYSTEMS.md`, `07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md`, `docs/DEVLOG.md` | Full offline `pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests/verify_openrouter_nemotron.py --ignore=tests_fresh/test_live_openrouter_nemotron.py -q` (**278 passed** in 81.15s); targeted selection/discovery/core/router subset (**77 passed** in 26.04s); CI scripts `verify_engine.py` (8/8), `verify_tool_registry.py` (6/6), `verify_cronjob.py` (27/27), `verify_token_budget_history.py` (6/6); `uv run --no-sync ruff check --select F401,F841,E9,F821` (0 errors in `makima/`/`tests_fresh/`/non-live `tests/`; 3 `F401` pre-existing in `tests/live/run_nim_eval.py`); AST complexity `<= 15` on all new/edited helpers in `selection.py`; 50-task Hinglish Turn-1 benchmark **50/50** (up from 23/50 baseline); live NIM `run_long_agentic_task.py` completed **9 turns / 110s** saving `5,619`-byte `workspace/github_trending_report.md` (10/10 live repos verified) |
| 2026-12-05 12:40 | Rebranded all user-facing UI, assistant persona, voice/sentinel/overlay/gateway surfaces, wake words, and config defaults from Makima/Yukino to `NEURIX AI` while keeping internal package/CLI/env/data-dir/`data-makima-*`/error-prefix/benchmark compatibility intact (`C:\Users\kamit\.makima\state\ui_state.json` also updated to `NEURIX AI` persona and wake words) | `apps/chat_ui_new/index.html`, `apps/chat_ui_new/src/components/TopBar.tsx`, `apps/chat_ui_new/src/features/chat/EmptyChat.tsx`, `apps/chat_ui_new/src/features/chat/Composer.tsx`, `apps/chat_ui_new/src/components/ShortcutHelpDialog.tsx`, `apps/chat_ui_new/src/features/threads/ThreadList.tsx`, `apps/chat_ui_new/src/features/settings/GeneralSettings.tsx`, `apps/chat_ui_new/src/state/settings.ts`, `apps/chat_ui_new/src/features/dev/Gallery.tsx`, `apps/chat_ui_new/src/features/chat/__tests__/composer.test.tsx`, `configs/settings.yaml`, `makima/config.py`, `makima/runtime.py`, `makima/core/prompts.py`, `makima/provider/adapters/gemini.py`, `makima/memory/state.py`, `makima/memory/reflection.py`, `makima/memory/sleep_consolidator.py`, `makima/api/app.py`, `makima/api/ws.py`, `makima/api/voice_ws.py`, `makima/voice/controller.py`, `makima/desktop/launcher.py`, `makima/cli/main.py`, `makima/sentinel/proactive_daemon.py`, `makima/sentinel/event_daemon.py`, `makima/overlay/hud_native_island.py`, `makima/overlay/main.py`, `makima/tools/automation/cronjob.py`, `makima/gateway/inbox.py`, `makima/gateway/adapters/discord.py`, `makima/gateway/adapters/email_daemon.py`, `makima/gateway/adapters/telegram.py`, `makima/gateway/adapters/whatsapp.py`, `tests/test_core_runtime.py`, `tests/test_plugins_and_api.py`, `tests_fresh/test_prompt_hardening.py` | `00_INDEX.md`, `01_CORE_ENGINE_AND_RUNTIME.md`, `05_API_VOICE_GATEWAY_SENTINEL_OVERLAY.md`, `07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md`, `docs/DEVLOG.md` | `npm.cmd run lint` (`tsc --noEmit` exit 0), `npm.cmd run test` (`31` files / `136` passed), `npm.cmd run build` (`vite build` exit 0 in `24.93s`); `compileall -q makima` clean; `ruff check --select F401,F841,E9,F821 makima tests tests_fresh` (`All checks passed!`); `git diff --check` exit 0; offline `pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests/verify_openrouter_nemotron.py --ignore=tests_fresh/test_live_openrouter_nemotron.py -q` (`276 passed, 2 skipped, 2 warnings in 76.84s`; ConPTY skip checked via `tests/test_tools_desktop_os.py tests/test_voice_and_sentinel.py -rs -q`: `28 passed, 1 skipped`); uvicorn restarted on `http://127.0.0.1:8080` (`apps/chat_ui_new/dist`; live Chrome UI check not run: `DevToolsActivePort` missing) |
| 2026-12-05 12:59 | Eliminated 15.6s Turn-1 tool embedding stall, dead-endpoint retry loops, hidden reasoning latency, and unstreamed `/ws` replies: added `<state_dir>/tool_view_vectors.npz` + `.json` disk cache (`allow_pickle=False`) & `async warmup()` in `ToolSelectionService`, deferred (`0.25s`) background `router.initialize()` + `selector.warmup()` on real `ParetoRouter` startup (`thinking_mode` default `"auto"`), permanent-failure `OPEN` fast-trip (`>= 300s`) on `model_not_found`/`free quota has been exhausted`, tier/failure-aware `extra_available` ranking & awaitable `stream()` handling in `ParetoRouter`, `nvidia_nim` `latency_tier: "fast"` + NIM/OpenRouter/Groq `_apply_thinking_kwargs()` suppression, `engine.run(..., on_chunk=...)` + NEURIX AI greeting normalization, live `ws_on_chunk` `chunk` frame streaming, `~/.makima/state/ui_state.json` `active_backend="nvidia_nim"`, and 3 regression tests | `makima/tools/selection.py`, `makima/api/app.py`, `makima/api/ws.py`, `makima/core/engine.py`, `makima/provider/router.py`, `makima/provider/circuit_breaker.py`, `makima/provider/adapters/openai_compatible.py`, `configs/settings.yaml`, `tests/test_providers_and_router.py`, `tests/test_tool_selection.py`, `tests/test_api_ui_contract.py` (`~/.makima/state/ui_state.json`) | `00_INDEX.md`, `01_CORE_ENGINE_AND_RUNTIME.md`, `02_PROVIDER_ROUTER_AND_CACHING.md`, `03_TOOLS_REGISTRY_AND_SUBSYSTEMS.md`, `05_API_VOICE_GATEWAY_SENTINEL_OVERLAY.md`, `docs/DEVLOG.md` | `pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests/verify_openrouter_nemotron.py --ignore=tests_fresh/test_live_openrouter_nemotron.py -q` (**279 passed, 2 skipped, 2 warnings in 40.75s**); `compileall -q makima`, `ruff check --select F401,F841,E9,F821 makima tests tests_fresh` (`All checks passed!`), `git diff --check` exit `0`, AST complexity `<= 11`; live Uvicorn daemon restarted on `http://127.0.0.1:8080` (`task-591`, `tool_view_vectors.npz` `1,064,716` B); live `/ws` telemetry verified Turn-1 `tool.selection` down from `16.57s` -> `79–86ms`, `nvidia_nim` TTFT `988–1100ms` / total `1.30–1.63s` (`thoughts=0`, tool call `2.74s`, 1 earlier upstream NIM tail outlier `25.6s`), `openrouter_free` TTFT `1.40s` / total `1.65s`, `gemini` cascade `2.59–2.86s` TTFT / `2.75–2.93s` total |
| 2026-12-05 14:24 | Overhauled conversation memory, 1M-context budgeting, semantic compaction, consolidation reliability, and CLI/Voice session continuity: replaced destructive turn dropping in `EpisodicMemory` with atomic tool-pair repair (`_bind_group_tool_ids`, `_prune_unpaired_tool_calls`, `_repair_turn_tool_pairs`), added `reasoning_content`/`thought_parts` persistence + per-session `_persist_tasks_by_session` & `flush_session_persistence()`, fixed `preferred_backend` & `fast_chat` budget/Turn-1 `context_limit` resolution (`router._providers` lookup for `gemini` 1M / `nvidia_nim` 131K / `openrouter_free` 64K), unified WS & `/api/chat` history rehydration (`rehydrate_combined_session_history`, `merge_session_store_missing_turns`, `history_preloaded=True`, assistant-folded `[System Telemetry:]`, `exclude_message_ids`), added `ContextCompressor(min_tail_user_turns=4)` + `compress_async()` (`fast_chat` semantic summary + fallback), pinned `search_memory` (`always_loaded=True`), added fenced-JSON extraction (`_extract_json_object`) + FastAPI lifespan idle consolidation sweep + `consolidation_min_user_turns=2`, unified `VectorSearchEngine` on `paraphrase-multilingual-MiniLM-L12-v2` with auto-reindexing (`meta_kv`), added `<core_memory>` prompt cache partitioning + dynamic `GeminiProvider` cache floor recovery (`min_total_token_count` parsing) + `_compact_live_system_instruction` preservation, added `makima chat --session`/`--continue` & `/ws/voice` `session_id` binding (`32768/16384` Live compression), and added `tests_fresh/test_conversation_memory_hardening.py` | `makima/memory/episodic.py`, `makima/core/context.py`, `makima/core/engine.py`, `makima/runtime.py`, `makima/api/ws.py`, `makima/api/app.py`, `makima/provider/cache.py`, `makima/provider/adapters/gemini.py`, `makima/tools/memory.py`, `makima/memory/sleep_consolidator.py`, `makima/memory/vector_search.py`, `makima/config.py`, `configs/settings.yaml`, `makima/cli/main.py`, `makima/api/voice_ws.py`, `makima/voice/gemini_live.py`, `tests_fresh/test_conversation_memory_hardening.py` | `00_INDEX.md`, `01_CORE_ENGINE_AND_RUNTIME.md`, `02_PROVIDER_ROUTER_AND_CACHING.md`, `04_MEMORY_SKILLS_AND_PLUGINS.md`, `05_API_VOICE_GATEWAY_SENTINEL_OVERLAY.md`, `07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md`, `docs/DEVLOG.md` | Full offline `pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests/verify_openrouter_nemotron.py --ignore=tests_fresh/test_live_openrouter_nemotron.py -q` (**287 passed**, 2 pre-existing `apps/chat_ui/` missing-dir baseline failures in 51.32s); `tests_fresh/test_conversation_memory_hardening.py` (**8/8 passed**); `verify_token_budget_history.py` (`6/6`), `verify_dynamic_tool_discovery.py` (`8/8`), `verify_tool_registry.py` (`6/6`); `ruff check --select F401,F841,E9,F821` & `compileall -q makima` (`All checks passed!`); live `nvidia_nim` (`nvidia/nemotron-3.5-super-vl-120b-a12b`) smoke verified `131072` budget resolution, immediate Turn-1->Turn-2 memory flush & codename recall, live `compress_async()` summarization, and `SleepTimeConsolidator` (`complete`, 6 turns processed) prior to the dynamic `min_total_token_count` parsing refinement in `gemini.py` (which was covered by updated unit/regression runs afterward) |
| 2026-12-05 14:33 | Audited non-memory subsystems across engine, router, UI/REST/WS wiring, gateways, skills, native Rust overlay, and test suite; documented verified Critical/High/Medium gaps in `docs/KNOWN_ISSUES.md` and cross-linked in `07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md` | `docs/KNOWN_ISSUES.md`, `docs/engineering/07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md` | `00_INDEX.md`, `07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md` | docs-only (verified all cited paths/symbols/behaviors by direct file read & AST/grep checks) |
| 2026-12-05 14:39 | Hardened persistence ordering, poisoned-turn user-context survival, `SessionStore` tool-trace recovery, and single-turn sleep consolidation without introducing provider schema/merge regressions: replaced background-only turn persistence in `HermesAgentEngine.run()` with inline `await self._persist_turns_now(..., timeout=10.0)` and raised `flush_session_persistence()`/`load_session_messages()` timeout to `10.0s`; replaced cascading user-turn popping in `filter_poisoned_history()` with `POISON_RECOVERY_PLACEHOLDER` (preserving user context while preventing Gemini adjacent `user`-turn prompt merging); attached `_format_store_tool_trace()` (`tool_trace[:12]`) before `strip_empty` in `_store_item_to_message()` and recorded `tool_trace[:12]` on `ws.py` `CancelledError`/`Exception` `SessionStore` rows without emitting invalid bare `role="tool"` turns; lowered `consolidation_min_user_turns` from `2` -> `1`; updated `test_conversation_memory_hardening.py` | `makima/core/engine.py`, `makima/runtime.py`, `makima/api/ws.py`, `configs/settings.yaml`, `makima/config.py`, `tests_fresh/test_conversation_memory_hardening.py` | `00_INDEX.md`, `01_CORE_ENGINE_AND_RUNTIME.md`, `04_MEMORY_SKILLS_AND_PLUGINS.md`, `05_API_VOICE_GATEWAY_SENTINEL_OVERLAY.md`, `docs/DEVLOG.md` | `pytest tests_fresh/test_conversation_memory_hardening.py -v` (`8 passed in 11.44s`); `ruff check --select F401,F841,E9,F821 makima tests tests_fresh` & `compileall -q makima` (`All checks passed!`); `verify_token_budget_history.py` (`6/6`, AST complexity `<= 14`); live `nvidia_nim` inline persist, poisoned-turn codename recall, & 1-turn `SleepTimeConsolidator` (`complete`, 4 turns -> 1 added, 1 block updated); full offline `pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests/verify_openrouter_nemotron.py --ignore=tests_fresh/test_live_openrouter_nemotron.py -q` (**287 passed**, 2 pre-existing `FileNotFoundError` failures for removed `apps/chat_ui/` paths in `tests/test_core_runtime.py`, `53.60s`) |
| 2026-12-05 20:42 | Fixed empty-rehydration `history_preloaded` dead-end, `thinking_mode="auto"` default, and custom `system_prompt` core-prompt wipeout (and verified `filter_poisoned_history()` was already fixed): switched `ws.py` (`bool(session_messages)`), `app.py` (`bool(parsed_messages or body.messages is not None)`), and `cli/main.py` (`bool(conversation_history)`) with `try/except` around `rehydrate_combined_session_history()`; moved `POISON_RESPONSE_PREFIXES`, `POISON_RECOVERY_PLACEHOLDER`, and `filter_poisoned_history()` to `makima/core/context.py` (re-exported in `makima/runtime.py`) and applied `filter_poisoned_history()` inside `HermesAgentEngine.run()`'s `EpisodicMemory` fallback; changed `engine.run()` `thinking_mode` default & `None` normalization from `"on"` -> `"auto"`; added `_compose_system_prompt()` and `replace_system_prompt: bool = False` so non-empty custom `system_prompt`s append inside `<user_custom_instructions>` after `DEFAULT_SYSTEM_PROMPT` (with `ui_settings["system_prompt"]` fallback in `ws.py`/`app.py` and `replace_system_prompt=True` in `MakimaOSWorldAgent`); added 3 regression tests in `test_conversation_memory_hardening.py` | `makima/core/context.py`, `makima/runtime.py`, `makima/core/engine.py`, `makima/api/ws.py`, `makima/api/app.py`, `makima/cli/main.py`, `benchmarks/osworld_makima.py`, `tests_fresh/test_conversation_memory_hardening.py`, `docs/KNOWN_ISSUES.md` | `00_INDEX.md`, `01_CORE_ENGINE_AND_RUNTIME.md`, `05_API_VOICE_GATEWAY_SENTINEL_OVERLAY.md`, `docs/DEVLOG.md`, `docs/KNOWN_ISSUES.md` | `pytest tests_fresh/test_conversation_memory_hardening.py tests/test_tools_desktop_os.py tests/test_api_ui_contract.py -v` (**36 passed in 18.58s**); `verify_token_budget_history.py` (`6/6`), `verify_engine.py` (`8/8`), `verify_tool_registry.py` (`6/6`), `verify_cronjob.py` (`27/27`), `pytest tests/verify_dynamic_tool_discovery.py -q` (`8 passed`); `ruff check` & `compileall` clean; full offline `pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests/verify_openrouter_nemotron.py --ignore=tests_fresh/test_live_openrouter_nemotron.py -q` (**289 passed**, 2 pre-existing `apps/chat_ui/` `FileNotFoundError`s + 1 ConPTY load flake that passed `17 passed in 7.04s` standalone) |
| 2026-12-07 14:39 | Switched default served UI bundle to `apps/chat_ui_new/dist`: updated `_ui_dist_path()` and `ui_fallback_guidance()` in `makima/api/app.py` to prefer `apps/chat_ui_new/dist` (falling back to `apps/chat_ui/dist` only if absent) and updated `makima/desktop/launcher.py` (`run_desktop()`) to set `MAKIMA_UI_DIST_DIR` to `apps/chat_ui_new/dist` when present | `makima/api/app.py`, `makima/desktop/launcher.py`, `docs/KNOWN_ISSUES.md` | `00_INDEX.md`, `05_API_VOICE_GATEWAY_SENTINEL_OVERLAY.md`, `docs/KNOWN_ISSUES.md` | Fresh probe (`MAKIMA_UI_DIST_DIR=""`): `_ui_dist_path() == C:\code\makima_v2\apps\chat_ui_new\dist` & FastAPI `TestClient(create_app()).get("/")` returned `200` with `NEURIX AI` (no fallback stub); `compileall -q` & `ruff check --select E9,F821` clean (`All checks passed!`) |

