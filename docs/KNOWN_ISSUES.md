# Makima v2 (NEURIX AI) — Known Issues, Broken Wiring & Architectural Gaps

> **Audit Date:** 2026-12-05
> **Scope:** Post-memory-hardening audit of remaining subsystems (`makima/api/`, `makima/core/`, `makima/desktop/`, `makima/gateway/`, `makima/provider/`, `makima/skills/`, `makima/overlay/`, `native/makima_island/`, `apps/chat_ui_new/`, and `tests/`).
> **Status:** Triaged for future fix passes; **only directly inspected and verified issues are recorded below**.

---

## Summary

After completing the 3-phase conversation memory, 1M-context budget, semantic compaction, and CLI/Voice session continuity fixes, the remaining highest-impact problems fall into **dead/unwired UI-to-backend settings**, **legacy deleted-frontend fallback paths (`apps/chat_ui`)**, **incomplete features in `apps/chat_ui_new` (voice audio client + message regeneration variants)**, **HITL dead-ends in messaging gateways**, and **minor streaming CoT leakage / native overlay decoupling**.

Severity summary:
- **Critical:** `1` (Desktop / default backend serves a "build missing" stub instead of `apps/chat_ui_new/dist`)
- **High:** `3` (Fake/unwired UI & skill knobs, missing `chat_ui_new` Voice WS + duplicate `regenerate` turns, gateway HITL fail-closed dead-end; custom system prompt wipeout resolved)
- **Medium:** `3` (Streaming raw CoT fallback [default `thinking_mode="auto"` resolved], `makima_island.exe` disconnected IPC, config defaults drift & deleted-UI failing tests)

---

## Critical

### 1. ~~`makima desktop` and default Uvicorn server serve a "build missing" HTML stub instead of `apps/chat_ui_new/dist`~~ (**RESOLVED 2026-12-07**)
- **Fix Applied:** `_ui_dist_path()` and `ui_fallback_guidance()` in `makima/api/app.py` now default to `apps/chat_ui_new/dist` (with legacy `apps/chat_ui/dist` fallback only if absent), and `makima/desktop/launcher.py` sets `MAKIMA_UI_DIST_DIR` to `apps/chat_ui_new/dist` when present. Remaining note: `tests/test_core_runtime.py` still references deleted legacy `apps/chat_ui/` paths.
- **Where:**
  - `makima/api/app.py` (`_ui_dist_path()` lines `239-243`, fallback page lines `1428-1446`)
  - `makima/desktop/launcher.py` (`run_desktop()` lines `149-165`)
  - `tests/test_core_runtime.py` (`test_efficiency_tier1_suite` line `1147`, `test_tier5_context_ui_and_specialized_agents_integrity` line `1393`, `line 992`)
- **What:**
  - `apps/chat_ui` no longer exists on disk (`exists=False`), whereas the active production frontend build sits at `apps/chat_ui_new/dist` (`exists=True`).
  - `_ui_dist_path()` still returns `Path(__file__).resolve().parents[2] / "apps" / "chat_ui" / "dist"` when `MAKIMA_UI_DIST_DIR` is unset, and `run_desktop()` does not set `MAKIMA_UI_DIST_DIR` before launching `uvicorn`.
- **Why it matters:** Running `makima desktop` or default `uvicorn makima.api.app:create_app --factory` without exporting `MAKIMA_UI_DIST_DIR` opens the fallback `"frontend build output was not found"` page instead of the actual NEURIX AI React UI. In addition, 2 tests in `tests/test_core_runtime.py` consistently fail looking for deleted `apps/chat_ui/` files.
- **Suggested fix:** Update `_ui_dist_path()` in `makima/api/app.py` to prefer `apps/chat_ui_new/dist` (with optional fallback if legacy `apps/chat_ui/dist` exists), set/default it in `makima/desktop/launcher.py`, update the guidance snippet in `app.py`, and migrate the 2 deleted-UI assertions in `tests/test_core_runtime.py` to `apps/chat_ui_new/`.

---

## High

### 2. Custom System Prompt in UI Settings wipes out Makima's entire 21 KB core prompt and tool rules (**Resolved**)
- **Where:**
  - `makima/core/engine.py` (`_compose_system_prompt()` + `run(replace_system_prompt=False)`)
  - `makima/api/ws.py` & `makima/api/app.py` (`ui_cfg.get("system_prompt")` fallback)
- **Resolution (2026-12-05):** `HermesAgentEngine.run()` now preserves `DEFAULT_SYSTEM_PROMPT` at Byte 0 and appends non-empty user custom instructions inside `<user_custom_instructions>...</user_custom_instructions>` unless `replace_system_prompt=True` is explicitly passed (used by isolated harnesses such as `benchmarks/osworld_makima.py`). WebSocket `/ws` and `POST /api/chat` also fall back to `ui_settings["system_prompt"]` when request-level `system_prompt` is omitted.

### 3. Multiple UI & YAML settings are persisted "Fake Knobs" with zero runtime effect
- **Where:**
  - `apps/chat_ui_new/src/features/settings/GeneralSettings.tsx` (`lines 29-100`: `persona`, `language`, `response_density`, `local_session_persistence`)
  - `makima/api/app.py` (`SettingsPatch` lines `87-105`, `ui_settings` lines `469-505`) vs `makima/api/ws.py` (`lines 426-450`)
  - `configs/settings.yaml` (`line 301`: `skills.auto_synthesize: true`) & `makima/config.py` (`line 207`) vs `makima/skills/loader.py`
- **What:**
  - `GeneralSettings.tsx` exposes `Assistant Persona`, `Language` (`en`/`hi`/`auto`), `Response Density` (`compact`/`balanced`/`detailed`), and `Local Session Persistence`, and `app.py` saves them to `ui_state.json`, but `ws.py`, `/api/chat`, and `engine.run()` never read or apply any of those fields.
  - `skills.auto_synthesize: true` is declared in `makima/config.py` and `configs/settings.yaml`, yet no runtime code in `makima/skills/loader.py` or `HermesAgentEngine` consumes `auto_synthesize` or synthesizes skills automatically.
- **Why it matters:** Changing persona, language, verbosity, or persistence in Settings silently does nothing, eroding user trust in UI controls.
- **Suggested fix:** Wire `persona`, `language`, and `response_density` from `ui_settings` / payload into transient system/turn hints in `ws.py` and `/api/chat`; honor `local_session_persistence=False` by skipping SQLite `SessionStore`/`EpisodicMemory` writes or labeling browser cache properly; remove or implement `skills.auto_synthesize`.

### 4. `apps/chat_ui_new` lacks `/ws/voice` audio client & `Regenerate` creates duplicate user turns
- **Where:**
  - `apps/chat_ui_new/src/features/settings/VoiceSettings.tsx` & `apps/chat_ui_new/src/protocol/events.ts` (`line 92`)
  - `apps/chat_ui_new/src/features/chat/ChatView.tsx` (`handleRegenerate()` lines `189-212`)
  - `makima/api/ws.py` (`lines 198-200`, `lines 462-476`)
- **What:**
  - **Voice UI missing in new frontend:** Although `makima/api/voice_ws.py` and `VoiceSettings.tsx` exist, `apps/chat_ui_new` does not implement `AudioWorklet` 16 kHz PCM capture, `/ws/voice` WebSocket transport, or 24 kHz PCM playback (so Voice UI toggles like `Read Aloud`, `Wake Word Detection`, `Jarvis Continuous Mode` are inert).
  - **Regenerate duplicates turns:** Clicking regenerate sends a standard `user_message` frame (`operation: "regenerate"`), and `ws.py` appends another duplicate `"user"` row into `SessionStore` and `EpisodicMemory` with hardcoded `variant_id="default"`. `ChatView.tsx#L202` also hardcodes `taskMode: "fast_chat"` instead of preserving the active mode/backend selection.
- **Why it matters:** Users on the new UI have no live microphone / Jarvis voice control despite backend support, and regenerating replies clutters conversation history with duplicate user prompts.
- **Suggested fix:** Implement the `/ws/voice` `AudioWorklet` client in `apps/chat_ui_new` (sending active `session_id` in `{type: "start", session_id}`), and teach `ws.py` `operation == "regenerate"` to fork an assistant variant on the existing `parent_message_id` instead of inserting a duplicate user row.

### 5. Messaging Gateways (Telegram / Discord / WhatsApp) hit a fail-closed HITL dead-end
- **Where:**
  - `makima/gateway/adapters/base.py` (`tool_gateway` lines `126-132`, `process_user_query()` lines `176-197`)
  - `makima/gateway/adapters/telegram.py` (`line 290`), `discord.py` (`line 172`), `whatsapp.py` (`line 226`)
- **What:**
  - `BaseAdapter.tool_gateway` enforces `approval_policy="fail_closed"` with no `approval_handler` callback, and none of the messaging adapters implement an interactive `/approve` / button flow.
  - `BaseAdapter.process_user_query()` stores gateway sessions only in `EpisodicMemory` (hidden from UI `SessionStore`). *(Note: `thinking_mode="auto"` and `flush_session_persistence()` + `filter_poisoned_history()` are now inherited from `engine.run()` defaults.)*
- **Why it matters:** Any destructive or side-effecting tool call initiated from Telegram, Discord, or WhatsApp fails automatically.
- **Suggested fix:** Add a per-chat interactive approval prompt/confirmation flow (e.g. pending nonce with `Yes`/`No` or `/approve <code>` reply) on `BaseAdapter`.

---

## Medium & Tech Debt

### 6. Streaming cutoff can leak raw internal reasoning (`CoT`) as assistant reply (default `thinking_mode="auto"` resolved)
- **Where:**
  - `makima/provider/router.py` (`execute_with_fallback()` lines `499-500`)
- **What:** When a streaming provider exits without text content or tool calls (for example after exhausting `max_tokens` during thinking), `router.py` promotes `reasoning_joined.strip()` into `ProviderResponse.content`, exposing raw internal chain-of-thought directly to the user and persisting it into chat history. *(Resolved 2026-12-05: `engine.run()` now defaults `thinking_mode="auto"`, eliminating forced CoT on non-UI callers.)*
- **Why it matters:** Truncated reasoning streams leak raw scratchpad text into user-facing replies.
- **Suggested fix:** Return a clean bounded incomplete/retry signal (or keep internal reasoning separate from `content` while retrying non-thinking fallback) rather than exposing raw CoT.

### 7. Native Rust Dynamic Island lacks live IPC/audio + config default divergence + legacy module debt
- **Where:**
  - `native/makima_island/src/main.rs` (`lines 1-60` & `docs/engineering/06_NATIVE_SIDECARS_AND_FRONTENDS.md` line `24`)
  - `makima/config.py` (`ProvidersConfig` lines `127-138`) vs `configs/settings.yaml` (`lines 24-41`)
  - `makima/memory/reflection.py` & `makima/memory/state.py` (`docs/engineering/04_MEMORY_SKILLS_AND_PLUGINS.md` lines `57-61`)
  - `tests/test_core_runtime.py` (`lines 1147, 1393`)
- **What:**
  - `makima_island.exe` defines `State::Thinking` and waveform state transitions, but has no WebSocket `/ws` listener or microphone RMS thread connected (bars stay flat 4 px dots).
  - `makima/config.py` hardcoded fallback cascades (`fast_chat` starting with `groq`, `VoiceConfig.model` = `"gemini-2.0-flash-exp"`, no `nvidia_nim` backend) differ from `configs/settings.yaml` (`fast_chat` starting with `gemini`, `nvidia_nim`, `gemini-3.8-live`), making missing YAML change runtime behavior silently.
  - Legacy `ImplicitPreferenceLearner` (`reflection.py`) and `StateMemory` remain wired into legacy tests while disabled in production (`build_engine()`), and 2 tests in `tests/test_core_runtime.py` still fail against removed `apps/chat_ui/`.
- **Suggested fix:** Align `config.py` defaults with `configs/settings.yaml`, migrate the 2 deleted-UI assertions in `tests/test_core_runtime.py`, archive/retire `reflection.py` once tests migrate, and wire Win32 audio/WS threads into `makima_island` (or document `--python` fallback).

---

## Feature Gaps & Incomplete Work Summary

| Area | Existing Plumbing | Missing Connection |
| :--- | :--- | :--- |
| **Voice in `chat_ui_new`** | `/ws/voice`, `GeminiLiveSession`, `VoiceSettings.tsx`, TS frame types | `AudioWorklet` mic capture + `/ws/voice` socket client + 24 kHz audio player |
| **Desktop / Default UI Serve** | `apps/chat_ui_new/dist`, `MAKIMA_UI_DIST_DIR` override | Default fallback in `_ui_dist_path()` and `desktop/launcher.py` pointing to `chat_ui_new/dist` |
| **Settings Propagation** | `ui_state.json`, `SettingsPatch`, `GeneralSettings.tsx` | Reading `persona`, `language`, `response_density`, `local_session_persistence` in `ws.py` / `app.py` / `engine.py` |
| **Skill Auto-Synthesis** | `configs/settings.yaml` (`auto_synthesize: true`), `SkillsLoader` | Automated skill synthesis pipeline (never implemented) |
| **Gateway HITL** | `ToolExecutionGateway(approval_policy="fail_closed")` | Interactive confirmation handler per chat platform (`telegram`, `discord`, `whatsapp`) |

---

## What This Scan Does NOT Cover

- **Not a formal security audit or penetration test:** Patterns checked were architectural/wiring and AST static scans across core orchestration and UI state. Individual `@tool` handlers (~80+ tools), external MCP/OpenAPI server integrations, and plugin sandboxes were not runtime-fuzzed or pentested.
- **Not a full UI E2E browser pass:** Frontend `apps/chat_ui_new` Vitest unit suite passed earlier, while live headless Chrome UI clicks (`DevToolsActivePort` missing in prior run) and manual voice audio device streaming were not executed end-to-end.
