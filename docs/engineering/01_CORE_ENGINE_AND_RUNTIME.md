# 01 — Configuration, Runtime Wiring, Core Engine & Guardrails

This document details how Makima boots, loads configuration, builds the execution graph, manages the LLM agent loop, compresses long contexts, enforces security/DLP guardrails, and logs structured telemetry.

---

## 1. Configuration Hierarchy (`makima/config.py` & `configs/settings.yaml`)

Makima uses **Pydantic Settings (`MakimaSettings(BaseSettings)`)** backed by YAML defaults and layered environment variable overrides.

### Precedence Order
1. Built-in field defaults in `makima/config.py`.
2. YAML file resolved via `MAKIMA_CONFIG_PATH` or default `configs/settings.yaml`.
3. Environment variables with prefix `MAKIMA_` and nested delimiter `__` (e.g., `MAKIMA_VOICE__MODEL`).
4. Explicit per-backend `api_key_env` lookups (with comma-separated multi-key rotation support and `GOOGLE_API_KEY` fallback when `GEMINI_API_KEY` is unset).

### Key Settings Sections (`MakimaSettings`)
- **`app`**: Application metadata, `data_dir` (defaults to `~/.makima`, exposed via `data_dir_path`), `sqlite_db_path` (history DB), `timezone`.
- **`providers`**:
  - `backends`: Dictionary of named `BackendConfig` objects (`adapter`, `model`, `base_url`, `api_key_env`, `context_window`, `latency_tier`, cache config, thinking options). `configs/settings.yaml` defines **27 backends**: 21 Alibaba DashScope Qwen/coder/vision variants + `gemini`, `gemini_live`, `nvidia_nim`, `groq`, `ollama`, `openrouter_free`.
  - `cascades`: **7 named task cascades** mapping task profiles (such as `fast_chat`, `deep_reasoning`, `osworld`, etc.) to ordered preference lists of backend names.
- **`gateway`**: Host/port (`127.0.0.1:8080` / config port), `security` (`allow_all_users`, `allowlist_user_ids`, `pairing_code_enabled`), and `platforms` (`telegram`, `discord`, `whatsapp`, `email`).
- **`memory`**: Paths/options for bounded core memory, episodic history, sleep-time consolidation, and optional `vector_search` (`embedding_model`, `dimension`).
- **`skills`**: `skills_dir` (`skills_dir_path`) and extra search paths.
- **`tools`**: Global tool runtime switches + `ToolSelectionConfig` (embedding retrieval thresholds, max candidates).
- **`voice`**: Audio/Live configuration (`model` defaults to `"gemini-2.0-flash-exp"` in Python code vs `"gemini-3.8-live"` in `configs/settings.yaml`; resolved dynamically with env priority in `voice/gemini_live.py`).

### Thread Safety & Helpers
- `get_settings(force_reload=False)` uses a thread-safe singleton lock.
- `resolve_path(path)` expands `~` and normalizes OS paths dynamically so zero hardcoded drive paths exist in code.
- `resolve_brain_url(override=None)` resolves the local HTTP endpoint (`http://127.0.0.1:<port>`) dynamically for Sentinel daemons and the Overlay HUD.

---

## 2. Runtime Assembly & Launchers

### 2.1 `makima/runtime.py`
Central composition root used identically by the CLI, FastAPI server, and messaging adapters:
- **`build_registry()`**: Constructs `ToolRegistry` and triggers auto-discovery across `makima.tools`.
- **`build_engine(settings=None, registry=None) -> HermesAgentEngine`**: Wires `ParetoRouter`, `CoreMemoryStore`, `EpisodicMemory`, optional `VectorSearchEngine`, hybrid memory tools, `SleepTimeConsolidator`, `SkillsLoader`, `Guardrails`, and `ContextCompressor`. `StateMemory` remains as an engine fallback/compatibility service.
- **`load_session_messages(engine, session_id, limit=None, max_tokens=None, current_prompt=None, active_task="fast_chat", preferred_backend=None, tool_schemas=None)`**: Flushes any pending `EpisodicMemory` writes via `engine.flush_session_persistence(timeout=10.0)`, then queries `EpisodicMemory.get_recent_messages()` bounded by the active backend's dynamic token budget.
- **`merge_session_store_missing_turns()` & `rehydrate_combined_session_history()`**: Unified rehydration pipeline (shared by WebSocket `/ws` and REST `POST /api/chat`) combining rich `EpisodicMemory` traces with synchronous `SessionStore` history, folding `[System Telemetry: ...]` onto `assistant` turns (no orphan `role="system"` turns for Gemini), excluding in-flight `user_message_id` cleanly, preserving tool-only & cancelled `SessionStore` `tool_trace[:12]` metadata before `strip_empty` checks, and retaining user context on poisoned turns via `POISON_RECOVERY_PLACEHOLDER` (`filter_poisoned_history()`, canonical in `makima/core/context.py` and re-exported in `makima/runtime.py`, instead of dropping user messages or merging adjacent bare user turns). WebSocket `/ws`, REST `/api/chat`, and CLI only set `history_preloaded=True` when history was actually loaded (or an explicit `messages` list was passed), allowing `HermesAgentEngine.run()`'s `EpisodicMemory` fallback to recover safely when rehydration returns empty or raises.
- **`build_plugin_manager(settings=None)`**: Resolves `_resolve_plugins_dir()` (`~/.makima/plugins`) and instantiates `PluginManager`.

### 2.2 CLI (`makima/cli/main.py`)
Implements `argparse` entrypoints under the installed `makima` script (`pyproject.toml` -> `makima.cli.main:cli_main`):
- **`makima chat`**: Rich interactive REPL with slash-style colon commands (`:quit`, `:clear`, `:backend`, `:tools`, `:status`, `:reset`, `:help`). Supports persistent cross-run conversation history via `--session <id>` (`-s`) and `--continue` (`-c`), preloading `EpisodicMemory` turns before execution and awaiting `engine.flush_session_persistence()` before `asyncio.run()` exit. Wraps tool execution in `ToolExecutionGateway(..., approval_policy="fail_closed")` backed by an interactive CLI approval callback for destructive operations.
- **`makima tools list`**: Renders registered tools, categories, and risk/approval status.
- **`makima gateway run`**: Starts `GatewayDaemon` along with configured platform adapters and Sentinel daemons.
- **`makima status`**: Prints provider health, circuit breaker states, and hardware telemetry.
- **`makima overlay`**: Invokes `makima.overlay.main`.
- **`makima desktop`**: Invokes `makima.desktop.launcher:run_desktop`.

### 2.3 Native Desktop Host (`makima/desktop/launcher.py`)
`run_desktop()` starts Makima as a standalone desktop application cleanly tied to process lifetime:
1. Spawns `uvicorn makima.api.app:create_app --factory` as a child subprocess.
2. Attaches a **Win32 Job Object** (`_assign_process_to_kill_on_close_job` with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) so the FastAPI backend is guaranteed to die if the launcher closes or crashes.
3. Opens the frontend UI using a 3-tier window fallback chain:
   - **PyWebView** native window ->
   - **Edge / Chrome `--app=<url>`** with an isolated temporary browser profile + foreground focus helper thread ->
   - **Default `webbrowser.open()`**.

---

## 3. Core Execution Loop (`makima/core/engine.py`)

`HermesAgentEngine` executes multi-turn ReAct tool-calling conversations while keeping KV-cache prefixes maximally reusable and enforcing safety, loop breaking, and memory persistence.

```mermaid
flowchart TD
    Start["engine.run(prompt, messages, ...)"] --> Prep["1. Resolve model/context limit<br/>2. Load & merge budgeted history<br/>3. Inject bounded CoreMemoryStore blocks + matching Skills<br/>(StateMemory is fallback only)"]
    Prep --> Schema["Prepare deduplicated sorted tool schemas<br/>& ToolExecutionGateway allowlist"]
    Schema --> TurnLoop{"Turn <= max_turns?"}
    TurnLoop -->|Yes| Compress["Pre-dispatch ContextCompressor<br/>(>85% context threshold -> summarize middle)"]
    Compress --> Transient["Attach transient &lt;runtime_context&gt;, &lt;available_tool_directory&gt;, + &lt;active_browser_state&gt;<br/>to shallow copy (system prefix stays immutable)"]
    Transient --> LLM["ParetoRouter.execute_with_fallback(...)<br/>(temp=0.0 clamped when tools active;<br/>max_tokens >= 4096 if reasoning active)"]
    LLM --> HasTools{"Tool calls<br/>returned?"}
    HasTools -->|No| Done["Sanitize greeting/unicode<br/>Return EngineResult"]
    HasTools -->|Yes| LoopCheck["3-Mode Loop Detector<br/>(consecutive batches >=3, count >=3, A->B->A->B)"]
    LoopCheck -->|Tripped| BreakHint["Inject loop-break guidance / fallback schemas<br/>next turn (`pending_tool_schemas_next_turn`)"]
    LoopCheck -->|OK| Partition["Split calls: parallel_safe vs mutating"]
    Partition --> Exec["Parallel asyncio.Semaphore(N) for safe calls<br/>Sequential execution for mutating/UI calls"]
    Exec --> Fence["Wrap untrusted external tool results in<br/>&lt;external_untrusted_data&gt; + Guardrails redaction + 68%/32% cap"]
    Fence --> TurnLoop
    TurnLoop -->|No (max_turns hit)| ForceSynth["Final force_synthesis pass (tools disabled)"]
    ForceSynth --> Persist["Strong-ref background persistence:<br/>EpisodicMemory raw turns + idle consolidation worker"]
```

### Key Architectural Invariants in `HermesAgentEngine`
1. **Static KV-Cache Prefix Preservation & Custom Instruction Composition**:
   - `HermesAgentEngine._compose_system_prompt()` preserves `DEFAULT_SYSTEM_PROMPT` at Byte 0 and appends user-provided custom instructions inside `<user_custom_instructions>...</user_custom_instructions>` (before `---\n\n<core_memory>` / `<skills>`) unless `replace_system_prompt=True` is explicitly set (used by isolated harnesses such as `MakimaOSWorldAgent`).
   - Time-varying state (`<runtime_context>` via `_get_runtime_context_block()`), `<active_browser_state>`, and (whenever semantic selection narrows the catalog while `discover_tools` is exposed) the compact auto-generated `<available_tool_directory>` are attached **transiently** to shallow message copies via `_attach_transient_turn_suffixes()`—never persisted into conversation history.
2. **Bounded Core Memory & On-Demand Recall**:
   - When configured, `CoreMemoryStore.format_prompt_injection()` supplies the bounded `<core_memory>` prefix. `StateMemory` is a compatibility fallback only. Historical facts and chats are retrieved through `search_memory`; vector chunks are not automatically injected on every turn.
   - Matching `SkillsLoader` context remains task-specific. Vector retrieval happens on explicit memory search or background consolidation, not as unconditional prompt enrichment.
3. **Model-Aware Context Budgeting, Safe Fallback & Synchronous Persistence**:
   - `_resolve_model_and_context_limit()` (default `active_task="fast_chat"`, with direct `router._providers` lookup for `preferred_backend` even outside the `fast_chat` cascade) + `_calculate_history_token_budget()` dynamically compute available history capacity from the active backend's configured `context_limit` (1M `gemini`, 131K `nvidia_nim`, 128K `groq`, 64K `openrouter_free`), including Turn-1 `ContextCompressor` threshold checks.
   - When `history_preloaded` is `False` and `messages` is empty, `HermesAgentEngine.run()` loads budgeted turns from `EpisodicMemory` and filters poisoned assistant stubs via `filter_poisoned_history()` so fallback callers (including messaging gateways and failed rehydration paths) never re-inject raw failure/cancellation stubs.
   - `HermesAgentEngine.run()` persists completed, synthesized, and `max_turns`-cutoff turns inline via `await self._persist_turns_now(..., timeout=10.0)` before returning (eliminating background SQLite write/read races on immediate follow-up messages), while retaining per-session task tracking in `_persist_tasks_by_session` (`_schedule_persist_turns()` / `flush_session_persistence(..., timeout=10.0)`) and persisting `reasoning_content` + `thought_parts` so Gemini `thought_signature`s survive reloads cleanly.
4. **Tool Security, Discovery Hydration & Result Normalization**:
   - `_strip_spoofed_tool_traces()` prevents prompt-injected fake tool execution logs in user input.
   - `_resolve_allowed_tool_name()` canonicalizes tool aliases and restricts execution strictly to tools exposed in the current turn's active schema set (`allowed_tool_names`).
   - When `discover_tools` is present in the catalog, `_ensure_discover_meta_tool()` keeps it exposed alongside the selected shortlist, `set_discovery_scope()` scopes lookups strictly to the caller's enabled catalog, and `_collect_discovered_tool_names()` + `_hydrate_requested_schemas()` persist both explicitly discovered tools (`discovered_tool_names`) and previously exposed turn tools (`exposed_tool_names`) across remaining turns so active schemas are not evicted mid-run. When the model calls a registered catalog tool omitted on the current turn (`hidden_registered_calls`), `_execute_tool_call(..., staged_for_next_turn=True)` preserves `[TOOL_NOT_AVAILABLE: <name>]` / `error_code="TOOL_NOT_AVAILABLE"` while setting `retryable=True` and advising the model to retry on the very next turn once staged.
   - `_execute_tool_call()` routes calls through `ToolExecutionGateway` (or a wrapped executor, e.g., WebSocket emitter), enforces execution timeouts, runs `normalize_tool_result()`, truncates oversized outputs preserving **68% head / 32% tail**, scrubs leaked secrets via `Guardrails`, and wraps outputs from `UNTRUSTED_EXTERNAL_DATA_TOOLS` inside `<external_untrusted_data source="...">` tags to mitigate indirect prompt injection.
   - If a tool fails, `ToolRegistry.find_alternatives()` / conditional `fallback_for` schemas can be queued into `pending_tool_schemas_next_turn`.
5. **Dual Execution Concurrency Model**:
   - Tool calls flagged `parallel_safe=True` run concurrently under an `asyncio.Semaphore` in a single batch; mutating, UI, or stateful calls execute sequentially in order.
6. **Three-Mode Inline Loop Detector**:
   - Detects `consecutive_identical_batches >= 3`, cumulative call `count >= 3`, and 2-step `A -> B -> A -> B` ping-pong oscillation, breaking infinite loops without relying on any removed external module.
7. **Reasoning Budget (`thinking_mode="auto"` default) & Temperature Clamping**:
   - `HermesAgentEngine.run()` defaults `thinking_mode` to `"auto"` (enabling thinking automatically for `deep_reasoning` tasks or explicit reasoning prompts while avoiding unnecessary CoT latency on routine gateway/CLI/chat calls).
   - When tools are active, `temperature` is clamped to `0.0` for deterministic tool arguments.
   - `REASONING_MIN_MAX_TOKENS = 4096` prevents thinking-capable models from truncating before emitting final text or tool JSON.
8. **Asyncio GC Protection & Sleep-Time Work**:
   - Post-turn raw history writes and per-session idle debounce workers are held by `self.create_background_task()` in `self._background_tasks`. Consolidation summarizes eligible turns into bounded blocks, durable facts, and optional vector episode digests. Production wiring disables `ImplicitPreferenceLearner` when `CoreMemoryStore` is active.
9. **Forced Synthesis on `max_turns` & Live Streaming**:
   - Reaching `max_turns` triggers a final tool-less `force_synthesis` call so the user still receives an actionable summary instead of a dead stop. Also runs `_extract_suggestions()` and `_sanitize_degenerate_post_tool_greeting()` (with `is_trivial_greeting()` recognizing `NEURIX AI` greeting variants).
   - `engine.run(..., on_chunk=...)` forwards real-time response deltas from `ParetoRouter.execute_with_fallback()` across both active tool turns and final `force_synthesis` passes.

---

## 4. Context Compression (`makima/core/context.py`)

| Component | Behavior & Parameters |
| :--- | :--- |
| **`TokenCounter`** | Prefers `tiktoken` (`o200k_base` -> `cl100k_base`) and degrades smoothly to character-ratio heuristic if encodings are unavailable. Counts role, content, reasoning fields, and serialized tool calls. |
| **`ContextCompressor`** | Default limit `DEFAULT_MAX_TOKENS = 286_000`, trigger ratio `threshold_ratio = 0.85`, preserves `head_turns = 2`, `tail_turns = 8`, and optional `min_tail_user_turns` (`0` default for unit callers, `4` in `HermesAgentEngine`) with safe fallback if fewer user turns exist in tool-heavy histories. `get_model_context_limit()` covers `gemini`/`flash` (1M), `nvidia_nim`/`nemotron` (131K), `groq`/`gpt-oss`/`llama-3.3` (128K), and `openrouter_free` (64K). |
| **Algorithm** | 1. Checks total tokens against resolved `max_tokens * 0.85`.<br/>2. `_clamp_large_message()` scales down single oversized tool/text payloads proportionally.<br/>3. `_prepare_compression_slices()` slices conversation on **atomic turn boundaries** while respecting `min_tail_user_turns` so tool chains do not starve recent user turns.<br/>4. `compress_async()` uses `router.execute_with_fallback(task="fast_chat")` semantic summarization (`_summarize_middle_with_llm()`) to preserve decisions, paths, and IDs, falling back instantaneously to `_summarize_middle_turns()` on offline/error paths.<br/>5. If still over budget, performs progressive tail shrinking while preserving tool-pair validity. |

---

## 5. Safety Guardrails & DLP (`makima/core/guardrails.py`)

| Guardrail Layer | Mechanism |
| :--- | :--- |
| **Command Destructiveness** | Regex firewall scoped to `COMMAND_EXECUTION_TOOLS` (including namespace-prefixed names via `tool_short`) catches dangerous OS (`rm -rf`, `format`, `del /f /s /q`, `Remove-Item -Recurse -Force`, disk wipe) and SQL (`DROP TABLE`, `TRUNCATE`, un-`WHERE`d `DELETE`) patterns before execution. |
| **Secret Redaction** | Combines `SECRET_REGEX_PATTERNS` (API keys, Bearer tokens, AWS/GitHub/Google/Slack/PEM keys) with **Shannon entropy analysis** (`entropy > 4.3` for tokens `>= 16` chars, filtered by `_is_benign_slug_or_domain()` to minimize false positives on URLs/UUIDs/filenames). Used before returning tool output to LLMs, saving telemetry, and reading clipboards. |
| **PII Masking** | Fast pre-screen checking (`@`, `\d{3,}`) avoids heavy Presidio runs on ordinary prose; falls back to `PII_REGEX_PATTERNS` (credit card, email, IPv4) when Presidio is unavailable. |
| **HTML & Unicode Defense** | `_UntrustedHTMLSanitizer` (`sanitize_untrusted_html()`) discards `<script>`, `<style>`, `noscript`, `template`, `iframe`, `svg`, `object`, `embed`, `head`, `title`, HTML comments, `hidden`/`aria-hidden`/`type="hidden"` nodes, inline hidden styles, and `<style>` class/ID hidden rules; `strip_invisible_text()` removes zero-width, bidi, control, and Unicode tag smuggling characters. |
| **SSRF / URL Policy** | `validate_http_url()` + `normalize_domain_allowlist()` enforce scheme, credential, port, control-character, and `browser.allowed_domains` constraints for `Web` / `Browser` tools. |

---

## 6. Infrastructure Helpers (`http_pool.py`, `telemetry.py`, `prompts.py`)

- **Connection Pooling (`makima/core/http_pool.py`)**:
  - Provides loop-aware async `httpx.AsyncClient(http2=True)` (`get_shared_client()`, `close_shared_client()`) and thread-safe sync `httpx.Client` (`get_shared_sync_client()`, `close_shared_sync_client()`) preventing per-request TCP/TLS handshake churn in hot loops.
- **Structured Telemetry (`makima/core/telemetry.py`)**:
  - Maintains an in-memory ring buffer (`collections.deque(maxlen=500)`), appends daily rotated UTC JSONL logs (`telemetry_YYYY-MM-DD.jsonl`), runs `redact_telemetry_data()` on every event before persistence, and tracks async flushes in `_background_tasks`.
- **System Prompting (`makima/core/prompts.py` & `makima/core/tool_selection_policy.py`)**:
  - `DEFAULT_HERMES_SYSTEM_PROMPT` uses a consolidated cross-provider XML hierarchy (`<identity>`, `<operating_authority_and_boundaries>` defining Tier 1/2/3 authority, explicit preference override, `discover_tools` self-healing fallback, and primitive-composition fallback when no 1:1 tool exists, `<agent_loop_and_context_gathering>` with `Parallel Tool Affordance`, `<runtime_protocol_and_grounding>`, `<memory_governance>`, `<web_verification_and_ecommerce>`, `<media_desktop_and_engineering>` clarifying `execute_command` as the composable primitive for binary/archive/hash/scripted transforms while keeping UTF-8 file tools for direct text edits, `<security_and_temporal_grounding>` housing `<untrusted_content_fencing>` and `<runtime_context_rules>`, few-shot `<calibration_examples>`, and `<output_and_platform_adaptation>` restricting ```` ```suggestions ```` strictly to Local React Chat UI replies), written under the **NEURIX AI** persona and appending `TOOL_SELECTION_GUIDANCE` (including the **Compound Goal Composition** directive) at module load.
