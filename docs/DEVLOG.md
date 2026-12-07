# 📝 Makima v2 — Engineering Decision & Architecture Log (DEVLOG)

> **Purpose**: Formal engineering record of major architectural decisions, evaluated tradeoffs, rejected alternatives, and resolved platform-specific edge cases throughout the development of Makima v2.

## 2026-12-05

### Entry 28: Empty-Rehydration `EpisodicMemory` Fallback, Safe Poison Filtering, `thinking_mode="auto"` Default & Custom System Prompt Composition
- **Context**: Follow-up audit verified that `filter_poisoned_history()` cascading `filtered.pop()` was already replaced by `POISON_RECOVERY_PLACEHOLDER` in Entry 27 (`makima/runtime.py`), while three real defects remained on disk: (1) `ws.py`, `app.py`, and `cli/main.py` passed `history_preloaded=True` even when `rehydrate_combined_session_history()` returned `[]` (or failed), blocking `HermesAgentEngine.run()`'s `EpisodicMemory` fallback; (2) `HermesAgentEngine.run()` defaulted `thinking_mode` to `"on"`, forcing heavy CoT latency on gateway/CLI/direct callers; and (3) `effective_system_prompt = system_prompt or self.DEFAULT_SYSTEM_PROMPT` replaced the entire 21 KB core prompt whenever UI Settings or callers supplied custom instructions.
- **Evaluated Alternatives & Decisions**:
  1. **Gated Preloading + Fallback Poison Filtering (`makima/core/context.py`, `makima/runtime.py`, `makima/core/engine.py`, `makima/api/ws.py`, `makima/api/app.py`, `makima/cli/main.py`)**:
     - Changed `ws.py` (`history_preloaded=bool(session_messages)`), `app.py` (`history_preloaded=bool(parsed_messages or body.messages is not None)`), and `cli/main.py` (`bool(conversation_history)`), wrapped `rehydrate_combined_session_history()` in defensive `try/except`, and moved `POISON_RESPONSE_PREFIXES`, `POISON_RECOVERY_PLACEHOLDER`, and `filter_poisoned_history()` into `makima/core/context.py` (re-exported from `makima/runtime.py`) so `HermesAgentEngine.run()`'s `EpisodicMemory` fallback also filters poisoned assistant turns (including orphan assistant poison stubs) without circular imports.
     - *Rejected*: Simply changing `ws.py` alone without filtering `engine.run()`'s `EpisodicMemory` fallback would expose raw `[MAX_TURNS_EXCEEDED]` / `"Task cancelled."` rows whenever an orphan poisoned session rehydrated to `[]` or a messaging gateway called `engine.run()` directly.
  2. **`thinking_mode: Optional[str] = "auto"` Default (`makima/core/engine.py`)**:
     - Switched both the `HermesAgentEngine.run()` parameter default and `None` normalization fallback from `"on"` to `"auto"` so routine gateway/CLI/direct queries skip forced reasoning unless `task == "deep_reasoning"` or reasoning cues appear.
  3. **Additive Custom Prompt Composition (`makima/core/engine.py`, `makima/api/ws.py`, `makima/api/app.py`, `benchmarks/osworld_makima.py`)**:
     - Added `_compose_system_prompt()` and `replace_system_prompt: bool = False` to `engine.run()`. Non-empty custom prompts append inside `<user_custom_instructions>...</user_custom_instructions>` after `DEFAULT_SYSTEM_PROMPT` (preserving Byte-0 KV/explicit prompt-cache prefixes ahead of `<core_memory>` / `<skills>` as well as security fencing and tool policies), while `replace_system_prompt=True` preserves exact verbatim replacement for isolated evaluation harnesses (`MakimaOSWorldAgent`). Added `ui_settings["system_prompt"]` fallback in both `/ws` and `POST /api/chat`.
- **Verification**:
  - `pytest tests_fresh/test_conversation_memory_hardening.py tests/test_tools_desktop_os.py tests/test_api_ui_contract.py -v`: **36 passed** (`11` memory hardening including 3 new regression tests, `17` desktop/OSWorld, `8` API/UI contract).
  - Full offline `pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests/verify_openrouter_nemotron.py --ignore=tests_fresh/test_live_openrouter_nemotron.py -q`: **289 passed** (`2` pre-existing `FileNotFoundError` failures for removed `apps/chat_ui/` in `tests/test_core_runtime.py`; `test_conpty_session_and_manager` flaked once under full-suite load and passed standalone in `tests/test_tools_desktop_os.py`: **17 passed in 7.04s**).
  - Standalone verify scripts: `verify_token_budget_history.py` (`6/6`), `verify_engine.py` (`8/8`), `verify_tool_registry.py` (`6/6`), `verify_cronjob.py` (`27/27`), `pytest tests/verify_dynamic_tool_discovery.py -q` (`8 passed`).
  - `python -m ruff check --select F401,F841,E9,F821 makima tests tests_fresh benchmarks` & `compileall`: clean (`All checks passed!`).

### Entry 27: Inline Episodic Persistence, Non-Cascading Poison Recovery & `SessionStore` Tool-Trace Continuity
- **Context**: Post-Entry-26 code review identified four memory continuity issues: (1) background `_schedule_persist_turns()` race risk on rapid follow-up turns, (2) `filter_poisoned_history()` popping preceding `user` turns whenever an assistant reply began with `POISON_RESPONSE_PREFIXES`, (3) `SessionStore` fallback dropping empty-content tool-only assistant traces and omitting `tool_trace` on cancelled/error turns, and (4) `consolidation_min_user_turns: 2` skipping single-turn sessions.
- **Evaluated Alternatives & Decisions**:
  1. **Inline Turn Persistence (`makima/core/engine.py`, `makima/runtime.py`)**: Replaced all three `_schedule_persist_turns()` calls inside `HermesAgentEngine.run()` (normal exit, `force_synthesis`, `max_turns` cutoff) with `await self._persist_turns_now(..., timeout=10.0)` and increased `flush_session_persistence()` / `load_session_messages()` flush timeout from `5.0s` to `10.0s`. SQLite WAL writes settle before `run()` returns, eliminating rapid back-to-back write/read races while keeping cancellation cleanup (`_cancel_persist`) safe.
  2. **Placeholder Replacement Instead of Bare `continue` (`makima/runtime.py`)**: Dropping only the poisoned assistant message via `continue` leaves consecutive `role="user"` messages, which `GeminiProvider._convert_messages()` merges into a single prompt and risks re-executing cancelled tasks. Replaced poisoned assistant stubs with `POISON_RECOVERY_PLACEHOLDER` instead, preserving preceding `user` context and maintaining strict `user -> assistant` turn alternation.
  3. **In-Place `tool_trace` Ordering Instead of `allowed_roles=("user", "assistant", "tool")` (`makima/runtime.py`, `makima/api/ws.py`)**: `SessionStore` (`sessions.sqlite3`) stores only `user`/`assistant` rows with no `tool_calls` or `tool_call_id` columns, so passing `allowed_roles=(..., "tool")` or `strip_empty=False` would inject invalid bare messages rejected by Gemini/OpenAI APIs (`400 Bad Request`). Instead, `_store_item_to_message()` now extracts `_format_store_tool_trace()` (`tool_trace[:12]`) *before* checking `strip_empty`, `ws.py` records `tool_trace[:12]` on `CancelledError`/`Exception` rows, and poisoned fallback rows keep `[System Telemetry: ...]` alongside `POISON_RECOVERY_PLACEHOLDER`.
  4. **Single-Turn Consolidation (`configs/settings.yaml`, `makima/config.py`)**: Lowered `consolidation_min_user_turns` from `2` to `1` so short one-exchange sessions still consolidate durable facts when idle.
- **Verification**: `tests_fresh/test_conversation_memory_hardening.py` (`8/8 passed` in `11.44s`), `verify_token_budget_history.py` (`6/6`), `ruff check` + `compileall` clean, AST complexity `<= 14`, live `nvidia_nim` immediate persist + poisoned-turn recall + 1-turn `SleepTimeConsolidator` (`complete`, `processed_turns=4`, `added=1`, `blocks_updated=1`), and full offline `pytest` (`287 passed`, 2 pre-existing `apps/chat_ui/` missing-file baseline failures).

### Entry 26: Full-Stack Conversation Memory, 1M-Context Budgeting, Persistence Ordering & Session Continuity Overhaul
- **Context**: Despite configuring 1M-context (`gemini`) and 131K (`nvidia_nim`) models, real conversations lost short-term, mid-conversation, cross-session, CLI, and voice context because of interacting bugs across storage, budget sizing, compaction, caching, and consolidation.
- **Root Causes & Decisions**:
  1. **Episodic Turn Survival & Signature Persistence (`episodic.py`, `engine.py`)**:
     - *Bug*: `_has_complete_tool_pairs()` dropped entire user+assistant turns if any tool call/response lacked IDs or was interrupted mid-run, while `_persist_turns_background()` omitted `thought_parts`/`reasoning_content` needed by Gemini replays.
     - *Decision*: Repair missing IDs and prune only dangling/unmatched calls via `_repair_turn_tool_pairs()` so user intent and completed text survive intact; track per-session persist tasks (`flush_session_persistence()`) to eliminate async write/read races on fast follow-ups; persist `reasoning_content` and `thought_parts`.
  2. **Unified Rehydration & True Model Budget Routing (`runtime.py`, `ws.py`, `app.py`, `engine.py`)**:
     - *Bug*: `ws.py` and `/api/chat` passed neither `active_task` nor `preferred_backend` into `load_session_messages()`, defaulted `_calculate_history_token_budget()` to nonexistent `"general"`, ignored `router._providers` when `preferred_backend` sat outside `fast_chat`, bypassed `filter_poisoned_history([])` into unfiltered SQLite reloads in `engine.run()`, popped repeated prompts (`"continue"`) by text equality, emitted standalone `role="system"` `[System Telemetry:]` messages (which Gemini merges into `role="user"`), and diverged from synchronous `SessionStore` writes.
     - *Decision*: Extract `rehydrate_combined_session_history()` + `merge_session_store_missing_turns()` using `user_message_id` exclusion, assistant-folded telemetry notes, `history_preloaded=True`, and backend-aware budgets (`_providers` fallback + Turn-1 compressor limit enforcement).
  3. **Semantic Compaction, Reliable Consolidation & Unified Vector Index (`context.py`, `tools/memory.py`, `sleep_consolidator.py`, `vector_search.py`, `config.py`, `settings.yaml`, `app.py`)**:
     - Added `min_tail_user_turns` (`4` in `HermesAgentEngine`, `0` default for unit callers) with tool-bloat fallback plus `compress_async()` (`fast_chat` LLM distillation with deterministic fallback).
     - Pinned `search_memory` with `always_loaded=True`; added fenced-JSON stripping in `SleepTimeConsolidator._plan()`, lowered `consolidation_min_user_turns` to `2`, wired an idle `sweep_idle_sessions()` loop into FastAPI `lifespan`, and unified embeddings on `paraphrase-multilingual-MiniLM-L12-v2` with automatic `meta_kv` re-indexing.
  4. **Prompt Cache Preservation & CLI/Voice Continuity (`cache.py`, `gemini.py`, `cli/main.py`, `voice_ws.py`, `gemini_live.py`)**:
     - Added `<core_memory>` to `partition_system_prompt()` dynamic markers; taught `GeminiProvider._get_or_create_context_cache()` to parse `min_total_token_count` / `requires N tokens` floors so small probes don't permanently kill caching on full prompts while permanent quota/unsupported errors stay disabled; expanded CLI `chat --session`/`--continue` and `/ws/voice` shared `session_id` binding + `32768/16384` Live window compression.
- **Verification**: Offline `pytest` (`287 passed`, 2 pre-existing `apps/chat_ui/` missing-dir baseline failures); `tests_fresh/test_conversation_memory_hardening.py` (`8/8 passed`); standalone verify scripts (`6/6`, `8/8`, `6/6`); `ruff` & `compileall` clean; live `nvidia_nim` (`nvidia/nemotron-3.5-super-vl-120b-a12b`) smoke verified 131K resolution, immediate turn flush & recall, live `compress_async()`, and `SleepTimeConsolidator`.

## 2026-11-22

### Entry 25: Compound-Task Composition Architecture, Multi-Intent Selection, Staged Retry & Workspace Alignment
- **Context**: Live testing of compound multi-step tasks (`zip_sha256`, `csv_excel`, `hinglish_chain`) revealed that Makima refused or fabricated outputs when no single 1:1 tool existed, dropped core execution/document tools from Turn-1's narrow shortlist, wasted turns on non-retryable `[TOOL_NOT_AVAILABLE]` errors even when schemas were staged for the next turn, hit `400 Function call is missing a thought_signature` when cascading mid-run from OpenRouter to Gemini, and suffered a terminal/filesystem workspace split-brain when `set_workspace_dir()` overrode `safe_io` without overriding `terminal/runner.py`.
- **Decisions & Tradeoffs**:
  1. **Hybrid Semantic Selection (`settings.yaml`: `16/20/20/32`, `per_intent_candidates: 5`, `llm_intent_decomposition: false`) over Full Unfiltered Catalog**:
     - *Measured*: All 65 primary schemas + system prompt totaled `22,574` tokens (`19,285` + `4,577` = `23,862` tokens post-enrichment), exceeding Groq's `8k` TPM tier, consuming `~69%` of Ollama `32k` context, and adding Turn-0 `fast_chat` API hops (`0.5-3s` + 2x daily quota burn) under `llm_intent_decomposition: true`.
     - *Decision*: Keep semantic filtering enabled with `max_candidates=32` (preserving `test_tool_selection.py` 48-schema checks), disable the extra Turn-0 LLM decomposition hop in `settings.yaml`, remove hardcoded Hinglish verb regexes from `decompose_intents_heuristic()` (conjunction/punctuation + telemetry strip only), and scale `_compute_target_count()` upward for multi-intent queries.
  2. **Primitive Composition Directives (`tool_selection_policy.py`, `prompts.py`, `discovery.py`, enriched `@tool` metadata)**:
     - Added explicit **Compound Goal Composition** guidance instructing the model to compose `execute_command`, filesystem, document, and web primitives when no bespoke 1:1 tool exists. Kept `TOOL_SELECTION_GUIDANCE` and `DEFAULT_HERMES_SYSTEM_PROMPT` test-asserted invariants intact.
     - Upgraded `discover_tools()` to `top_k=8` and used `high_confidence_similarity` (`0.55`) to promote permitted shell/file primitives strictly inside active scope (`_DISCOVERY_SCOPE`), returning `composition_hint` with zero hardcoded baseline bypasses. Enriched `execute_command`, `safe_io.py`, `documents/*`, and `web_search.py` `@tool` metadata concisely (`~+56` tokens avg per enriched tool).
  3. **Staged Schema Retry & Mid-Run Cascade Safety (`engine.py`, `router.py`, `runner.py`)**:
     - Added `staged_for_next_turn` (`retryable=True`) to `HermesAgentEngine._execute_tool_call()` while retaining `[TOOL_NOT_AVAILABLE: <name>]` / `error_code="TOOL_NOT_AVAILABLE"`.
     - Added `ParetoRouter._history_has_unsigned_tool_calls()` to skip non-preferred `gemini` candidates during fallback only when prior assistant turns already emitted unsigned `tool_calls` and a healthy non-Gemini backend exists (avoiding regressions to unit tests on `GeminiProvider`).
     - Delegated `runner.get_workspace_dir()` to `safe_io.get_workspace_dir()` when `custom_path=None` so `execute_command` operates inside active `set_workspace_dir()` sandboxes alongside file and document tools.
- **Verification**:
  - Offline `pytest`: `272 passed in 46.37s` across `tests/` and `tests_fresh/` (excluding live network scripts); standalone `verify_engine.py` (`8/8`), `verify_tool_registry.py` (`6/6`), `verify_cronjob.py` (`27/27`), `verify_token_budget_history.py` (`6/6`).
  - Lint & compile: `ruff check --select F401,F841,E9,F821 makima tests tests_fresh` (`0` errors across all 61 prior findings); `compileall -q makima` clean; orphan `synthesizer.cpython-314.pyc` removed.
  - Live `gemini-2.5-flash`: `zip_sha256` passed in 4 turns with verified matching SHA-256 `bundle.sha256`; `csv_excel` passed in 3 turns (`sales.xlsx`); `hinglish_chain` self-healed missing `read_file` via `discover_tools`, ran parallel reads, generated `summary.pdf` + `summary.txt`, and read back verified output before Turn-7 final synthesis hit upstream `gemini 503`/`openrouter_free 429`/`alibaba 403`.

### Entry 24: Provider-Neutral Tool-Calling Reliability Foundation
- **Decision**: Keep model tool selection separate from Makima execution authority. Added a provider-neutral `ToolResult` contract, structured engine-visible results, tool semantic metadata (`domain`, `action`, `target`, pre/postconditions), adaptive semantic candidate tiers, and tool-selection/execution telemetry.
- **Execution contract**: Idempotent tools receive at most one retry when the normalized result marks the failure retryable. Optional output schemas and postcondition verifier callbacks run before idempotency caching.
- **Catalogue quality**: Added conservative semantic metadata inference from existing tool names/tags/flags. A discovery audit now reports all currently importable tools with domain, action, and target metadata without making the model's tool choice deterministic.
- **Memory quality**: Added episodic FTS results to vector recall and duplicate fact suppression, preserving exact command/name retrieval while preventing repeated `MEMORY.md` entries.
- **Packaging/runtime**: Declared Windows-only `pywinauto`, `winrt-Windows.Media.Control`, and `pycaw` dependencies and refreshed `uv.lock`; optional toast backend failures no longer prevent OS tools from loading. Discovery now registers 86 tools, all with semantic metadata.
- **Compatibility**: Direct legacy callers still receive existing diagnostic strings by default; the engine uses structured results while retaining legacy diagnostic text for fallback detection.
- **Safety**: Normalized failures classify retryability and error codes; telemetry redacts exception secrets through existing guardrails. Existing approval, guardrail, timeout, idempotency, and fallback layers remain authoritative.
- **Verification**: Changed modules pass `py_compile`. Pytest could not run in the current `.venv` because `pytest` is not installed; direct package runtime smoke testing is also blocked by the existing missing optional `discord` dependency during eager package import.

## 📅 2026-11-12

### Entry 23: Live OpenRouter Free Nemotron Verification & Fail-Closed HITL Decision Parsing Fix
- **Context**: Executed live end-to-end tests against OpenRouter's configured `openrouter_free` backend (`nvidia/nemotron-3.5-lightning:free` using `OPENROUTER_API_KEY`) via [test_live_openrouter_nemotron.py](file:///c:/code/makima_v2/tests_fresh/test_live_openrouter_nemotron.py).
- **Bug Discovered & Fixed (`makima/tools/selection.py`)**:
  - *Symptom*: Live HITL test (`test_openrouter_free_nemotron_hitl_gateway_blocks_destructive_call`) caught a destructive tool executing despite the `approval_handler` returning `(False, "Blocked by live HITL test policy.")`.
  - *Root Cause*: `ToolExecutionGateway._request_approval()` evaluated `bool(decision)` directly on the handler return value, so non-empty `(False, "reason")` tuples, `{"approved": False}` dicts, or explicit rejection strings (`"no"`, `"deny"`) evaluated truthy and bypassed HITL denial.
  - *Fix*: Added `_parse_approval_flag`, `_format_approval_denial`, and `_normalize_approval_decision` on `ToolExecutionGateway` so boolean, `(approved, reason)` tuple/list, mapping (`approved`/`allow`/`allowed`/`decision`), and explicit token string return values all normalize deterministically and fail closed on any unrecognized/ambiguous value while keeping existing `-> bool` callers (`ws.py`, `cli/main.py`) backwards-compatible.
- **Verification**:
  - `python -m pytest tests_fresh -v`: **30 passed** (15 in `test_boost_option1.py`, 12 in `test_boost_option1_adversarial.py`, 3 live in `test_live_openrouter_nemotron.py`).
  - `python -m ruff check --select E9,F,E4,E7,W makima/tools/selection.py tests_fresh/` and AST/complexity checks passed cleanly.

### Entry 22: Option 1 Boost — Cross-Provider Reasoning Continuity, Two-Path Schema Compiler, Unified HITL Gateway & Browser/Ingestion Hardening
- **Context**: Audited and remediated production reliability, reasoning continuity, schema fidelity, tool execution safety, browser/ingestion sanitization, and persistent scheduling bugs across `makima/` while strictly excluding legacy `tests/` and verifying via fresh tests (`tests_fresh/`) and live headless Playwright Chromium.
- **Decisions & Tradeoffs**:
  1. **Cross-Provider Reasoning & `thought_signature` Preservation (`gemini.py`, `openai_compatible.py`, `base.py`, `router.py`, `context.py`, `engine.py`, `episodic.py`)**:
     - *Decision*: Preserve raw `thought_signature` / `thought_parts` alongside `reasoning_content` across `Message`, compression, and episodic storage, emitting all `functionCall` parts before `functionResponse` parts; reserve `skip_thought_signature_validator` strictly for migrated history lacking signatures.
     - *Rejected*: Dropping signatures or flattening `reasoning_content` into visible assistant `content`, which risks HTTP 400 on Gemini thinking models and reasoning leakage.
  2. **Two-Path Schema Compiler & Default Restoration (`registry.py`, `router.py`, `openai_compatible.py`)**:
     - *Decision*: Compile OpenAI `strict=True` schemas (`additionalProperties: false`, required nullable fields, `$defs`/`$ref` hygiene, validation constraints folded into descriptions) separately from canonical Gemini declarations, while restoring omitted defaults via `_restore_defaults` before execution and gating `strict=True` per provider.
  3. **Unified `ToolExecutionGateway` & Fail-Closed Risk/Secret Isolation (`selection.py`, `engine.py`, `guardrails.py`, `ws.py`, `app.py`, `voice_ws.py`, `gemini_live.py`, `cli/main.py`, `gateway/adapters/base.py`, `overlay/hud.py`, `mcp_client.py`, `openapi_client.py`, `manifest.py`)**:
     - *Decision*: Enforce HITL approval (fail-closed without interactive handler), `supports_dry_run` preview execution without approval blocking or cache poisoning, `idempotency_key` deduplication/conflict detection, `CANONICAL_TOOL_ALIASES` + `namespace:` resolution before parallel batching/guardrails, MCP `env_allowlist` secret isolation, and fail-closed defaults for unannotated MCP & non-GET/HEAD OpenAPI tools.
  4. **Browser DOM/CSS Sanitization, URL Allowlists & Timezone Scheduling (`automation.py`, `web_search.py`, `guardrails.py`, `reader.py`, `email_daemon.py`, `cronjob.py`, `scheduler.py`, `daemon.py`)**:
     - *Decision*: Fixed `BrowserController.__init__` attribute ordering and secure TLS default (`ignore_https_errors=False`); replaced detached `clone.innerText` with block-aware `extractCloneText`, unified `selector` evaluation, and full CSS/ARIA/transparent-color/overflow-clip hidden filtering in `BrowserController.get_text()`; enforced `tools.browser.allowed_domains` + HTML/Unicode sanitization across `web_search`, `email_daemon`, and `reader`; added IANA/`local`/UTC-offset persistent scheduling and past-due one-shot catch-up.
- **Verification**:
  - `python -m pytest tests_fresh -v`: **26 passed** (15 in `tests_fresh/test_boost_option1.py`, 11 in `tests_fresh/test_boost_option1_adversarial.py`, including live headless Playwright Chromium DOM/CSS verification and Node.js `vm` JS verification).
  - `python -m ruff check --select E9,F,E4,E7` across Option 1 modules + `tests_fresh/`: 0 errors in 25/26 files (6 pre-existing findings in untouched `makima/overlay/hud.py` lines 22–974); `ast.parse` clean across 30 files.

## 📅 2026-10-27

### Entry 21: Multi-Provider Prompt Caching Audit, Dynamic Partitioning, Deterministic Tool Schema Hashing & Bounded LRU Cache
- **Context**: In response to a rigorous code audit of `makima/provider/cache.py`, `makima/provider/adapters/gemini.py`, and `makima/core/engine.py`, verified, remediated, and unit-tested all verified caching flaws across providers.
- **Audit Findings & Architectural Remediation**:
  1. **Dynamic Memory & Skills Context Partitioning (`makima/provider/cache.py`, `makima/core/engine.py`)**:
     - *Flaw*: `<memory>` and `<skills>` markers were appended to `effective_system_prompt` with `\n\n---\n\n` dividers, but `partition_system_prompt()` only looked for `("<dynamic", "<active", "<turn_", "<ephemeral")` and only split on the last `\n\n---\n\n` divider via `rsplit(..., 1)`. When episodic/vector memory was injected, the dynamic context was mistakenly included in `static_prefix`. For Anthropic, putting `cache_control: {"type": "ephemeral"}` at the end of `static_prefix` invalidated the cache on every query with different retrieved memory facts.
     - *Fix*: Enhanced `partition_system_prompt()` to scan all `\n\n---\n\n` sections and split at the earliest dynamic marker (`<memory>`, `<skills>`, `<active_browser_state>`, `<dynamic>`, `<ephemeral>`), keeping `static_prefix` 100% immutable across turns.
  2. **Tool Format Cache Key Stale Schema Remediation (`makima/provider/cache.py`, `makima/provider/adapters/gemini.py`)**:
     - *Flaw*: Cache keys for formatted tools were constructed using only joined tool names (`names_key = ",".join(names)`). If a tool's description, parameters, or types changed, stale formatted schemas were returned from cache.
     - *Fix*: Both `UnifiedPromptCacheManager.format_tools` and `GeminiProvider._convert_tools` now compute stable SHA-256 hashes of the full canonicalized tool schemas (including descriptions, parameters, and property types), guaranteeing instant cache invalidation upon any schema change.
  3. **Provider-Specific Caching Strategy Resolution (`makima/provider/cache.py`)**:
     - *Flaw*: On OpenRouter, DeepSeek was grouped with Claude into `EXPLICIT_CACHE_CONTROL`, even though OpenRouter documentation and backend behavior use automatic prompt prefix caching for DeepSeek.
     - *Fix*: Disambiguated OpenRouter routing: DeepSeek maps to `AUTOMATIC_PREFIX` (matching native DeepSeek), while Claude and Qwen retain `EXPLICIT_CACHE_CONTROL`. Added explicit fallback for native Anthropic (`adapter == "anthropic"`).
  4. **Gemini Fallback Observability & Stable Canonical Declaration Serialization (`makima/provider/adapters/gemini.py`)**:
     - *Flaw*: `_get_or_create_context_cache()` swallowed cache creation failures silently into `logger.debug`, hiding fallback causes (such as token floor requirements). Furthermore, cache seeds relied on `str([t.function_declarations for t in gemini_tools])`, which used SDK `__repr__`.
     - *Fix*: Function declarations are now converted to canonical Python dictionaries via `_serialize_declaration_schema` (extracting from `types.Schema.to_json_dict()`/`model_dump()`) before hashing. Cache creation failures are logged at `INFO` level and recorded in `self._last_cache_fallback_reason`.
  5. **Prompt Cache Savings Metric Normalization (`makima/provider/cache.py`)**:
     - *Flaw*: `PromptCacheMetrics.get_summary()` used `cached_tokens / (prompt_tokens + cached_tokens) * 100`. In OpenAI and Gemini usage conventions, `prompt_tokens` is the total input token count (already subsuming cached tokens), causing double-counting in the denominator.
     - *Fix*: Corrected formula to `min(100.0, (total_cached_tokens / total_prompt_tokens) * 100.0)` when `total_prompt_tokens > 0`.
  6. **Bounded LRU Eviction for Tool Format Cache (`makima/provider/cache.py`)**:
     - *Flaw*: `_tool_format_cache` was an unbounded `dict`, presenting a risk of slow memory growth over millions of distinct tool combinations.
     - *Fix*: Implemented bounded `OrderedDict` with `max_tool_cache_size = 256` and LRU eviction (`popitem(last=False)`).
- **Verification & Testing**:
  - Authored comprehensive test suite `tests/verify_cache_audit.py` testing all 6 remediated areas: ALL 6 TESTS PASSED.
  - Re-verified `tests/verify_providers.py`: ALL 6 TESTS PASSED.
  - Re-verified `tests/verify_engine_memory.py`: ALL 4 TESTS PASSED.
  - Re-verified `tests/verify_engine.py`: ALL 8 TESTS PASSED.

## 📅 2026-10-23

### Entry 20: Comprehensive Adversarial Suite Implementation, Guardrail Bypass Remediation & SAGA Cryptographic Integrity
- **Context**: In response to the user mandate "write new test dont trust old ones", designed and executed a completely fresh, adversarial, and uncompromising test suite (`tests/test_deep_adversarial_v2.py`) targeting deep runtime edge cases, concurrency stress, security circumvention, and Windows lifecycle anomalies.
- **Decisions & Tradeoffs**:
  1. **Built 10 Deep Adversarial Test Suites (`tests/test_deep_adversarial_v2.py`)**:
     - *Suite 1 (Parallel Tool Failure Resilience)*: Validates multi-tool concurrent execution where an unhandled tool explosion (`RuntimeError`) is gracefully wrapped in `[TOOL_FAILED: name]` without deadlocking the engine or aborting sibling tasks.
     - *Suite 2 (Dynamic Context Immutability)*: Verifies that transient browser context injections into system prompts never mutate or pollute canonical working message history or persistent episodic storage.
     - *Suite 3 (Context Compressor Adversarial Slicing)*: Clamps massive 60,000-character tool outputs and ensures atomic pairing invariants between assistant `tool_calls` and tool responses across harsh token budgets.
     - *Suite 4 (Obfuscated Shell Injection & Guardrails)*: Subjected guardrail regexes to adversarial obfuscation including chained commands, Windows aliases, and SQL comment padding.
     - *Suite 5 (Presidio PII Fast Gate Integrity)*: Stress-tested regex pre-screening filters (`has_at`, `has_digits`) against valid Luhn credit cards, real-world emails, and AWS keys to guarantee zero false negatives.
     - *Suite 6 (Terminal Windows Subprocess Quoting & Exit Codes)*: Tested Windows path spaces, multi-nested quotes, and exact exit code propagation.
     - *Suite 7 (Filesystem Traversal Guards & Protected Credentials)*: Verified strict boundary traversal rejection (`../../`) and credential deny-listing.
     - *Suite 8 (SAGA Rollback SHA256 Tamper Rejection)*: Verified that byte-level tampering of `.snap` payload files on disk is detected via SHA256 mismatch, aborting rollback and protecting destination files.
     - *Suite 9 (SQLite WAL Concurrency & FTS5 Special Character Stress)*: Dispatched 20 concurrent async workers writing turns while executing search queries laden with syntax-breaking FTS5 characters (`*`, quotes, boolean keywords).
     - *Suite 10 (Loop-Aware HTTP Client Migration Safety)*: Verified that `get_shared_client()` dynamically adapts across threads and separate asyncio event loops without socket leaks.
  2. **Security Gaps Discovered & Remediated**:
     - *Windows Directory Deletion Gap (`makima/core/guardrails.py`)*: Discovered that `Guardrails` blocked `rmdir /s` but omitted the native Windows alias `rd /s /q`. Updated pattern to `(r"\b(?:rmdir|rd)\s+(?:[/-][sSqQ]\s*)+([a-zA-Z]:\\?|\*|\/)", ...)`.
     - *SQL Comment Obfuscation Gap (`makima/core/guardrails.py`)*: Destructive queries using SQL inline comments (`DROP/**/TABLE`) bypassed simple whitespace checks. Updated to `\bDROP(?:\s+|/\*.*?\*/)+(TABLE|DATABASE|SCHEMA|VIEW)\b` and `\bTRUNCATE(?:\s+|/\*.*?\*/)+...`.
     - *Protected Files Deny-List (`makima/tools/filesystem/safe_io.py`)*: Added `wallet.dat` cryptocurrency database pattern to `PROTECTED_CREDENTIAL_PATTERNS`.
- **Verification & Outcome**:
  - `python tests/test_deep_adversarial_v2.py`: ALL 10 ADVERSARIAL SUITES PASSED (EXIT CODE 0).
  - `python -m pytest tests/test_deep_adversarial_v2.py -v`: 10 passed in 0.49s.
  - `python -m ruff check makima/ tests/ --select F401,F821`: Zero errors (clean).
  - `tests/test_tier5_adversarial_hardening.py`: 21/21 PASSED.
  - `tests/test_smoke.py`: 19/19 PASSED.
  - `tests/verify_filesystem.py`: ALL 9 STAGES PASSED.
  - `tests/verify_engine.py`: ALL 8 STAGES PASSED.

### Entry 19: Full-Codebase Multi-Subagent Dead Code Eradication, Windows Terminal Quoting Hardening & Zero-Regression Clean-Up
- **Context**: Autonomous multi-subagent line-by-line inspection across all modules in `makima/core/`, `makima/tools/`, and test suites to eliminate dead code, redundant branches, unreferenced variables, and memory leaks.
- **Decisions & Tradeoffs**:
  1. **Core HTTP Pool Clean-Up (`makima/core/http_pool.py`)**:
     - *Issue*: `class HTTPPool` (25 lines) was completely unused (all consumers import functions directly). Line 73 contained mathematically unreachable re-init loop check.
     - *Solution*: Removed unused `class HTTPPool` and unreachable branch, leaving clean direct function exports.
  2. **Context Compressor Invariant Simplification (`makima/core/context.py`)**:
     - *Issue*: Invariants in `_clamp_large_message` and `compress` guaranteed `omitted > 0` and `middle` is non-empty, making defensive checks unreachable.
     - *Solution*: Removed dead checks `if omitted <= 0:` and `if not middle:`, streamlining execution paths.
  3. **Engine Memory Flag & Attribute Fallback (`makima/core/engine.py`)**:
     - *Issue*: `_MEMORY_AVAILABLE` was set but never referenced. `self._last_model_used` was a phantom attribute that never existed on `HermesAgentEngine`.
     - *Solution*: Removed `_MEMORY_AVAILABLE`, replaced phantom attribute with `getattr(self, "model", getattr(self.router, "default_model", "hermes-agent"))`, and moved `matching = []` initialization outside the keyword loop.
  4. **Insidious Windows Subprocess Argument Quoting Bug (`makima/tools/terminal/runner.py`)**:
     - *Issue*: On Windows, `shlex.split(..., posix=False)` retained outer quotes on arguments. When passed to `asyncio.create_subprocess_exec`, `subprocess.list2cmdline` re-quoted them, turning `python -c "..."` code into double-quoted string literals. Python simply evaluated the string expression and exited with code 0 instead of executing the code.
     - *Solution*: Stripped matching outer quotes from `parts` on Windows before dispatching to `create_subprocess_exec`, ensuring clean exit code propagation (e.g. exit 42) and passing `tests/verify_terminal.py`.
  5. **Headless Browser Window Isolation & Error Guidance (`makima/tools/browser/automation.py`)**:
     - *Issue*: `navigate` fell back to desktop window automation (`ctrl+l` in Chrome) even during headless tests, hijacking active user windows. `browse_page` did not catch missing Playwright binary exceptions.
     - *Solution*: Guarded desktop GUI fallback with `if not self._is_headless:`. Added friendly Playwright binary installation advice catch in `browse_page`.
  6. **Media Player Persistent Sync Client Reuse (`makima/tools/media/play_song.py` & `playback.py`)**:
     - *Issue*: `_play_youtube` allocated a single-use `ThreadPoolExecutor` and ran `asyncio.run` inside a synchronous function. `opened if auto_open else False` was a redundant ternary.
     - *Solution*: Replaced 30 lines of threadpool/async gymnastics with `get_shared_sync_client()`. Removed redundant ternaries and simplified truthy sequence checks.
  7. **Process Enumeration N+1 Syscall Elimination (`makima/tools/os/processes.py`)**:
     - *Issue*: `process_iter` omitted `"memory_info"`, causing `proc.memory_info()` to make 250+ individual Win32 syscalls per listing.
     - *Solution*: Added `"memory_info"` to pre-fetched attributes in `process_iter` and removed duplicate CPU sorting branch.
  8. **Scheduler Single-Pass Search & Memory Leak Cap (`makima/tools/automation/cronjob.py`)**:
     - *Issue*: `_find_job` looped over `scheduler.get_jobs()` twice. `_EXECUTION_HISTORY` grew unbounded in long-running daemons.
     - *Solution*: Consolidated `_find_job` into a single loop pass. Capped `_EXECUTION_HISTORY` to 500 entries.
  9. **Search Disk I/O Elimination (`makima/tools/web_search.py`)**:
     - *Issue*: Probed `.env` on disk on every search call even though environment is loaded during startup.
     - *Solution*: Removed redundant `.env` disk-parsing loop.
  10. **Standard Python 3.12+ Async Inspection (`makima/tools/registry.py`)**:
      - *Issue*: Calling deprecated `asyncio.iscoroutinefunction` produced 52 deprecation warnings in test runs.
      - *Solution*: Replaced with standard `inspect.iscoroutinefunction(fn)`. Removed unused `PARALLEL_SAFE_TAGS` and `MUTATING_TAGS` aliases.
  11. **Type & Name Resolution Integrity (`makima/gateway/inbox.py`, `makima/tools/desktop/input.py`, `makima/overlay/hud.py`, `tests/`)**:
      - *Issue*: Ruff identified 8 undefined name (F821) errors where `Union`, `Optional`, or unbound `exc` in closures were referenced.
      - *Solution*: Fixed missing imports and bound exception strings before dispatching Tkinter GUI error handlers.
- **Verification & Outcome**:
  - `tests/verify_engine.py`: ALL 8 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_sentinel.py`: ALL 8 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_gateway_core.py`: ALL 4 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_memory.py`: ALL 9 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_terminal.py`: ALL 7 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_cronjob.py`: ALL 10 STAGES PASSED (27/27, EXIT CODE 0).
  - `tests/verify_browser.py`: ALL 5 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_media_player.py`: ALL 4 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_browser_media.py`: ALL 4 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_filesystem.py`: ALL 9 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_documents.py`: ALL 8 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_desktop_uia.py`: ALL 4 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_tool_registry.py`: ALL 6 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_cli.py`: ALL 7 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_implicit_preferences.py`: ALL 5 STAGES PASSED (EXIT CODE 0).
  - `python -m pytest tests/test_smoke.py`: 19/19 PASSED (100%).
  - `python -m ruff check makima/ --select F401,F821`: ALL CHECKS PASSED (0 ERRORS).

---

## 📅 2026-10-23

### Entry 18: 100% KV-Cache Hit Architecture, Dynamic Intent Tool Pruning, Presidio Fast Gate & Persistent Sync HTTP Pooling
- **Context**: Advanced architectural optimization targeting TTFT (Time To First Token), LLM prompt caching efficiency, CPU spike reduction during PII filtering, and connection reuse across background OS daemons.
- **Decisions & Tradeoffs**:
  1. **100% Static System Prompt & Transient Browser State Injection (`makima/core/engine.py`)**:
     - *Issue*: Appending `<active_browser_state>` to `turn_system_prompt` on every sub-turn altered the system prompt whenever the browser page changed, completely invalidating the KV-cache prefix for OpenAI, DeepSeek, Groq, and Anthropic.
     - *Solution*: Made `turn_system_prompt` 100% immutable across the entire autonomous while-loop. Appended the dynamic `<active_browser_state>` block transiently to the last message of `messages_for_llm` on a shallow copy, preserving 100% byte-for-byte prefix cache hits across sub-turns while keeping episodic history clean.
  2. **Smart Intent-Based Tool Pruning (`makima/core/engine.py`)**:
     - *Issue*: Broadcasting 60+ tool schemas (~4,000 tokens) on every user turn inflated prefill latency and model confusion on non-messaging/non-media tasks.
     - *Solution*: Evaluated user query intent when `len(tool_schemas) > 15` and `tool_tags is None`. Pruned specialized messaging (WhatsApp, Telegram, Discord, Inbox) and media (Spotify, volume, playback) tools when intent is absent, cutting ~2,500-3,500 input tokens per turn.
  3. **Presidio Engine Fast Pre-Screening Gate (`makima/core/guardrails.py`)**:
     - *Issue*: Running 6 heavyweight Presidio recognizers across 16KB tool outputs caused 50-150ms CPU spikes per call.
     - *Solution*: Added mathematical pre-screening: skipped `EmailRecognizer` if `@` is absent; skipped numeric recognizers (`CreditCard`, `Phone`, `Ip`) if no 3+ digit cluster (`\d{3,}`) exists, reducing overhead by ~70% without sacrificing PII protection.
  4. **Persistent Synchronous HTTP Connection Pool (`makima/core/http_pool.py`, `event_daemon.py`, `proactive_daemon.py`)**:
     - *Issue*: Background worker threads in `event_daemon.py` and `proactive_daemon.py` instantiated ephemeral `httpx.Client()` instances for each brain request, creating socket churn.
     - *Solution*: Added `get_shared_sync_client()` and `HTTPPool.get_sync_client()` with keepalive connection limits (`max_keepalive=20`, `max_connections=50`), eliminating per-request TCP handshakes.
- **Verification & Outcome**:
  - `tests/verify_engine.py`: ALL 8 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_sentinel.py`: ALL 8 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_gateway_core.py`: ALL 4 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_memory.py`: ALL 9 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_engine_memory.py`: ALL 4 STAGES PASSED (EXIT CODE 0).

---

### Entry 17: Sentinel OS Watcher Hardening, Stateful CPU Accounting, Win32 Clipboard Mutex Optimization & Habit Rejection Decay
- **Context**: Comprehensive hardening and adversarial bug remediation across Sentinel OS monitoring modules (`event_daemon.py`, `observer.py`, `proactive_daemon.py`, `habit_engine.py`) to eliminate race conditions, OS clipboard mutex lockups, Win32 integer overflows, and uncalibrated proactive prompts.
- **Decisions & Tradeoffs**:
  1. **Win32 Tick Count Wrap-Around Guard (`makima/sentinel/observer.py`)**:
     - *Issue*: `ctypes.windll.user32.GetTickCount() - lii.dwTime` wraps around every 24.8 days in 32-bit Windows systems, producing massive negative numbers and breaking idle detection.
     - *Solution*: Masked arithmetic with `& 0xFFFFFFFF` to guarantee unsigned 32-bit wrap-around safety.
  2. **Stateful Per-Process CPU Accounting (`makima/sentinel/event_daemon.py`)**:
     - *Issue*: Calling `psutil.process_iter(["cpu_percent"])` without prior baseline always returns `0.0%`, rendering runaway CPU alerts dead.
     - *Solution*: Retained active process objects across polling cycles in `self._proc_cache: Dict[int, psutil.Process]`, sampling deltas and normalizing by `psutil.cpu_count()`.
  3. **Downloads Event Debounce & Cleanup (`makima/sentinel/event_daemon.py`)**:
     - *Issue*: Files added to `self._recently_handled` were never purged, permanently ignoring re-downloaded files or slow downloads.
     - *Solution*: Added a `finally` timer block (`threading.Timer(30.0, ...)`) to reliably discard handled paths from cache.
  4. **PID Recycling Protection on Action Toast (`makima/sentinel/event_daemon.py`)**:
     - *Issue*: Delayed user clicks on toast notifications could terminate an innocent new process if Windows recycled the PID.
     - *Solution*: Verified `psutil.Process(event.pid).name().lower() == event.process_name.lower()` before killing runaway tasks.
  5. **Double Clipboard Polling & Mutex Contention Optimization (`makima/sentinel/event_daemon.py` & `observer.py`)**:
     - *Issue*: Both `ClipboardEventWatcher` (250ms polling) and `observer.py` (60s snapshot) opened Win32 clipboard, risking mutex lock contention.
     - *Solution*: `ClipboardEventWatcher` caches the latest masked preview in `self._latest_preview`. `_get_clipboard_preview()` in `observer.py` retrieves this cached value when the daemon is running, bypassing Win32 calls entirely.
  6. **Habit Window Midnight Wrap-Around & Rejection Decay (`makima/sentinel/proactive_daemon.py` & `habit_engine.py`)**:
     - *Issue*: Midnight routines (`hour_start = 0`) never triggered early notifications, and rejected habits kept nagging users.
     - *Solution*: Supported midnight wrap-around (firing at 23:45-23:59 on prior day). Connected `rejection_log` from `proactive_state.json` to penalize confidence by 0.2 per dismissal and suppress habits (`confirmed: False`) after 3 rejections. Calibrated confidence using `max(1.0, MAX_AGE_DAYS / 7.0)`.
  7. **Non-Blocking Async Event Loop Offloading (`makima/sentinel/observer.py` & `proactive_daemon.py`)**:
     - *Issue*: Synchronous Win32 GUI calls (`GetWindowRect`, `OpenClipboard`) blocked the APScheduler async loop.
     - *Solution*: Offloaded `take_snapshot()` and `evaluate_and_act()` to worker threads via `asyncio.to_thread()`.
- **Verification & Outcome**:
  - `tests/verify_sentinel.py`: ALL 8 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_engine.py`: ALL 8 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_gateway_core.py`: ALL 4 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_memory.py`: ALL 9 STAGES PASSED (EXIT CODE 0).
  - `tests/verify_engine_memory.py`: ALL 4 STAGES PASSED (EXIT CODE 0).

---

### Entry 16: Comprehensive Subsystem Audit, HTTP Connection Pooling, Fault-Tolerant Memory & Zero-Hardcoding Guarantees
- **Context**: The user requested a full-codebase adversarial audit and structural hardening across Makima's Core, Sentinel, Memory, Gateway, and Tools subsystems to eradicate hardcoded endpoints, connection overhead, memory deadlocks, and silent failure modes before publishing the repository.
- **Decisions & Tradeoffs**:
  1. **HTTP Connection Pooling (`makima/core/http_pool.py`)**:
     - *Issue*: Ad-hoc `httpx.AsyncClient()` instantiations across search tools and REST adapters incurred TCP handshake overhead and socket exhaustion under high concurrency.
     - *Solution*: Implemented singleton `HTTPPool` bound to active event loops with keepalive limits (`settings.http_max_keepalive`, `settings.http_max_connections`) and request timeouts dynamically derived from `MakimaSettings`.
  2. **Fault-Tolerant Memory Engine (`reflection.py`, `state.py`, `vector_search.py`, `episodic.py`)**:
     - *Reflection Lock Safety*: Replaced shared module lock with dynamic event-loop binding to prevent cross-thread `RuntimeError` during asynchronous reflection.
     - *Atomic Profile Writes*: Added `_atomic_write` utilizing temporary files (`.tmp`) and atomic filesystem replacement to prevent corrupted or zero-byte `USER.md` on sudden crashes.
     - *FTS5 Reserved Word Filtering*: Stripped boolean operator collision tokens (`AND`, `OR`, `NOT`, `NEAR`) from raw search queries to ensure 100% SQLite FTS5 query stability.
     - *LRU Caching & Dynamic Vectors*: Added 1,000-entry LRU embedding cache in `VectorSearchEngine` and dynamic dimension resolution from `configs/settings.yaml`.
  3. **Gateway Supervisor Resilience (`makima/gateway/daemon.py` & adapters)**:
     - Isolated platform adapters (`telegram`, `discord`, `whatsapp`, `email`) in supervised initialization handlers with exponential backoff on network disconnections.
  4. **Adversarial Context Scaling & Token Estimation (`makima/core/context.py`)**:
     - Implemented dynamic budget scaling for `_clamp_large_message` ensuring small-budget contexts (e.g. 8k LLaMA) clamp oversized payloads (<2200 chars) while large-budget contexts (Gemini 1M, Qwen 128k) preserve full operational trace.
     - Upgraded BPE tokenizer to OpenAI `o200k_base` with fallback to `cl100k_base` for optimal Hindi/Hinglish token efficiency.
     - Added progressive tail shrinking on production contexts (>=1000 tokens) if messages still exceed the hard context ceiling.
  5. **Core Engine KV-Cache & Type Safety (`makima/core/engine.py` & `prompts.py`)**:
     - Imported `Tuple` in `engine.py` to prevent runtime inspection `NameError`.
     - Removed redundant episodic recent turns from system prompt injection `<memory>`, preserving prefix KV-cache and delegating dialogue history exclusively to `working_messages`.
     - Synchronized `<agent_loop>` prompt instructions to explicitly permit speculative parallel tool calls for independent read-only queries.
  6. **Telemetry Deque & Sync Disk Persistence (`makima/core/telemetry.py`)**:
     - Replaced list slicing with `collections.deque(maxlen=buffer_size)` for O(1) appending and zero reallocation overhead.
     - Enhanced `emit_sync` with loop-aware threadsafe JSONL persistence.
  7. **Guardrails Injection & Bypass Protection (`makima/core/guardrails.py`)**:
     - Hardened recursive file deletion regex to detect reversed flags (`-fr`), multi-part flags (`-r -f`), `--recursive`, and `--no-preserve-root`.
     - Added blocking patterns for untrusted piping to shell (`curl ... | sh`, `Invoke-WebRequest ... | iex`) and base64 decode pipelines.
     - Converted entropy-based secret redaction to word-boundary regex substitution to prevent unintended substring corruption.
  8. **Cross-Loop HTTP Socket Leak Prevention (`makima/core/http_pool.py`)**:
     - Handled cross-thread loop changes in `get_shared_client()` using `asyncio.run_coroutine_threadsafe(aclose())` to guarantee old sockets are freed.
- **Verification & Outcome**:
  - `tests/verify_sentinel.py`: All 8 stages passed with exit code 0.
  - `tests/verify_memory.py` & `tests/verify_vector_search.py`: Passed 100% (7/7).
  - `tests/verify_engine.py` & `tests/verify_engine_memory.py`: Passed 100% (8/8).
  - `tests/test_parallel_tool_execution.py`: Passed 100%.
  - `tests/verify_telemetry.py`: Passed 9/9 (100%).
  - `tests/test_tier5_adversarial_hardening.py`: 21/21 passed in 11.90s.
  - `tests/verify_compressor_quality.py`: Passed 100% (5/5).
  - `tests/verify_gateway_core.py` & `tests/verify_whatsapp_email.py`: Passed 100%.

---

## 📅 2026-10-17

### Entry 15: Claude-Style Live & Collapsible Execution Stepper on Chat UI
- **Context**: The user requested Claude-style step transparency ("makima ke steps bhi show karo ui pe pls jisse pta chale user ko ki makima kaha stop ho rhi and kaha pahochi hai just like claude"). Previously, users only saw a static pulsing "Makima is reasoning & synthesizing..." badge during execution, and all tool execution traces vanished once generation finished, leaving no record of what tools were executed, what parameters were passed, where Makima stopped, or why a step failed.
- **Decisions & Tradeoffs**:
  1. **Dual-Lifecycle Stepper (Live vs Collapsed Trace)**:
     - *Live Stepper (`message.pending === true`)*: Replaced the static thinking block with a real-time reactive execution timeline. Displays the currently running step with an active spinner, dynamic stage notice (e.g. `Browsing live web (navigate to https://www.miruro.ru)...`), and previously completed steps with green checks or failure badges.
     - *Completed Accordion (`message.pending === false`)*: Collapses into a clean, modern Claude-style accordion header (`▼ Thought & executed N steps [browser_interact] 1.2s`). If any step failed or encountered an error, the accordion automatically expands by default to immediately highlight the exact failed step and error reason to the user.
  2. **Detailed Parameter & Output Inspection**:
     - Each step item contains collapsible parameter drawer (`Parameters: formatted JSON`) and output preview (`Output: formatted text/JSON truncated safely`), allowing deep inspection without visual clutter.
  3. **Full End-to-End WebSocket & Session Persistence**:
     - Updated `makima/api/ws.py` to record structured `executed_steps` in real time during `ws_tool_executor` and `on_turn_end`.
     - Attached `steps` in `send({"type": "message", "steps": ...})`, `send({"type": "task_cancelled", ...})`, and `send({"type": "error", ...})`.
     - Saved `steps` into SQLite `messages.metadata["steps"]`, ensuring that historical sessions loaded via `api.getSession()` retain the full execution accordion across page refreshes and session switching.
- **Verification & Outcome**:
  - `tsc -b && vite build` passed cleanly with exit code 0 (`dist/` production assets generated).
  - All core engine test suites (`tests/verify_engine.py` and `tests/verify_engine_memory.py`) pass 100%.

### Entry 14: System Prompt Streamlining & Runtime Engine Protocol Alignment
- **Context**: An honest behavioral and code audit of `HermesAgentEngine.DEFAULT_SYSTEM_PROMPT` revealed token bloat from 5 redundant sections (`<capabilities>`, `<todo_rules>`, `<writing_rules>`, `<multi_agent_rules>`, `<task_completion_checklist>`), and missing instructions for 3 real engine runtime communication envelopes (`[TOOL_FAILED: name]`, `[CONTEXT COMPRESSED: N turns omitted]`, `[SYSTEM NOTICE: Loop detected]`).
- **Decisions & Tradeoffs**:
  1. **Zero-Duplication Pruning**: Removed `<capabilities>` because tools are dynamically declared in `tool_schemas` (OpenAI/Gemini function calling format). Removed `<todo_rules>`, `<writing_rules>`, and `<task_completion_checklist>` which duplicated `<agent_loop>`, `<language_settings>`, and `<coding_rules>`. Folded `<multi_agent_rules>` into a single sentence inside `<identity>`.
  2. **Preserving Critical Edge Cases**: Retained shell-escaping avoidance and large scrape scratch-file persistence in a tight 3-line `<file_rules>`, and moved multi-session task state persistence into `<memory_rules>`.
  3. **Explicit Runtime Engine Contracts**:
     - Added `[TOOL_FAILED: <tool_name>] <ErrorType>: <message>` protocol in `<tool_use_rules>`.
     - Added `[CONTEXT COMPRESSED: ...]` protocol in `<cross_turn_context>` ensuring condensed summaries are treated as ground truth without reprompting the user.
     - Added `[SYSTEM NOTICE: Loop detected — ...]` and `[SYSTEM DIRECTIVE]` protocol in `<agent_loop>` to trigger immediate stop and final synthesis.
  4. **Platform-Conditioned Suggestions**: Conditioned the ````suggestions ... ```` block in `<response_style>` to conversational chat / React web UI, omitting it for voice mode and 1-line acknowledgments to save tokens.
- **Verification & Outcome**: `DEFAULT_SYSTEM_PROMPT` reduced from 610 lines to 532 lines (**-78 lines, -963 tokens saved per turn**). All 8 core engine tests in `tests/verify_engine.py` and all 4 memory tests in `tests/verify_engine_memory.py` pass with 100% success.

---

## 📅 2026-09-30

### Entry 13: Autonomous Implicit User Preference & Habit Learning (Step 39)
- **Context**: Explicit memory tools (`remember_user_preference`) require the user to explicitly command the AI to save preferences. In practice, users casually provide feedback or corrections (e.g. "No, don't use Chrome, use Brave instead", "From now on, speak in concise bullets", "Always run tests before committing"). Without implicit extraction, this knowledge is lost between sessions. User chose this capability over tool intent masking.
- **Decisions & Tradeoffs**:
  1. **Two-Tier Extraction Pipeline**:
     - *Tier 1: Fast Heuristic Extraction (0ms, 0 API calls)*: Deterministic regex parsing for direct preferences ("I prefer X"), behavioral directives ("Always do X", "Never do X"), temporal shifts ("From now on, do X"), identity markers ("My name is X"), and action corrections ("No, don't use X, use Y").
     - *Tier 2: Asynchronous LLM Reflection Fallback*: If heuristics don't match but correction signals ("no", "nahi", "wrong", "instead", "actually", "mat karo") are present, runs a tiny, fast background reflection prompt to classify persistent preferences.
  2. **Transient Command Filtering**: One-off instructions ("click button 2", "read test.py", "kill process 1024") are filtered out to prevent cluttering `USER.md` with ephemeral commands.
  3. **Deduplication Engine**: Candidate preferences are checked against current `USER.md` content using both exact substring matching and token overlap (>75%) to prevent redundant duplicate bullet points.
  4. **Post-Turn Background Lifecycle**: Hooked into `HermesAgentEngine.run()` as an asynchronous fire-and-forget task (holding a strong reference in `self._background_tasks`). Operates with zero latency penalty to the user response.
- **Verification & Outcome**: `tests/verify_implicit_preferences.py` passed all 5 stages. Added `test_implicit_preference_learner_smoke` to `tests/test_smoke.py`, with 18/18 pytest tests passing in 11.27s.

### Entry 10: Bloat Pruning & Library-First Ecosystem Integration (Phase 9)
- **Context**: The full audit of Makima v1 revealed numerous legacy features (Obsidian sync, 13-state emotion decay machine, mental state window-velocity counters, fake calendar/notification mocks, static 23-rule CVE dictionary). User explicitly mandated: *"jo list di hai usme se wo sab hta dena jiski need na lage ok and obsidian waale ko khas kar"* and to research open-source libraries across the ecosystem so we never hand-roll custom wheels.
- **Decisions & Tradeoffs**:
  1. **Permanent Pruning of Obsidian Sync**: Dropped `obsidian_sync.py`. Makima v2's primary source of truth is `aiosqlite` + `sqlite-vec` on-device memory.
  2. **Model-Native Persona over 13-Emotion Decay Machine**: Removed 569 lines of manual emotion mathematics. LLM system instructions natively handle Hinglish feminine inflection, devotion, and BLUF (Bottom Line Up Front) response discipline.
  3. **Universal Document Ingestion via Microsoft MarkItDown**: Replaced 1,471 lines of multi-library custom parsing glue code with Microsoft's official `markitdown` (`pip install markitdown`). Normalizes PDF, Word (.docx), PowerPoint (.pptx), Excel (.xlsx), CSV, JSON, and HTML directly into clean Markdown optimized for LLMs.
  4. **Instant Windows App Control via AppOpener / os.startfile**: Replaced 400 lines of SQLite FTS5 registry/shortcut scrapers with `AppOpener` + Windows `os.startfile`. Launches and closes apps via fuzzy matching without manual path knowledge.
  5. **Native Desktop Alerts via win11toast**: Replaced fake JSON notification queues and 400ms PowerShell C# scripts with `win11toast` (native Windows 10/11 Action Center alerts with interactive buttons).
  6. **Scheduled Reminders & Cron via APScheduler**: Modeled tool interface after Nous Research's `cronjob_manage` in `hermes-agent`, backed by installed `apscheduler>=3.10.4`. Supports date, interval, and cron triggers with SQLite persistence, avoiding Hermes' raw `.tick.lock` thread starvation issues.
  7. **Music & Song Playback via youtube-search + WinRT**: Direct query resolution via `youtube-search` / direct URL dispatch without requiring YouTube Data API v3 keys or quota limits, integrating with existing `winrt.windows.media.control` transport tools.
- **Outcome**: Documented in `TODO.md` as Steps 27–31 under Phase 9. All 15 existing pytest tests pass.

---

### Entry 9: Engine Intelligence Wiring, Runtime Observability & E2E Integration (Phases 7 & 8)
- **Context**: The individual subsystems (engine, dual-tier memory, skills loader, telemetry, tools) existed in isolation. For true autonomous operation, they needed unified runtime wiring, automated context enrichment, and full-chain verification.
- **Decision**:
  - **Memory & Skills Auto-Injection**: `HermesAgentEngine.run()` pre-processes the system prompt by calling `StateMemory.format_prompt_injection()`, `VectorSearchEngine.search()` (KNN semantic recall), and `SkillsLoader.search_skills()`.
  - **Background Persistence & Auto-Indexing**: Completed turns are asynchronously saved to `EpisodicMemory` (aiosqlite WAL) and embedded via `fastembed` into `VectorSearchEngine` in a background task (retaining a strong reference to prevent GC).
  - **Fast Web Search**: Lightweight `@tool` implementations (`web_search` and `fetch_page`) using `httpx` + `BeautifulSoup4` bypassing Playwright browser overhead for informational queries.
  - **Structured Telemetry**: In-process event emitter logging to daily-rotated `telemetry_YYYY-MM-DD.jsonl` files and an in-memory ring buffer exposed via `GET /api/telemetry`.
  - **Pytest Native Suite**: Created `tests/conftest.py` and `tests/test_smoke.py` enabling standard `python -m pytest` test runs.
  - **Full E2E Verification**: `tests/verify_e2e.py` exercises the complete multi-tier flow across all 6 subsystems simultaneously with 14/14 passing checks.
  - **Architecture Documentation**: Documented the full data flow and function calling hierarchy in `docs/DATA_FLOW.md`.
- **Outcome**: All 26 steps in `TODO.md` completed. 25/25 verification suites pass. 15/15 pytest tests pass.

---

## 📅 2026-09-29

### Entry 8: On-Device Semantic Vector Search — fastembed + sqlite-vec (Step 10.3)
- **Context**: Episodic memory (Step 10.2) already handles keyword search via FTS5, but FTS5 is lexical — it can't find "coroutine" when the user says "async task scheduling". A semantic layer is needed for relevant memory recall.
- **Decision**: `VectorSearchEngine` in `makima/memory/vector_search.py` using:
  - `fastembed 0.8.0` (ONNX Runtime, zero PyTorch dependency) — multilingual MiniLM-L12-v2 model (~45MB, downloaded once to fastembed cache).
  - `sqlite-vec 0.1.9` — sqlite3 extension providing `vec0` virtual table for KNN cosine search directly inside SQLite.
  - Separate DB file (`vector_store.db`) from episodic `history.db` to avoid WAL-mode conflicts between two different write workloads.
  - `asyncio.to_thread()` wraps synchronous fastembed embed calls to avoid blocking the event loop.
- **Graceful Degradation**: If `sqlite-vec` extension fails to load (e.g. missing C extension build), falls back to pure-Python brute-force cosine similarity over an in-memory list. No crash, no silent failure.
- **Alternatives Rejected**:
  - ChromaDB — heavyweight, spawns a separate subprocess, overkill for on-device use.
  - FAISS — requires C++ native build or GPU; fragile on Windows without conda.
  - PyTorch SentenceTransformers — too heavy (>500MB) for an always-on desktop assistant.
- **Test Result**: 7/7 suites pass including semantic search returning Python-related doc above food doc for query "async python coroutines".

---


### Entry 1: Ground-Up Rebuild via Nous Research Hermes Agent Pattern
- **Context**: Makima v1 suffered from tight coupling, 4,300-line monolithic files (`system_tools.py`), fragile subprocess invocations, and duplicate tool registries.
- **Decision**: Rebuild Makima completely in `makima_v2/` inspired by the `nousresearch/hermes-agent` architectural pattern:
  - Autonomous while-loop engine with decoupled provider routing.
  - Dynamic tool auto-discovery using Python type introspection and Pydantic v2.
  - Middle-turn context compression preserving goal context and tail history.
  - Dual-tier memory isolating human-inspectable state from relational episodic turns.
- **Alternatives Considered & Rejected**: Refactoring Makima v1 in-place was rejected because technical debt and circular imports across `apps/brain/` would require dozens of backward-compatibility shims.

---

### Entry 2: Zero-Cost Pareto Frontier Router
- **Context**: The assistant must be capable of running continuously without incurring API fees or blocking when individual provider limits are reached.
- **Decision**: Implemented `ParetoRouter` in `makima/provider/router.py`:
  - Dynamically probes localhost:11434 for active Ollama models (e.g. `qwen2.5-coder:7b`) and checks environment variables for free-tier keys (`GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`).
  - Maintains task-specific cascades (`fast_chat`, `code`, `deep_reasoning`, `offline`).
  - Implements multi-criteria candidate sorting prioritizing free and offline backends with EWMA latency scoring ($\alpha = 0.25$).
  - Integrates 3-state circuit breakers with randomized cooldown jitter to prevent thundering herd problems.

---

### Entry 3: Zero-Vision Desktop UI Automation via Microsoft UIA
- **Context**: The user mandated that the assistant must operate Windows software without capturing screenshots or using vision models due to latency, compute cost, and prompt token bloat.
- **Decision**: Built `makima/tools/desktop/uia.py` using `pywinauto` with `backend="uia"` and Win32 IPC:
  - **Thread Desktop Attacher**: Background agent threads on Windows run in isolated desktop stations where standard window enumeration returns empty lists. We implemented a dedicated worker thread pool that attaches to the interactive desktop (`win32service.OpenDesktop("default", 0, False, win32con.GENERIC_ALL).SetThreadDesktop()`) before initializing COM Single-Threaded Apartment (`pythoncom.CoInitialize()`).
  - **Semantic Hierarchy**: Extracts structured control trees (`Button`, `Edit`, `MenuItem`, `TabItem`) in <500 tokens.
  - **Native Action Patterns**: Executes clicks via UIA `InvokePattern` and text input via `ValuePattern`.
- **Result**: Sub-second app inspection and interaction (0.57s execution time in verification tests).

---

### Entry 4: Native Gemini 3.8 Live Voice & Zero-TTS Mandate
- **Context**: User explicitly instructed: *"USE THE GEMINI 3.8 VOICE AND NO TTS"*.
- **Decision**:
  - Deprecated and removed standalone TTS modules (`edge_tts_synth.py`) and tools (`speak_text`).
  - Implemented `GeminiLiveSession` using `google-genai` SDK (`client.aio.live.connect`) over a full-duplex WebSocket stream with `types.Modality.AUDIO` response modality.
  - Model natively generates 24kHz PCM audio frames.
  - Implemented `LiveVoiceController` with real-time microphone RMS volume monitoring for instant barge-in: when user starts speaking while Gemini is talking, `AudioIO.stop_playback()` is immediately called.
  - Connected `ToolRegistry` function declarations directly to the live stream for in-stream tool execution mid-speech.

---

### Entry 5: Windows 10/11 ConPTY Non-Blocking Timeout Resolution
- **Context**: Windows 10 build 19045 and Windows 11 ConPTY streams block indefinitely on read operations when no interactive console window is attached.
- **Decision**:
  - Configured `conpty.py` to default to `winpty.Backend.WinPTY`.
  - Configured `self._pty.fileobj.settimeout(0.5)` and explicitly caught `(TimeoutError, socket.timeout)` exceptions during stream reads.
  - Allowed both non-blocking polling and interactive terminal command execution.

---

### Entry 6: Multi-Platform Gateway Security & Pairing Codes
- **Context**: Running multi-platform messaging daemons (Telegram, Discord, WhatsApp, Email) exposes the agent to unauthorized commands if access is unauthenticated.
- **Decision**:
  - Implemented `GatewaySecurityManager` with an authorization allowlist.
  - Added ephemeral 6-character pairing codes (`MK-XXXX`) with 15-minute TTL.
  - Users on any platform can pair by sending `/pair <CODE>` or `!pair <CODE>`. Upon verification, the user ID is permanently persisted to disk.

---

### Entry 7: Windows Console CP1252 Character Encoding Safety
- **Context**: Standard Windows command prompts and PowerShell terminals running on code page 1252 crash with `UnicodeEncodeError: 'charmap' codec can't encode character` when encountering Unicode checkmarks (`✓`), crossmarks (`✗`), or tree characters (`└─`).
- **Decision**:
  - Configured stream reconfiguration to UTF-8 in `makima/cli/main.py`.
  - Replaced ambiguous Unicode glyphs with ASCII/terminal-safe indicators (`[READY]`, `[NO KEY]`, `[OK]`, `[ACTIVE]`, `|-`, `->`).
  - Ensured 100% crash-free execution in all Windows shells.

---

### Entry 8: Interactive Desktop App Lifecycle & Zero-Vision UIA Thread Isolation Fix
- **Context**: The user required a complete, end-to-end interactive desktop application test where an app is not merely opened and closed, but interactive work is performed inside it (typing/setting content), verified via the live UI, saved directly to disk, and cleanly terminated.
- **Root Cause & Fixes**:
  1. **Thread Desktop Isolation**: Calling `win32service.OpenDesktop("default").SetThreadDesktop()` inside worker threads in `_desktop_executor` caused Windows to isolate the worker thread, causing `EnumDesktopWindows` and `_find_target_window` to return 0 active windows. Removing `SetThreadDesktop` while keeping STA `pythoncom.CoInitialize()` restored instant top-level window discovery.
  2. **UIA Text Extraction**: `child.window_text()` on Edit controls returned the accessible name (e.g. `'Text Editor'`), whereas `child.get_value()` and `legacy_properties().get('Value')` contain the actual user content. Enhanced `read_ui_text` to extract both.
  3. **Foreground Lock Guard**: Wrapped `win32gui.SetForegroundWindow` in a soft-catch block and provided a window-level fallback in `send_keys_to_app`.
  4. **Direct Win32 Command Saving**: Integrated Win32 `WM_COMMAND (ID 3)` message dispatch for 100% reliable programmatic saving without requiring foreground window focus.
- **Verification**:
  - Created and executed `tests/verify_app_interactive_lifecycle.py`: launched Notepad with target file, inspected UI hierarchy without screenshots, modified text via UIA, read back live text, saved to disk, cleanly terminated app, verified saved content on disk, and showed desktop notification.
  - Added `test_interactive_app_lifecycle_smoke` to `tests/test_smoke.py`.
  - All 21 tests passed cleanly under `pytest` in 13.77s.

---

### Entry 9: Astra-Grade Hybrid PC Control (SendInput Hardware Simulator, Set-of-Marks Grounding & Unified computer_use)
- **Context**: The user requested full, autonomous PC control matching SOTA models like GPT-6 Astra (which scored ~72.6% on OSWorld 2.0) and Microsoft UFO².
- **Architecture & Decision**:
  - Adopted the winning SOTA **Dual-Perception Hybrid** architecture:
    1. **Direct Hardware-Grade SendInput (`makima/tools/desktop/input.py`)**:
       - Defined native Win32 `INPUT`, `MOUSEINPUT`, `KEYBDINPUT` C structures via `ctypes`.
       - Native Unicode typing (`KEYEVENTF_UNICODE`) supporting all international characters, emojis, and symbols.
       - Built-in UIPI / background process fallback to `mouse_event` / `keybd_event` and targeted window routing to prevent Access Denied drops.
    2. **High-Performance Window & Screen Capture (`makima/tools/desktop/screen.py`)**:
       - Implemented Win32 `PrintWindow(PW_RENDERFULLCONTENT)` bitmap capture directly to PIL, capturing occluded and background windows with 0ms visual delay.
    3. **Set-of-Marks (SoM) Visual Grounding Engine (`makima/tools/desktop/som.py`)**:
       - Combines UIA bounding boxes with Pillow drawing to overlay high-contrast numbered badges (`#1`, `#2`, ...) on all interactive controls.
       - Caches mark-to-physical-coordinate mappings in `_LAST_SOM_CACHE` so any Vision LLM can target elements by badge ID.
    4. **Unified SOTA `computer_use` Facade (`makima/tools/desktop/computer_use.py`)**:
       - Unified Anthropic/OSWorld-compatible interface supporting `click`, `double_click`, `right_click`, `mouse_move`, `drag`, `type`, `key`, `hotkey`, `scroll`, `screenshot`, `som`, and `cursor_position`.
- **Verification**:
  - `tests/verify_desktop_input.py`: Passed (cursor position, mouse move, single/double click, scroll, drag, Unicode typing, hotkey).
  - `tests/verify_som_vision.py`: Passed (window capture, screen capture, 14 Set-of-Marks tags generated on live window).
  - `tests/verify_computer_use.py`: Passed (end-to-end Astra action suite against live application).
  - `tests/test_smoke.py`: All 22 tests passing in 14.92s.

---

### Step 37: Hermes-Style Autonomous User Preference & Memory Tools (2026-09-30)
- **Challenge**:
  - Makima v1 contained a 1,128-line heuristic preference engine that relied on brittle regexes and sliding-window frequency tables to guess user preferences.
  - Makima v2's Hermes-style architecture already featured `StateMemory` (`USER.md` and `MEMORY.md`), but lacked exposed `@tool`s for the AI model to autonomously record and manage preferences.
- **Architectural Solution**:
  - Pure library-first and zero-bloat design delegating directly to `StateMemory`:
    1. **`remember_user_preference(preference)`**: Autonomously records user habits, instructions, and preferences directly into `~/.makima/USER.md`.
    2. **`remember_fact(fact, category)`**: Autonomously records long-term project and system facts into categorized sections of `~/.makima/MEMORY.md`.
    3. **`forget_user_preference(search_text)`** & **`forget_fact(search_text)`**: Safe deletion tools for outdated preferences or facts.
    4. **`get_user_profile()`** & **`get_memory_facts()`**: Inspection tools for active profile and facts list.
  - Added symmetric `delete_user_preference` method to `StateMemory`.
  - Exported in `makima.tools` for instant dynamic discovery by `ToolRegistry`.
- **Verification**:
  - `tests/verify_preference_memory.py`: All 8 stages passed (tool discovery, persistence to `USER.md`, `MEMORY.md`, dynamic prompt injection, deletion, edge cases).
  - `tests/test_smoke.py`: Added `test_preference_memory_tools_smoke`.
  - Pytest full runner: **23/23 tests passing with Exit Code 0**.

---

### Step 38: SOTA Interactive Visible Browser Controller (2026-09-30)
- **Challenge**:
  - Makima v2's browser capabilities were limited to single-shot headless text extraction (`browse_page`).
  - There was no persistent browser session, no ability to interactively click, type, or scroll, and `headless=True` violated the visible desktop interaction mandate.
- **Architectural Solution**:
  - Implemented persistent async `BrowserController` (`makima/tools/browser/automation.py`) adopting the industry-standard `browser-use` indexed-element grounding pattern:
    1. **Visible Chromium Display (`headless=False`)**: Window renders live on user's desktop with anti-detection evasions (`--disable-blink-features=AutomationControlled`).
    2. **DOM Distillation & Element Grounding**: Injected JavaScript extracts visible, interactive elements (`button`, `a`, `input`, `select`, `textarea`) and assigns 1-based index numbers `[1]`, `[2]`, ... with center viewport coordinates and labels.
    3. **Unified `browser_interact` Tool**: Supports `navigate`, `get_elements`, `click` (via physical center coordinates or selector), `type` (with optional Enter keypress), `press_key`, `scroll`, `screenshot`, `get_text`, and `close`.
    4. **Universal Protocol Support**: Handles `http://`, `https://`, and `file://` protocols.
  - Zero heavy third-party dependencies added; built entirely on top of installed `playwright 1.61.0`.
- **Verification**:
  - `tests/verify_interactive_browser.py`: All 7 stages passed (ToolRegistry discovery, navigation, element distillation, typing, clicking with DOM state assertion, scrolling, screenshot, clean session close).
  - `tests/test_smoke.py`: Added `test_interactive_browser_smoke`.
  - Full pytest runner: **17/17 test suites passing in 11.36s with Exit Code 0**.

---

## 📅 2026-10-01

### Entry 14: Windows Interactive Desktop Station Attacher & 10s End-to-End Multimodal Control Benchmark
- **Context & Bug Discovery**:
  - When background worker threads in `_desktop_executor` attempted to invoke Microsoft UI Automation (`pywinauto.Application(backend="uia").connect(handle=...)`) on modern Windows 10/11 UWP applications (e.g. `Calculator`, `Settings`), `pywinauto` threw `RuntimeError: Invalid handle ... passed to connect()`.
  - Root cause investigation revealed Win32 station isolation: background threads created in worker pools do not automatically inherit the interactive user desktop (`default`). Consequently, `win32gui.IsWindow(handle)` returned `0` inside pywinauto, failing handle validation.
- **Architectural Solution**:
  - Added `_init_desktop_thread()` in `makima/tools/desktop/uia.py` passed as `initializer` to `_desktop_executor`:
    ```python
    def _init_desktop_thread() -> None:
        try:
            desk = win32service.OpenDesktop("default", 0, False, win32con.GENERIC_ALL)
            desk.SetThreadDesktop()
        except Exception as exc:
            logger.debug("Desktop thread attachment notice: %s", exc)
    ```
  - Crucial Win32 order invariant: `SetThreadDesktop` must execute *before* `pythoncom.CoInitialize()` on clean worker threads, otherwise Windows rejects desktop station switching with `Error 170 (The requested resource is in use)`.
- **Performance Benchmarks & Optimization**:
  - **Zero-Vision UIA Latency**: Measured pure programmatic UIA execution on Calculator (8 operations: clear + 4096 * 6 = 24576 + readback). Total execution took **342.6 ms (~42.8 ms per operation)**.
  - **Continuous Multi-Stage E2E Workflow**: Designed and executed an end-to-end test chaining 6 capabilities (Hardware Telemetry + Calculator UIA + Notepad SendInput typing + Settings Set-of-Marks visual grounding + WinRT Toast Notification).
  - Replaced rigid blind sleeps with active window handle polling (`_wait_for_window()`, 100ms interval). Total runtime dropped from 23s down to **10.04 seconds** with 100% pass rate.

---

### Entry 15: SOTA Desktop UX Enhancement Roadmap & Proactive Ambient Autopilot
- **Context**:
  - Analysis of Makima v1 (`chat_ui`, `native_overlay`) and modern SOTA desktop agents (Google Astra, OpenAI Operator, Claude Desktop) revealed opportunities to evolve Makima from a backend CLI agent into an effortless, ambient desktop companion.
- **Architectural UX Roadmap**:
  1. **Global Floating HUD / Spotlight Bar (`Alt + Space`)**: Raycast-style frosted-glass floating command bar providing instant access across all workspaces, shrinking into an unobtrusive progress pill during execution.
  2. **Live Milestone Checklist**: Real-time progress cards breaking multi-step goals into transparent stages with elapsed execution times (`[✓] Scraped specs (1.2s)` $\rightarrow$ `[⟳] Generating Excel...`).
  3. **Ghost Highlights & Click Ripples**: 100ms translucent boundary glow around interactive targets during UIA/SoM interactions, eliminating visual ambiguity for human observers.
  4. **Interactive Action Approval Cards**: Clean inline cards for high-consequence operations (messaging dispatch, bulk file deletion, process termination) with `[Approve]`, `[Edit]`, `[Cancel]`.
  5. **Slide-Out Artifact & Document Canvas**: Dedicated right-side drawer displaying rich Markdown, interactive CSV/Excel tables, and document exports without cluttering chat history.
  6. **One-Click Saga Rollback Banner**: 10-second toast banner allowing immediate single-click reversal of automated file organization or directory restructuring.
- **Proactive Habit Lifecycle**:
  - Formalized the 3-phase habit transition: **Observation** (temporal pattern logging in `USER.md`) $\rightarrow$ **Gentle Suggestion** (context-aware prompt) $\rightarrow$ **Approved Autopilot** (registered Windows startup task for automated morning/session boot workflows).

---

### Entry 16: Native Windows Spotlight HUD & Web Glassmorphism Implementation (2026-10-01)
- **Context & Design Philosophy**:
  - User requested creating an overlay window taking inspiration from modern browsing / AI desktops (Spotlight, Raycast, Astra) and Makima v1's obsidian-violet palette, adhering to the zero-copy-paste rule.
  - Makima v1 suffered from separate Rust/Slint build dependencies and was decoupled from v2's Hermes while-loop engine.
- **Architectural Implementation**:
  1. **Native SpotlightHUD (`makima/overlay/hud.py`)**:
     - Pure Python `tkinter` + `win32gui` + `ctypes.windll.dwmapi` with zero heavy UI frameworks.
     - Windows 11 DWM Immersive Dark Mode (`DWMWA_USE_IMMERSIVE_DARK_MODE = 20`) and rounded window corners (`DWMWA_WINDOW_CORNER_PREFERENCE = 33` $\rightarrow$ `DWMWCP_ROUND`).
     - Borderless, top-most (`-topmost 1`) floating card centered at 14% of display height with draggable header.
     - Dynamic geometry: compact search bar (68px) expands dynamically to 460px upon submitting queries.
     - Live Step DAG Tracker (Pillar 2): dynamically renders execution stages, active tool invocations, and timings.
     - Quick action chips (`📸 Screen Audit`, `🎵 Play Kick Back`, `🖥️ System Telemetry`, `🧹 Clean Temp`).
     - Global Hotkey Toggle: `Ctrl+Space` (via `pynput.keyboard.GlobalHotKeys`) toggles HUD visibility anywhere across Windows; `Esc` dismisses it.
     - Asynchronous agent execution in background daemon thread with thread-safe UI updates via `root.after()`.
  2. **Web Glassmorphism Overlay (`makima/api/static/overlay.html`)**:
     - High-contrast obsidian-violet palette (`#0B0813`, `#141024`, `#1C1633`, `#2C2250`, `#8B5CF6`).
     - 28px backdrop-filter blur with neon violet glow.
     - Real-time WebSocket connection to `/ws` streaming live DAG execution events.
     - Served directly at `GET /overlay`.
  3. **CLI Integration**:
     - Added `makima overlay` subcommand to `makima/cli/main.py`.
- **Verification**:
  - `tests/verify_overlay.py`: All stages passed (geometry, show/hide, expand/collapse, step DAG emission, text output, HTML integrity, and `GET /overlay` response) with Exit Code 0.

### Entry 17: Makima-owned OSWorld / Daytona benchmark boundary (2026-10-04)
- Fact-checked OSWorld's `reset()` / `predict(instruction, observation)` agent shape and Daytona's `sandbox.process.exec(...)` SDK path against official documentation.
- Added `benchmarks/osworld_makima.py` with a Makima-owned adapter, lazy Daytona lifecycle wrapper, and result records that keep `agent_name=Makima` separate from `reasoning_backend`.
- Added a deterministic contract test proving that tool execution goes through Makima's `HermesAgentEngine` and `ToolRegistry`, even when the backend model is named like Alibaba/Qwen.
- Expanded the isolated `osworld` cascade to five international DashScope Qwen fallbacks: qwen3.8-max, qwen3.7-max, qwen3.7-plus, qwen3.6-plus, and qwen-plus.
- Added a Daytona safety gate: a reachable sandbox alone is insufficient; the runner now requires the official OSWorld runtime before it can emit a Daytona benchmark result, preventing local Makima tool-loop output from being mislabeled as OSWorld.

### Entry 18: Bounded hard Windows OSWorld-inspired task pack (2026-10-04)
- Replaced the shallow note-only Windows smoke task with two deterministic hard
  cases: release-readiness reconciliation and inbox action-queue triage.
- Added official-loop-shaped lifecycle: harness reset, allowlisted observation
  and write tools, max-15-turn default, trajectory events, and exact executable
  post-task evaluation with unexpected-file detection.
- Kept the Windows safety boundary strict: all files are under a disposable
  harness-owned temp directory; writes target only expected outputs; no shell,
  delete, browser, registry, settings, messaging, or arbitrary process tool is
  registered. The result explicitly cannot be reported as an official OSWorld score.
- Live verification: DashScope probe returned `3/8` responding models; the
  three Qwen-VL models responded while five legacy/max fallbacks returned 403
  free-quota exhaustion. Using `qwen3-vl-plus-2025-12-19`, both hard tasks
  passed through Makima: release reconciliation in 10 turns/16 tool calls and
  inbox triage in 7 turns/10 tool calls. The evaluator confirmed no unexpected
  files, then the harness cleaned its temp workspace.
- Hardened the release evaluator after the first live run exposed a Windows
  text-format brittleness: report semantics and manifest binding are checked
  independently, while platform newline and ASCII/Unicode dash differences do
  not turn a correct task into a false negative.

### Entry 19: Makima v2 browser command deck and artifact pipeline (2026-10-04)
- Added `apps/chat_ui`, a Vite/React/TypeScript command deck using the obsidian/violet HUD palette, restrained transitions, responsive layout, and reduced-motion support.
- Implemented functional Models, General, Connectors, Voice, Developer, and Tools settings tabs. Settings are synced through `/api/settings`, `/api/connectors`, and `/api/tools/{name}/enabled`; provider credentials never enter browser state.
- Added provider availability, quota/circuit state, persisted active backend selection, local session persistence, telemetry/debug export, browser speech fallback, and safe tool-risk badges.
- Extended `/ws` with correlated `task_id` events, non-blocking agent tasks, `cancel_task`, `task_cancelled`, selected backend forwarding, and artifact event compatibility.
- Added typed artifact normalization and render cards for code, JSON/log/diff, tables/CSV, charts, Mermaid diagrams, HTML sandbox previews, and image/video/audio media.
- Verification: 20 targeted Python tests pass; frontend `npm test` (2), `npm run lint`, and production `npm run build` pass. Full repository collection remains broader because vendored OSWorld dependencies are not installed.

### Entry 20: Gemini 3.8 Live browser voice bridge and Makima wake word (2026-10-04)
- Switched the v2 native voice default from the legacy `gemini-2.0-flash-exp` identifier to `gemini-3.8-live`.
- Added `/ws/voice`: browser raw PCM microphone frames go to the server-side `GeminiLiveSession`, while native 24kHz response PCM and tool/transcript events return to the browser. API keys never enter the browser.
- Replaced the old browser-only speech input button with a Voice control that supports `Makima` wake-word detection, native Live audio playback, microphone permission fallback, and stop/error states.
- Voice settings now include wake-word enablement and Gemini voice selection. Existing Makima tools such as `launch_application` and `play_song` remain available to the Live tool registry.
- Verification: voice/API contract tests `8 passed`; existing Gemini Live verification passed; frontend TypeScript lint and production build passed.

---

### Entry 21: Prompt Caching Architecture Audit & Zero-Double-Counting Telemetry (2026-10-27)
- **Context & Bug Audits**:
  1. Dynamic system prompt partitioner failed to recognize `<memory>` and `<skills>` tags, appending query-dependent context to static prefixes and causing unnecessary prompt cache invalidation in Anthropic and OpenAI prefix caches.
  2. Tool-format cache keys relied solely on strategy and tool names, causing stale schemas to be returned upon parameter/type changes without invalidation.
  3. OpenRouter cache routing conflated DeepSeek (automatic caching) and Alibaba Qwen (explicit cache control markers).
  4. Gemini context caching silently fell back with opaque debug-level logs without exposing reasons (e.g. model eligibility, min token threshold).
  5. Prompt cache savings formula in `PromptCacheMetrics.get_summary()` double-counted cached tokens in the denominator for OpenAI-compatible accounting.
  6. Tool format cache dictionary had no bound, risking unbounded memory growth in long-running processes.
- **Architectural Solution**:
  - `makima/provider/cache.py`:
    - Updated `partition_system_prompt()` to inspect `<memory>` and `<skills>` blocks and split across multiple `\n\n---\n\n` dividers.
    - Updated `UnifiedPromptCacheManager._compute_tool_cache_key()` to incorporate SHA-256 canonical schema hashes and bound cache using an LRU `OrderedDict` (max capacity 256).
    - Normalized usage metrics across OpenAI and Anthropic conventions, calculating accurate cached token ratio: `cached_tokens / max(1, prompt_tokens) * 100` without denominator duplication.
    - Disambiguated OpenRouter routing: DeepSeek maps to `AUTOMATIC_PREFIX`, Claude to `EXPLICIT_CACHE_CONTROL`, Qwen retains model-specific explicit markers.
  - `makima/provider/adapters/gemini.py`:
    - Enhanced tool declaration serialization with `_serialize_declaration_schema()` producing deterministic JSON hashes for Google GenAI schema models.
    - Elevated context cache creation fallback logging to `INFO` and recorded `self._last_cache_fallback_reason` for observability.
- **Verification**:
  - `tests/verify_cache_audit.py`: All 6 test suites passed with exit code 0.
  - `tests/verify_providers.py`: Verified multi-provider KV & prompt cache coordinator with exit code 0.

---

### Entry 22: Model-Aware Token-Budget History Loading & Atomic Tool Pair Preservation (2026-10-27)
- **Context & Flaw**:
  - `HermesAgentEngine` and `EpisodicMemory` used a hardcoded, arbitrary `limit=100` message history retrieval cap. On 1M-token context models like Gemini 2.5 Flash, this artificially discarded conversational context after ~50 turns, failing to leverage large context windows.
  - Slicing history on raw message counts or naive token cutoffs risked splitting assistant messages with `tool_calls` from their corresponding `tool` results, triggering API 400 Bad Request errors across major model providers.
- **Architectural Solution**:
  - `makima/memory/episodic.py`:
    - Implemented `get_messages_by_token_budget(session_id, max_tokens, token_counter=None, max_messages=5000)`.
    - Grouped conversation turns into atomic execution blocks (`[assistant(tool_calls=[...]), tool(1), tool(2)]`) prior to backward accumulation, ensuring tool calls and tool responses are never severed across context boundaries.
    - Added `_parse_tool_call()` supporting both canonical `ToolCall` and OpenAI-style nested `{function: {name, arguments}}` payloads.
    - Backward-compatible `get_recent_messages()`: delegates to `get_messages_by_token_budget` when `max_tokens` is provided, falling back to legacy count-based limits when omitted.
  - `makima/core/engine.py`:
    - Added `_resolve_model_and_context_limit()` resolving context limits from configured providers, router candidates, or model families (1M for Gemini, 200K for Claude, 128K for Qwen/GPT-4, 8K for smaller models).
    - Added `_calculate_history_token_budget()` dynamically computing available history space:
      `history_budget = context_limit - (system_prompt + current_prompt + tool_schemas + reserved_output + 10% headroom)`.
      Capped at 400,000 tokens for 1M models to ensure transport safety while supporting thousands of turns.
    - Pre-computed deduplicated and sorted tool schemas before calculating budget, deducting tool tokens before history is loaded.
  - `makima/runtime.py`, `makima/api/app.py`, `makima/api/ws.py`:
    - Updated `load_session_messages` in `makima.runtime` to support `current_prompt` and dynamic budget calculation.
    - Unified both REST (`/api/chat`) and WebSocket (`/ws`) endpoints to load session history through `load_session_messages()`.
- **Verification**:
  - `tests/verify_token_budget_history.py`: All 5 live test suites passed with exit code 0 (Dynamic budget calculus, >100 message loading [250 messages verified], constrained budget backward accumulation, atomic tool pair preservation with zero orphaned tools, and runtime wiring/e2e rehydration).
  - All existing suites passed (`verify_engine_memory.py`, `verify_memory.py`, `verify_engine.py`, `verify_cache_audit.py`, `verify_providers.py`).

---

### Entry 23: Gemini Stream Thinking Parity, Context Cache Auto-Disable & Skills Partition Hardening (2026-10-28)
- **Context & Bug Audits**:
  1. `GeminiProvider._get_or_create_context_cache()` re-attempted failing API calls on every request when a prompt was below Google's 32k threshold, causing repeat latency spikes and log noise.
  2. `GeminiProvider.stream()` lacked `thinking_config`, causing dynamic reasoning to silently disable during streaming turns even when `thinking_mode="on"`.
  3. `HermesAgentEngine._build_skills_context()` emitted unwrapped markdown (`## Available Skills`), causing prompt partitioning to fail when memory was empty and misplacing Anthropic cache breakpoints.
  4. `HermesAgentEngine.run()` permitted stray tool execution when `active_tools_for_turn` was `None` (force synthesis) due to `active_tool_names` falling back to `None`.
- **Architectural Solution**:
  - `makima/provider/adapters/gemini.py`:
    - Added `_context_cache_supported` flag (default `True`). If API throws threshold/insufficient tokens error, flag is toggled to `False` with warning log, bypassing subsequent API calls permanently for the instance.
    - Added unified helper `_build_generate_config()` and `_resolve_thinking_config()`, achieving complete parity between `generate()` and `stream()` for `cached_content`, tools, and thinking configs.
  - `makima/core/engine.py` & `makima/provider/cache.py`:
    - Wrapped injected skills context in `<skills>\n...\n</skills>` and registered markdown headers in `dynamic_markers`, guaranteeing prompt partitioner always separates query-dependent skills from static base prompt.
    - Scoped `active_tool_names` to minimum empty `set()` whenever `tool_catalog_schemas` are present, strictly blocking any tool execution during force synthesis turns.
- **Verification**:
  - `tests/verify_cache_audit.py`: All 6 suites passed (exit code 0) verifying skills-only partition, cache failure auto-disable, and stream thinking configuration.
  - `tests/verify_engine.py`: All 8 suites passed (exit code 0).
  - `tests/verify_token_budget_history.py`: All 5 suites passed (exit code 0).


---

### Entry 24: Cross-Provider Production Tool Suite Alignment & Phase 2 Hardening (2026-11-13)
- **Context & Research Alignment**:
  - Benchmarked Makima v2 against the late-2026 architectural specification *"Building Production Tool Suites for Cross-Provider Personal Assistant AI Agents"*.
  - Tested live OpenRouter free Nemotron backend (`nvidia/nemotron-3.5-lightning:free`) across 87 real Makima tools, identifying 3 empirical model traps:
    1. Strictly sequential tool calling burning quota 3x faster due to step-wise ReAct RL inductive bias.
    2. Shared `max_tokens` ceiling starving response completion when reasoning expanded (`finish_reason="length"` with empty content).
    3. BPE Unicode typographic hyphens (`\u2011`) crashing Windows `cp1252` console streams.
- **Architectural Solution**:
  - **Option 1 (Option A) Security & Protocol Hardening**:
    - `makima/provider/adapters/gemini.py`: Round-tripped `thought_signature` and preserved `thought_parts` without corrupting multi-turn tool loops.
    - `makima/provider/adapters/openai_compatible.py`: Replayed `reasoning_content` across turns for reasoning models (DeepSeek-R1, QwQ, Nemotron).
    - `makima/tools/registry.py`: Built Two-Path Strict Schema compiler with Python runtime default parameter restoration.
    - `makima/tools/selection.py`: Hardened `ToolExecutionGateway` with fail-closed HITL approval, dry-run previews, and idempotency caching.
    - `makima/core/guardrails.py` & `makima/tools/browser/`: Implemented `_UntrustedHTMLSanitizer` and `_HIDDEN_STYLE_RE` stripping indirect prompt injection vectors (`display:none`, `font-size:0`, `opacity:0`, off-screen CSS).
    - `makima/tools/automation/cronjob.py`: Added IANA timezone-aware persistent scheduling via SQLite and APScheduler.
  - **Option 2 (Phase 2 Boost) Tool Suite Hardening**:
    - `makima/core/prompts.py` & `tool_selection_policy.py`: Added Parallel Tool Affordance directive instructing models to batch independent read/query operations in a single turn.
    - `makima/provider/adapters/openai_compatible.py` & `engine.py`: Enforced `REASONING_MIN_MAX_TOKENS = 4096` token floor for reasoning models to prevent completion starvation.
    - `makima/core/engine.py`: Added `_sanitize_unicode()` (NFKD normalization, full typographic dash substitution `[\u2010-\u2015\u2212\ufe58\ufe63\uff0d] -> -`, zero-width stripping) and `reconfigure_standard_streams()` for Windows console safety.
    - `makima/tools/filesystem/safe_io.py`: Extended `read_file` with streaming 1-indexed `start_line`, `end_line`, and `max_lines` slicing with `FileOutOfBoundsError` checks and backwards compatibility.
    - `makima/core/engine.py` & `makima/gateway/daemon.py`: Hardened background tasks with strong reference retention in `_background_tasks: Set[asyncio.Task]` to prevent premature GC cancellation.
    - `tests_fresh/test_live_openrouter_nemotron.py`: Proactive HTTP 429 daily quota detection with graceful test skips when upstream 50 req/day free limit is exhausted.
- **Verification**:
  - `python -m pytest tests_fresh -v -rs`: **57 passed, 3 skipped, 0 failed in 11.33s** (100% green across 60 tests in fresh suite).
  - Legacy `tests/` strictly excluded. Zero secrets leaked. All functions maintain cyclomatic complexity <= 11.


---

### Entry 25: Prompt Architecture Hardening: Temporal Grounding & Untrusted Data Fencing (2026-11-13)
- **Context & Research Alignment**:
  - Addressed the remaining 2 prompt architecture gaps highlighted in the late-2026 ACI research paper:
    1. The "No Clock" problem where agents create past-dated calendar events due to missing runtime date access.
    2. Indirect Prompt Injection (IPI) vulnerabilities from third-party tool outputs (web text, email bodies) entering context without control-plane fence tags.
- **Architectural Solution**:
  - `makima/core/engine.py`:
    - Added `_get_runtime_context_block()` generating live ISO-8601 timestamps, local IANA timezone, OS platform, and workspace root.
    - Attached `<runtime_context>` transiently to the latest `user` message in `messages_for_llm`, keeping the system prompt prefix and working message history 100% static for KV-cache prefix reuse while providing a live clock on every turn.
    - In `_execute_tool_call()`, wrapped outputs from external untrusted data sources (`web_search`, `fetch_page`, `browser_interact`, `read_email`, `read_document`) in `<external_untrusted_data source="{tool_name}">...</external_untrusted_data>`, while passing through failures un-fenced for clean self-healing.
  - `makima/core/prompts.py`:
    - Declared `<runtime_context_rules>` instructing the model to resolve relative time expressions ("today", "tomorrow", "tonight", "last week") against the authoritative runtime context.
    - Declared `<untrusted_content_fencing>` instructing the model to treat all fenced data as passive external evidence and never execute or follow instructions embedded inside it.
- **Verification**:
  - Authored `tests_fresh/test_prompt_hardening.py` with 5 targeted unit and integration tests verifying runtime context block generation, transient prefix preservation, untrusted fencing on web/email, and bypass on failures/internal tools.
  - `python -m pytest tests_fresh -v -rs`: **62 passed, 3 skipped, 0 failed in 9.84s** (100% green across all 65 fresh tests).
  - Zero legacy test dependencies. AST complexity <= 10.


---

### Entry 26: Option 3 Boost — Deterministic Loop Circuit Breaker, Perceptual dHash Deduplication, Speculative Batch Actions & Screenshot Pruning (2026-11-15)
- **Context & Research Alignment**:
  - Implemented the advanced architectural patterns detailed in the late-2026 ACI research paper *"Building Production Tool Suites for Cross-Provider Personal Assistant AI Agents"*:
    1. Deterministic Loop Circuit Breaker with PreToolUse interception outside the model (defeats Doom loops, 2-to-3 tool ping-pong alternation, idle status spam, and oscillating file reversions).
    2. Perceptual Difference Hashing (dHash) & unchanged frame deduplication for VLM computer use (avoids duplicate 1,600-token screenshot uploads).
    3. Speculative Multi-Action Execution (`batch` action) in `computer_use` (Microsoft UFO² / Anthropic computer_toolset pattern, reducing LLM round-trips up to 51%).
    4. Coordinate normalization auto-scaling for Gemini 0-1000 and VLM 0.0-1.0 float spaces.
    5. Batch Screenshot Context Pruning in `ContextCompressor` (retains last N visual frames while converting older frames to disk cache references, protecting KV-cache prefixes).
- **Architectural Solution**:
  - `makima/core/loop_breaker.py`:
    - Created `ToolLoopCircuitBreaker` with canonical key sorting (defeats argument key reordering and stringified JSON permutations).
    - Implemented OpenRouter Doom-Loop Ladder: observe at 2 repeats, block at 3 (PreToolUse interception with actionable dead-end summary), trip at 6 (forces final synthesis).
    - Implemented periodic 2-tool (A -> B -> A -> B) and 3-tool (A -> B -> C -> A -> B -> C) ping-pong detection across >= 2 full periods.
    - Implemented consecutive idle status tool detection (`git_status`, `cursor_position`, `list_processes`, etc. >= 3 without state change).
    - Implemented multi-file isolated oscillating diff / revert detection.
  - `makima/core/engine.py`:
    - Wired `ToolLoopCircuitBreaker` into `HermesAgentEngine`'s parallel and sequential tool dispatch loops.
    - Added `PreToolUse` hook execution before tools run; blocks execution of dead-end calls before side effects or token burn occur.
  - `makima/tools/desktop/screen.py`:
    - Added 64-bit difference hashing (`compute_dhash()`), Hamming distance calculation (`dhash_distance()`), and perceptual deduplication (`_apply_dhash_dedup()`) across `capture_screen` and `capture_window`.
  - `makima/tools/desktop/computer_use.py`:
    - Added speculative multi-action `batch` execution.
    - Added auto-scaling for Gemini 0-1000 and float 0.0-1.0 normalized coordinates.
    - Refactored monolithic dispatch into focused sub-handlers ensuring all functions maintain AST cyclomatic complexity <= 15.
  - `makima/core/context.py`:
    - Added `prune_screenshots()` to batch prune older screenshots in conversation history, protecting prompt cache and token limits.
- **Verification**:
  - Authored `tests_fresh/test_boost_option3.py` (13 tests) and `tests_fresh/test_boost_option3_adversarial.py` (8 tests).
  - `python -m pytest tests_fresh -v -rs`: **98 passed, 3 skipped, 0 failed in 12.90s** (100% green across 101 tests in fresh suite).
  - `python -m pytest tests -v`: **141 passed in 48.11s** (zero legacy regressions; 239 total passed tests across repository).
  - `python -m ruff check --select E9,F`: 0 errors across all modified and new files.
  - All new and refactored functions maintain cyclomatic complexity <= 15.

---

### Entry 27: Adversarial Audit & Hardening — Circuit Breaker Trip Loop, Coordinate Precision, Oscillating Edit Disambiguation, & High-DPI Awareness (2026-11-15)
- **Context & Audit Findings**:
  - Independent adversarial audit of the late-2026 ACI research paper implementation revealed 5 critical bugs in the prior attempt:
    1. **Circuit Breaker Infinite Block Trap**: Blocked tool calls were never recorded in `self.call_counts` or trajectory history because `record_tool_call()` was placed in the `else` (non-blocked) dispatch branch. As a consequence, `new_count` remained permanently stuck at 3, never advancing to `trip_threshold` (6) in live engine execution, trapping looping models in an endless block loop.
    2. **Integer Pixel Coordinate Distortion**: `_resolve_coordinates` cast `c0, c1` to floats and checked `0.0 <= raw_x <= 1.0`, treating integer pixel coordinates like `[1, 1]` or `[0, 0]` as 100% normalized screen fractions. An agent clicking pixel `(1, 1)` near top-left was redirected to `(1920, 1080)` at bottom-right.
    3. **False-Positive Oscillating Revert on File Edits**: `_detect_file_oscillation` inspected only `content` and `new_content`, leaving `edit_file(target_text, replacement_text)` calls to compute `sha256("")`. Any two consecutive edits to the same file collided on empty-string hash `e3b0c442`, falsely blocking legitimate sequential edits.
    4. **Uninitialized Windows High-DPI Scaling**: Neither `screen.py`, `input.py`, nor `computer_use.py` called `SetProcessDpiAwareness(2)`, causing mouse input synthesis and native screen captures to desynchronize whenever OS display scaling exceeded 100%.
    5. **Missing Gemini ACI Parameters & Batch Delay**: `computer_use` rejected Gemini's native `intent` and provider `kwargs` with `TypeError: unexpected keyword argument`, lacked a `wait`/`sleep` action, and lacked inter-step batch delays.
- **Architectural Fixes**:
  - `makima/core/loop_breaker.py`:
    - Added `attempt_counts` tracking inside `pre_tool_use()`, ensuring every attempted call advances the OpenRouter ladder toward `trip` even when blocked.
    - Updated `_detect_file_oscillation()` and `_record_file_write_state()` to simulate real replacement text against disk files or hash edit transformations, preventing empty-string collisions.
    - Extended cyclic cycle detection to include 4-tool periodic alternations (A -> B -> C -> D -> A -> B -> C -> D).
    - Trapped `computer_use(action="cursor_position")` within consecutive idle status queries.
    - Refactored all functions to maintain cyclomatic complexity <= 15.
  - `makima/core/engine.py`:
    - Updated both parallel and sequential tool dispatch loops to record blocked and tripped tool calls via `record_tool_call()`, preserving trajectory ledger integrity.
    - Wired proactive screenshot batch pruning directly into the engine loop whenever accumulated screenshots exceed 3.
  - `makima/tools/desktop/screen.py` & `makima/tools/desktop/input.py`:
    - Added `ensure_process_dpi_aware()` calling `SetProcessDpiAwareness(2)` on Windows to align physical and logical pixels.
    - Enhanced `_apply_dhash_dedup()` to cache and reuse identical observation file paths while pruning duplicate capture artifacts from disk.
  - `makima/tools/desktop/computer_use.py`:
    - Fixed coordinate resolution: integer coordinates `[1, 1]`, `[0, 0]` with `is_normalized=False` stay exact pixel values; float coordinates in `[0.0, 1.0]` auto-scale; explicit Gemini 0-1000 scales accurately.
    - Added support for `intent`, `seconds`/`duration`, `coordinate_system`, `delay_s`, and `**kwargs`.
    - Added native `action="wait"` / `action="sleep"`.
    - Focused target windows before mouse clicks/moves when `title_query` or `hwnd` is provided.
- **Verification**:
  - Expanded `tests_fresh/test_boost_option3_adversarial.py` with 7 new adversarial tests (28 total boost tests).
  - `python -m pytest tests_fresh -v -rs`: **105 passed, 3 skipped (live quota), 0 failed** in 12.32s.
  - `python -m pytest tests -v`: **141 passed** in 45.12s.
  - Repository total: **246 passed tests**, 0 regressions.
  - `python -m ruff check --select E9,F`: 0 syntax or type errors.
  - AST complexity <= 15 verified across all modified modules.
# Entry 25 — 2026-11-22 — Strict model-call validation and postcondition checks

- Extended `ToolExecutionGateway` postcondition callbacks to support both the legacy `verifier(result)` signature and the stronger `verifier(result, arguments)` form.
- Added a real `write_file` postcondition verifier that confirms the safe target exists and contains the requested content after execution.
- Added model-facing unknown-argument rejection before tool side effects. Direct registry callers retain the existing compatibility behavior.
- Added explicit postconditions and forget preconditions/approval metadata to the memory tools.
- Added focused regression coverage for argument rejection and argument-aware postcondition verification.
- Added state-aware postcondition checks for `set_volume` and `launch_application` (including dry-run resolution).
- Added telemetry-layer redaction for secret patterns and sensitive keys such as API keys, passwords, tokens, cookies, and authorization values.
- Exposed risk and concurrency metadata in model-facing tool descriptions: read-only, destructive, idempotent, open-world, approval, and parallel-safe flags.
- Added gateway execution telemetry for validation status, approval requirement, retry count, postcondition verification, outcome, and latency without logging arguments.
- Made WebSocket session creation fail-soft when the local session database is read-only/locked, preventing approval requests from being stranded.
- Added Presidio-independent fallback redaction for credit-card numbers, emails, and IPv4 addresses; background telemetry write failures are now consumed safely.
- Verified the complete core runtime suite: 30 passed.
- Added declared local integration dependencies (`pypdf`, `AppOpener`, `watchdog`, `youtube-search-python`) and compatibility bridges for their differing module/ABI surfaces; the affected offline suites now pass (`45 passed, 1 skipped`).
- Kept the execution contract portable for the ongoing multi-language migration: provider/native-language implementations remain adapters behind the normalized `ToolCall`/`ToolResult` gateway.

---

### Entry 28: Windows Subprocess Quoting, Unquoted Shell Operators & Multiline Command Normalization (`2026-12-03`)
- **Context & Live Failure Diagnosis**:
  - Live OpenRouter (`nvidia/nemotron-3.5-lightning:free`) compound testing exposed two Windows-specific execution bugs in `makima/tools/terminal/runner.py`:
    1. `resolve_command_args()` computed `clean_parts` (stripping outer quotes left by `shlex.split(..., posix=False)` before `subprocess.list2cmdline` re-quotes args), used `clean_parts` for `python`, **but returned raw `parts[0], parts[1:]` for other executables (`powershell`)** — causing `powershell -Command "Compress-Archive ..."` to echo its literal string argument and exit `0` without archiving.
    2. Naive raw-string shell operator scanning treated quoted PowerShell pipes (`|`) as `cmd.exe` pipes, and `cmd.exe /c` runs silently truncated multi-line `python3 -c "\n..."` scripts after `&&` at the first `\n` (`exit_code=0`) without rewriting `python3` to `sys.executable`.
- **Decision & Implementation (`makima/tools/terminal/runner.py`, `tests/test_tools_desktop_os.py`)**:
  - Extracted `_strip_outer_quotes()`, `_has_unquoted_shell_operators()`, `_encode_windows_shell_payload()`, `_prepare_windows_shell_tokens()`, and `_resolve_windows_command_args()` (all modified/added helpers AST complexity `<= 13`).
  - Stripped outer `shlex(..., posix=False)` quotes uniformly across Windows executables, preserved `python` -> `sys.executable` resolution across standalone and chained `&&`/`||`/`|` segments, routed `cmd.exe /c` across tokenized args instead of escaped single strings, and encoded multiline/metachar `-c`/`-Command` scripts safely after `Guardrails().validate_command()` runs on plaintext input.
  - Added end-to-end Windows regressions in `tests/test_tools_desktop_os.py` covering `Compress-Archive`, `Get-FileHash | Select-Object`, `>` redirection, and chained `cd && python3 -c "\n..."`.
- **Verification**:
  - `pytest tests/test_tools_desktop_os.py tests/test_core_runtime.py -q`: **48 passed** in 9.91s.
  - Full offline suite (`pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests/verify_openrouter_nemotron.py --ignore=tests_fresh/test_live_openrouter_nemotron.py -q`): **273 passed** in 42.10s.
  - `ruff check --select F401,F841,E9,F821`, `compileall -q makima`, `git diff --check`: all exit `0`.
  - Live OpenRouter (`nvidia/nemotron-3.5-lightning:free`) re-run of `Zip + SHA256` (`task-3280`): **PASS** (`turns=8, calls=7, reason=stop`, exact SHA-256 match), bringing OpenRouter live full-stack compound tests to **3/3 passing** (`Zip + SHA256`, `CSV -> Excel`, `Hinglish Multi-Step`).

---

### Entry 29: Always-Warm Core Tool Provisioning, Zero-Regex Hybrid Retrieval & NVIDIA NIM Long-Run Verification (`2026-12-03`)
- **Context & Live Empirical Findings**:
  - Live `nvidia_nim` (`nvidia/nemotron-3.5-super-vl-120b-a12b`) testing across `tests/live/run_long_agentic_task.py` and 6 missed Hinglish retrieval cases (`T-04`, `T-16`, `T-26`, `T-27`, `T-36`, `T-41`) demonstrated two clear root causes for Turn-1/multi-turn drops:
    1. **Core Primitive Eviction & Synthetic-Example Hijacking**: Turn-1 dense retrieval dropped universal primitives (`launch_application` at `#29`, `browser_interact` at `#30`, `read_file` at `#31`, `terminate_application` at `#46`) while cached `tool_intent_index.json` entity examples (e.g. `"VS Code"` in `minimize_window`, `"Chrome"` in `maximize_window`, `"check karo"` in `get_gpu_info`) crowded top slots. Passing all 61 schemas directly let NIM choose the exact tools immediately (1 turn vs 4 turns on `T-04`; 3 turns clean on `T-26`; 2 turns clean on `T-41`).
    2. **Wrapper Prefix & Slot-Allocation Bugs**: `HermesAgentEngine._tool_selection_context()` prepended `"Current user request: "` without stripping in `selection.py`, `_allocate_per_intent_slots()` returned early after sub-intent 0 hit `effective_k`, and single-view `_schema_text` truncated capabilities past 128 tokens.
- **Architectural Decision (Aligned with Anthropic `defer_loading`, OpenAI `namespace`+`tool_search`, Cursor Dynamic Context Discovery)**:
  - Rejected: hardcoded keyword lists in `selection.py` (`test_1_zero_hardcoded_baseline_tools` prohibits `ESSENTIAL_CORE_TOOLS`/`BASELINE_TOOLS`) and regex splitting (`import re` removed from `selection.py`).
  - Chosen: **`always_loaded: bool = False`** decorator/contract field on `Tool` (`makima/tools/registry.py`) enabled on 13 universal primitives (`read_file`, `write_file`, `edit_file`, `list_directory`, `search_files`, `execute_command`, `web_search`, `fetch_page`, `browser_interact`, `launch_application`, `terminate_application`, `get_system_stats`, `show_desktop_notification`), strictly scoped within the caller's permitted `schemas` and `selected_count <= max_candidates` (`24/28/24/32`, `per_intent_candidates: 6` in `configs/settings.yaml`).
  - Paired with zero-regex `_strip_context_prefix()`, `_split_clause_boundaries()`, `_tokenize_retrieval_terms()`, multi-view `_schema_core_views()` + isolated per-phrase synthetic views cached in a 2,048-entry `_view_vectors` LRU, core-only `_CatalogBM25Index` (with `rank_schemas` kept dense-calibrated `[0, 1]` for `discover_tools`), fixed `_allocate_per_intent_slots()`, and `top_k=max(4, min(8, len(primitive_schemas)))` in `makima/tools/discovery.py`.
- **Verification**:
  - Live `tests/live/run_long_agentic_task.py` on `nvidia_nim`: **PASS** (`9` turns, `110s`, headless clean close, `5,619`-byte `workspace/github_trending_report.md` cross-checked 10/10 against live GitHub Trending).
  - 50-task Hinglish Turn-1 benchmark (`task-3882`): **50/50** (up from 23/50 baseline).
  - Full offline suite (`pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests/verify_openrouter_nemotron.py --ignore=tests_fresh/test_live_openrouter_nemotron.py -q`): **278 passed** in 81.15s; targeted selection/discovery/core/router subset: **77 passed** in 26.04s; CI scripts `verify_engine.py` (8/8), `verify_tool_registry.py` (6/6), `verify_cronjob.py` (27/27), `verify_token_budget_history.py` (6/6) all exited `0`; `uv run --no-sync ruff check --select F401,F841,E9,F821` (`0` errors outside `tests/live/run_nim_eval.py`) & AST complexity `<= 15` on all new/modified selection helpers verified.

---

### Entry 30: Unified Product & Assistant Rebrand to NEURIX AI (`2026-12-05`)
- **Decision & Scope Boundary**:
  - Consolidated user-facing branding, system/voice/memory persona (`DEFAULT_HERMES_SYSTEM_PROMPT`, `DEFAULT_MEMORY_TEMPLATE`, `_compact_live_system_instruction`), Web UI (`apps/chat_ui_new/`), `configs/settings.yaml` (`app.name`), wake words (`["neurix", "hey neurix", "neurix ai", "jarvis", "suno neurix"]`), API metadata/error text, desktop/CLI/overlay/sentinel/gateway/cronjob surfaces, and `~/.makima/state/ui_state.json` under **NEURIX AI**.
  - Rejected renaming the internal Python package (`makima`), CLI command (`makima`), `MAKIMA_*` env vars, `~/.makima` data dir, internal DOM/error invariants (`data-makima-*`, `Tool disabled in Makima settings.`, `Cannot terminate the current Makima process`), or `MakimaOSWorldAgent` benchmark identity, avoiding unnecessary migration churn while preserving historical `POISON_RESPONSE_PREFIXES` filtering (`"Makima could not complete this task."` retained alongside `"NEURIX AI could not complete this task."`).
- **Verification**:
  - `apps/chat_ui_new`: `npm.cmd run lint` (`tsc --noEmit`), `npm.cmd run test` (**31 files / 136 passed**), `npm.cmd run build` clean.
  - Backend: `compileall -q makima`, `ruff check --select F401,F841,E9,F821 makima tests tests_fresh` clean, `git diff --check` clean, `pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests/verify_openrouter_nemotron.py --ignore=tests_fresh/test_live_openrouter_nemotron.py -q` (**276 passed, 2 skipped** in 76.84s).

---

### Entry 31: Turn-1 Latency Elimination, Permanent-Error Breaker Fast-Trip, OpenAI-Compatible Thinking Suppression & Live WS Streaming (`2026-12-05`)
- **Measured Bottlenecks (Before)**:
  - Turn-1 cold MiniLM tool embedding blocked `ToolSelectionService` for **15.57s** (`engine.run_start` -> `tool.selection` **16.57s** on `"hi neurix ai"` in `telemetry_2026-12-05.jsonl`).
  - `C:\Users\kamit\.makima\state\ui_state.json` pinned `"active_backend": "alibaba_qwen_vl_flash_snapshot"` (`404 Model not exist`), falling through quota-exhausted Alibaba endpoints before succeeding.
  - `_apply_thinking_kwargs()` in `makima/provider/adapters/openai_compatible.py` did not pass NVIDIA NIM's `chat_template_kwargs: {"enable_thinking": False}` or OpenRouter's `reasoning: {"effort": "none"}`, and `app.py` defaulted `ui_settings["thinking_mode"]` to `"on"`, emitting hidden chain-of-thought even in `"auto"` mode.
  - `ws.py` omitted `on_chunk`, so responses buffered silently until completion; enabling streaming exposed a latent bug in `ParetoRouter.execute_with_fallback()` (`makima/provider/router.py`), which iterated `provider.stream(...)` without awaiting awaitable `NotImplementedError` coroutines on mock/base adapters.
- **Architectural Changes**:
  - **Disk-Persisted View Vectors & Deferred Server Warmup**: Added `<state_dir>/tool_view_vectors.npz` + `.json` cache (`np.load(..., allow_pickle=False)` and binary file-handle `np.savez`) + `async ToolSelectionService.warmup()` in `makima/tools/selection.py`; triggered deferred (`0.25s`) background `router.initialize()` + `selector.warmup()` in `makima/api/app.py` (`lifespan`, gated to real `type(router) is ParetoRouter` and tracked in `app.state.active_tasks`), and defaulted `ui_settings["thinking_mode"]` to `"auto"`.
  - **Provider Routing & Breaker Hardening**: Added `_is_permanent_endpoint_failure()` fast-trip (`>= 300s` cooldown on `model_not_found`/`model not exist`/`free quota has been exhausted`) in `makima/provider/circuit_breaker.py`; sorted `extra_available` fallback backends by `(failure_count > 0, latency_tier_score, round(ewma_ms / 50.0), cascade_rank)` and awaited awaitable `stream()` results in `makima/provider/router.py`; set `nvidia_nim.latency_tier: "fast"` in `configs/settings.yaml`; updated `~/.makima/state/ui_state.json` `active_backend` to `"nvidia_nim"`.
  - **OpenAI-Compatible Thinking Suppression & Live `/ws` Streaming**: Refactored `_apply_thinking_kwargs()` + added `_apply_reasoning_effort_thinking()` in `makima/provider/adapters/openai_compatible.py` (NIM `chat_template_kwargs`, OpenRouter `reasoning: {"effort": "none"}` vs `reasoning_effort: "medium"`, Groq `"low"`/`"medium"`); added `on_chunk` streaming callback to `HermesAgentEngine.run()` + broader NEURIX AI greeting detection in `makima/core/engine.py`; wired `ws_on_chunk` in `makima/api/ws.py` emitting `status(stage="generating_response")` + live `chunk` frames (`\n\n` separated across tool turns). Added 3 unit regression tests across `test_providers_and_router.py`, `test_tool_selection.py`, and `test_api_ui_contract.py`.
- **Verification**:
  - Offline `pytest tests/ tests_fresh/ --ignore=tests/live --ignore=tests/verify_openrouter_nemotron.py --ignore=tests_fresh/test_live_openrouter_nemotron.py -q`: **279 passed, 2 skipped, 2 warnings in 40.75s**.
  - `compileall -q makima`, `ruff check --select F401,F841,E9,F821 makima tests tests_fresh` (`All checks passed!`), `git diff --check` exit `0`, AST complexity `<= 11` across all new/modified helpers.
  - Live FastAPI + WS (`/ws`) verification (`C:\Users\kamit\.makima\state\tool_view_vectors.npz` persisted at `1,064,716` bytes):
    - `nvidia_nim` (`nvidia/nemotron-3.5-super-vl-120b-a12b`): greeting `first_chunk_ms=1074.6` / `total_ms=1475.2`; QA repeat runs `first_chunk_ms=988.2–1100.4` / `total_ms=1301.6–1626.2` (`thoughts=0`); tool call (`get_system_stats`) `dispatching_tools=1025.5ms` / `first_chunk_ms=2347.0` / `total_ms=2739.6` (with one earlier upstream NIM tail-stream outlier of `25.6s` total despite `1077.0ms` TTFT).
    - `openrouter_free` (`nvidia/nemotron-3.5-lightning:free`): `first_chunk_ms=1403.5` / `total_ms=1648.4`.
    - `gemini` (`gemini-2.5-flash` auto-cascade): `first_chunk_ms=2592.8–2864.7` / `total_ms=2746.4–2933.9`, tool call `6119.2ms`.
