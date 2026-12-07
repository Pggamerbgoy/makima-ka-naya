# 07 — Benchmarks, Test Architecture & Engineering Audit

This document covers Makima's evaluation harnesses (`benchmarks/`), automated testing architecture (`tests/`, `tests_fresh/`, CI), and a consolidated engineering audit listing verified code defects, drift, and technical debt discovered across the codebase.

---

## 1. Benchmark Harnesses (`benchmarks/`)

Makima maintains strict attribution and safety separation in its evaluation suites: language models are treated strictly as interchangeable reasoning backends (`reasoning_backend`), while **Makima** owns the system prompt, tool loop, router, and safety boundary (`agent_name: "Makima"`).

### 1.1 OSWorld / Daytona Adapter (`benchmarks/osworld_makima.py` & `run_osworld_makima.py`)
- **Boundary Architecture**:
  `OSWorld Task -> MakimaOSWorldAgent -> HermesAgentEngine -> ParetoRouter (task_cascade="osworld") -> ToolRegistry`
- **`OSWorldRun`**: Immutable result record separating `agent_name="Makima"` from `reasoning_backend=result.model_used`.
- **`DaytonaRuntime`**: Lazily imports `daytona.Daytona` only on invocation so offline unit tests run without cloud credentials.
- **`run_osworld_makima.py`**:
  - Supports `--runtime daytona|local`, `--max-steps 15|20`, `--continuous --interval N`, `--task-cascade`, and `--observation`.
  - Runs `_daytona_preflight()` (checks `DAYTONA_API_KEY`, sandbox availability, `printf makima-daytona-preflight` process bridge) and classifies DashScope `invalid_api_key` / `FreeTierOnly` failures clearly.
  - Reads defaults from `configs/osworld_makima.yaml` (`max_turns: 15`, `runtime: "Daytona"`).

### 1.2 Bounded Windows Safe OSWorld-Inspired Benchmark (`benchmarks/windows_safe_osworld.py` & `run_windows_safe_osworld.py`)
Designed to exercise multi-step agentic tool loops on Windows **without** destructive host side effects (explicitly flagged `official_osworld_score: False`):
- **Sandbox Isolation**: Owns a temporary directory (`makima-osworld-safe-*` inside `%TEMP%`) and at most one optional `notepad.exe` child handle cleaned up deterministically in `close()`. Path validation rejects absolutes, `..`, non-allowlisted filenames, and writes exceeding 32 KiB.
- **Explicit Tool Allowlist (`build_safe_registry`)**: Auto-discovery is disabled; registers only 8 workspace-scoped tools (`get_windows_environment`, `list_safe_tasks`, `list_task_files`, `read_task_file`, `write_task_file`, `compute_task_manifest`, `evaluate_task`, `open_task_file_in_notepad`).
- **Deterministic Tasks**:
  1. `windows-files-001` (*Release readiness reconciliation*): Parses `workspace/metrics.csv` + `policy.txt`, formats `workspace/release_report.md` against the 95.00% threshold, writes SHA-256 `workspace/release_manifest.sha256` excluding the manifest itself, and verifies semantic + byte-level SHA matching.
  2. `windows-files-002` (*Inbox action-queue triage*): Filters non-`Done` rows from `inbox/tasks.csv`, sorts by priority (`High -> Medium -> Low`) then ascending `due_date`, emits `inbox/action_queue.csv` and `inbox/summary.txt`.

### 1.3 DashScope Model Probe (`benchmarks/check_dashscope_models.py`)
Standalone async availability checker that iterates every backend listed in `settings.providers.cascades["osworld"]` (or `--models ...`) with `max_failures=1`, printing per-model availability, response latency, and API errors without running full tasks.

---

## 2. Test Suite & CI Architecture

### 2.1 Pytest Configuration (`pyproject.toml` & `tests/conftest.py`)
- **`pyproject.toml`** sets `norecursedirs = ["live", "__pycache__", ".git", "node_modules", "third_party", "backups"]` so default `pytest` runs never trigger slow/billable live network or audio hardware calls in `tests/live/`.
- **`tests/conftest.py`** prepends the repository root to `sys.path` and exposes the `tmp_dir` fixture which redirects `set_workspace_dir(tmp_path)` cleanly for filesystem isolation.

### 2.2 Test Directory Breakdown

| Directory | Purpose & Contents |
| :--- | :--- |
| **`tests/test_*.py` (including focused memory v2 coverage)** | Offline regression suites cover engine/runtime, providers, tool selection/contracts, desktop/filesystem rollback, web/docs, memory/skills, plugins/API, gateway, voice/Sentinel, and the MemGPT-style memory store/retriever/consolidator. |
| **`tests/verify_*.py` (6 scripts)** | Runnable verification scripts: `verify_cronjob.py`, `verify_dynamic_tool_discovery.py`, `verify_engine.py`, `verify_openrouter_nemotron.py`, `verify_proactive_memory.py` (legacy v1 preference API assertions), `verify_token_budget_history.py`, `verify_tool_registry.py`. |
| **`tests/live/` (22 scripts)** | Hardware, Chromium (`headless=False`), OS Desktop UIA/SoM, Gemini KV cache, 65K TPM workflow, and full E2E scenario benchmarks (excluded from default pytest runs). |
| **`tests_fresh/` (11 files)** | Independent verification & adversarial suites: `test_boost_option1.py`, `test_boost_option1_adversarial.py`, `test_boost_option2.py`, `test_boost_option2_adversarial.py`, `test_conversation_memory_hardening.py` (memory persistence flush, tool-pair repair, 1M/131K/64K budget parity, `compress_async`, `SleepTimeConsolidator`, vector re-indexing, CLI/voice session continuity), `test_prompt_hardening.py` (KV-cache prefix immutability & `<external_untrusted_data>` fencing), `test_live_openrouter_nemotron.py` (auto-skips without key/quota), and polyglot native worker suites (`test_polyglot_fetcher.py`, `test_polyglot_proc.py`, `test_polyglot_screen.py`, `test_polyglot_search.py`). |
| **`apps/chat_ui/` & `apps/chat_ui_new/`** | Vitest unit/component suites + Playwright E2E/axe accessibility checks (`apps/chat_ui/e2e/*.spec.ts`, `chat_ui_new/src/**/__tests__/*`). |

### 2.3 Continuous Integration (`.github/workflows/tool-selection-tests.yml`)
Runs on push/PR on `ubuntu-latest` (Python 3.11) installing `.[dev]` and executing:
1. `python -m compileall -q` across `makima` and target test/verify files.
2. `pytest -q` on `tests/test_tool_selection.py`, `tests/test_api_ui_contract.py`, and `tests/test_cronjob_wiring.py`.
3. Direct execution of `tests/verify_engine.py`, `tests/verify_tool_registry.py`, `tests/verify_cronjob.py`, and `tests/verify_token_budget_history.py`.

---

## 3. Verified Engineering Audit (Bugs, Drift & Technical Debt)

> **Full Triaged Gap Report:** Remaining post-memory-hardening runtime, UI/backend, Gateway, Sentinel/Overlay, and config bugs are tracked in [docs/KNOWN_ISSUES.md](../KNOWN_ISSUES.md) (`2026-12-05`).

The following concrete discrepancies and issues were verified directly in source files on disk during full-code inspection:

| Area | Location | Issue / Observation | Impact & Recommended Fix |
| :--- | :--- | :--- | :--- |
| **Persona Split** | `makima/core/prompts.py`, `makima/memory/state.py`, `makima/provider/adapters/gemini.py`, `apps/chat_ui_new/` | **Resolved**: Chat prompt (`DEFAULT_HERMES_SYSTEM_PROMPT`), `DEFAULT_MEMORY_TEMPLATE`, Live Voice prompt, UI (`apps/chat_ui_new`), `configs/settings.yaml`, API/CLI/desktop/sentinel/gateway branding unified under **NEURIX AI** (while keeping internal `makima` package/env/data paths and `OSWorld` `agent_name="Makima"` intact). | Keep `POISON_RESPONSE_PREFIXES` containing both legacy `"Makima could not complete this task."` and `"NEURIX AI could not complete this task."` for historical SQLite rows. |
| **`chat_ui_new` REST & Polling Fixes** | `apps/chat_ui_new/src/protocol/api.ts`, `apps/chat_ui_new/src/features/system/SystemView.tsx` | **Resolved**: `api.ts` now unwraps FastAPI JSON envelopes (`{settings}`, `{sessions}`, etc.) and `SystemView.tsx` uses `lastUpdatedRef` with `[]` effect deps (no polling churn). Voice WebSocket `/ws/voice` wiring remains pending in `chat_ui_new`. | Complete `/ws/voice` audio client wiring before retiring `apps/chat_ui`. |
| **Rust Island Stub State** | `native/makima_island/src/main.rs` | Unlike `makima/overlay/hud_native_island.py`, `makima_island.exe` defines `State::Thinking` and `smoothed_volume` but lacks microphone RMS capture and WebSocket `/ws` event listener threads. | Either wire Win32 audio/WS threads into `makima_island` or pass `--python` when live reactivity / thinking progress is needed. |
| **Rust Search UTF-8 Slicing** | `native/makima_search/src/main.rs` | **Resolved**: replaced byte slice `&trimmed[..200]` with UTF-8 safe `chars().take(200)` truncation and rebuilt `makima_search.exe`. | Covered cleanly by release binary rebuild + `test_polyglot_search.py`. |
| **Doc-vs-Code Feature Drift** | `docs/DEVLOG.md` (Entries 26–27) & `docs/ARCHITECTURE.md` vs disk | `makima/core/loop_breaker.py` (orphan `.pyc` removed), `makima/plugins.py`, `makima/overlay/hud.py`, and `computer_use` (`batch`/`wait`/0–1000 scaling) are referenced in legacy docs but do not exist on disk. | Treat `docs/engineering/*` as authoritative current spec and keep `DEVLOG.md` clearly marked as historical log. |
| **Duplicate Env Var Keys in `.env.example` / Settings** | `makima/api/app.py`, `configs/settings.yaml`, `makima/config.py` | Defaults differ between `makima/config.py` (`gemini-2.0-flash-exp`, `fast_chat` starting with `groq`) and `configs/settings.yaml` (`gemini-3.8-live`, `fast_chat` starting with `gemini`), making fallback behavior sensitive to YAML presence. | Align Python code defaults with `configs/settings.yaml` or emit a warning if `settings.yaml` is missing. |
| **Large Monolithic Shell** | `apps/chat_ui/src/App.tsx` (2,631 lines) vs `apps/chat_ui_new/` | Production `chat_ui` concentrates WebSocket handlers, sessions, UI modals, Canvas, and keyboard handling in a single 2,631-line component. | Migrate incrementally to `apps/chat_ui_new` once its REST envelope unwrapping and `/ws/voice` client are completed. |
| **Legacy memory prompt assertion** | `tests/test_memory_and_skills.py`, `tests/test_core_runtime.py` | **Resolved**: `test_hybrid_rrf_scoring_and_time_decay` now exercises `HybridMemoryRetriever` RRF + 30-day recency fusion directly, `test_engine_memory_injection` validates `CoreMemoryStore` `<core_memory>` + `StateMemory` fallback without `<memory>` prompt bloat, and `test_e2e_full_engine_integration` verifies raw turns stay in `EpisodicMemory` until `SleepTimeConsolidator` indexes digests into `VectorSearchEngine`. | Keep all memory regression checks aligned with MemGPT v2 contracts. |
| **Tool discovery registry test** | `tests/test_tool_contracts.py`, `tests/test_tools_web_docs.py`, `tests/test_memory_and_skills.py`, `tests/test_voice_and_sentinel.py` | **Resolved**: tests calling `reset_registry()` now re-discover built-in tools cleanly in `finally:` cleanup, and catalog contract/doc tests pass `auto_discover=True` so global registry checks are order-independent. | Prefer `get_registry(auto_discover=True)` or isolated `ToolRegistry()` instances in tests. |
| **Compound-Task Composition, Always-Warm Core Retrieval & Workspace Alignment** | `configs/settings.yaml`, `makima/config.py`, `makima/core/*`, `makima/tools/*`, `makima/provider/router.py` | **Resolved**: widened semantic shortlist (`24/28/24/32`, `per_intent_candidates: 6`, `llm_intent_decomposition: false`, `nvidia_nim` backend added), introduced `@tool(..., always_loaded=True)` warm core across 13 universal primitives via `makima/tools/registry.py`, replaced regex splitting/tokenizing in `makima/tools/selection.py` with zero-regex `_strip_context_prefix()`/`_split_clause_boundaries()`/`_tokenize_retrieval_terms()`, added multi-view MiniLM chunking (`_schema_core_views`/`_schema_views`), 2,048-entry `_view_vectors` cache, core-only `_CatalogBM25Index`, fixed `_allocate_per_intent_slots()` early-return bug, kept `rank_schemas()` calibrated to dense cosine `[0, 1]`, widened `discover_tools` primitive fallback `top_k`, and preserved headless isolation (`headless=True`) inside `tests/live/run_long_agentic_task.py` while keeping desktop default `headless: false`. | Keep Groq (`8k` free TPM) out of heavy multi-tool runs; monitor upstream quota limits on `:free` / DashScope / NIM tiers. |
