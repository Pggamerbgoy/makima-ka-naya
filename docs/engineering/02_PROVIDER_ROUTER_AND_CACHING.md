# 02 — Provider Abstraction, Pareto Router, Circuit Breaker & Prompt Caching

This document explains how Makima abstracts multiple heterogeneous LLM APIs behind a unified interface, routes requests across cloud/local cascades using health and latency telemetry, prevents cascading quota failures, and maximizes prefix/context cache reuse.

---

## 1. Canonical Provider Contract (`makima/provider/adapters/base.py`)

Every backend adapter implements `BaseProvider` and exchanges provider-neutral Pydantic models:

| Model / Symbol | Purpose | Notable Fields |
| :--- | :--- | :--- |
| **`ToolCall`** | Standardized function call | `id`, `name`, `arguments`, `thought_signature` (captures opaque Gemini encrypted reasoning signatures across turns) |
| **`Message`** | Canonical turn item | `role` (`user`, `assistant`, `system`, `tool`), `content`, `tool_calls`, `tool_call_id`, `name`, `reasoning_content` (OpenAI-compat thinking), `thought_parts` (Gemini thinking parts) |
| **`StreamChunk`** | Incremental token/tool delta | Text deltas, reasoning deltas, partial/completed tool calls, usage stats |
| **`ProviderResponse`** | Normalized completion output | `content`, `tool_calls`, `model`, `finish_reason`, `usage`, `reasoning_content`, `thought_parts`, `latency_ms` |
| **`BaseProvider`** | Adapter base class | `generate()`, `stream()`, `is_available()`, `close()`, bound `CircuitBreaker` & `BackendConfig` |

**Cross-Provider Reasoning Continuity**: Carrying both `reasoning_content` and `thought_parts` / `ToolCall.thought_signature` on `Message` allows tool loops and mid-stream fallback transitions without losing multi-step reasoning state required by Gemini thinking models or DeepSeek/Qwen reasoners.

---

## 2. Circuit Breaker State Machine (`makima/provider/circuit_breaker.py`)

Each configured backend gets its own `CircuitBreaker` instance so a quota exhaustion or API outage on one model isolates cleanly without blocking healthy backends:

```text
   [CLOSED] ──(failures >= max_failures)──► [OPEN]
      ▲                                        │
      │ (probe succeeds)                       │ (cooldown elapsed + -10%..+20% jitter)
      │                                        ▼
   [HALF_OPEN] ◄─────── (single probe slot acquired under loop-bound asyncio.Lock)
```

- **3 States**: `CLOSED` (normal traffic), `OPEN` (fast-fail skip), `HALF_OPEN` (single-probe recovery).
- **Jittered Cooldown**: Applies **-10% to +20%** random jitter to cooldown timers so concurrent requests do not stampede a recovering upstream at the exact same millisecond.
- **Single-Probe Serialization**: Uses a lazy, event-loop-bound `asyncio.Lock` to permit only one concurrent recovery probe while `HALF_OPEN`; remaining callers immediately bypass to the next Pareto candidate.

---

## 3. Pareto Multi-Backend Router (`makima/provider/router.py`)

`ParetoRouter` selects, scores, executes, and fails over across the **27 backends** and **7 task cascades** defined in `configs/settings.yaml` (including `nvidia_nim` for OpenAI-compatible `nvidia/nemotron-3.5-super-vl-120b-a12b`).

### 3.1 Scoring & Ranking Model (`ProviderMetrics` & `ParetoCandidate`)
- **EWMA Latency Tracking**: `ProviderMetrics` updates exponentially weighted latency with smoothing factor **$\alpha = 0.25$**.
- **Failure Penalty**: Failed calls multiply latency impact by **1.5×**, pushing flaky backends down automatically even before tripping their circuit breaker.
- **Deterministic Sort Key**: Candidates are ordered via `ParetoCandidate.sort_key`:
  ```python
  (avail, health_penalty, cascade_rank, round(ewma / 50), failures)
  ```
  Wait-free availability, breaker health, cascade priority, bucketed 50ms EWMA latency tiers, and recent failure counts act lexicographically so fast, healthy cascade primaries win cleanly while keeping latency noise within 50ms buckets from causing constant backend thrashing.

### 3.2 Cloud vs Local & Task Cascade Gating
- **`_backend_allowed_for_task(name, task)`**: Enforces cascade membership so heavy coding/OSWorld models run on `osworld` or `deep_reasoning` cascades while `fast_chat` prioritizes low-latency free/fast backends.
- **Ollama Live Probing (`probe_ollama`)**: Checks local Ollama availability when configured; skips Ollama if unreachable or when cloud routing is preferred unless explicitly targeted (with `strict_local_availability` mode supported for benchmark determinism).

### 3.3 Provider-Specific Tool Schema Adaptation & Mid-Stream Failover
- **`_adapt_tools_for_provider()`**: Branches cleanly between:
  - **Gemini schema rules** (via `ToolRegistry` Gemini format / stripped union/meta fields)
  - **OpenAI Strict mode** vs **OpenAI Standard mode** depending on `provider._supports_strict_tool_schemas()`.
- **Mid-Stream Failover**: During streaming (`execute_with_fallback(..., on_chunk=...)`), if a provider drops mid-stream after emitting partial tokens, `ParetoRouter` performs **prefix continuation failover**—forwarding the partial generated text to the next healthy fallback backend so the turn completes rather than throwing a broken socket error back to the user.
- **Cross-Provider `thought_signature` Fallback Guard (`_history_has_unsigned_tool_calls`)**: When conversation history already contains assistant `tool_calls` lacking `thought_signature` (e.g., from an OpenAI-compatible/OpenRouter turn) and at least one healthy non-Gemini backend remains available, non-preferred `gemini` candidates are skipped on fallback to prevent `400 Function call is missing a thought_signature` errors.

---

## 4. Unified Prompt Caching (`makima/provider/cache.py`)

`UnifiedPromptCacheManager` optimizes both API latency and token quota across providers using a unified `CacheStrategy` enumeration:

| Strategy | Providers / Condition | Mechanism |
| :--- | :--- | :--- |
| **`EXPLICIT_GENAI`** | Native Gemini SDK (`GeminiProvider`) | Creates/reuses server-side Gemini `CachedContent` objects for system prompt + tool definitions (3600s TTL), auto-disabling gracefully if model/account rejects explicit caching. |
| **`EXPLICIT_CACHE_CONTROL`** | OpenRouter / Anthropic-style endpoints | Injects explicit `cache_control` breakpoint annotations via `format_cached_messages()` and `format_cached_tools()`. |
| **`AUTOMATIC_PREFIX`** | DashScope Qwen, Groq, OpenAI-compatible prefix caches | Ensures deterministic prefix bytes via `canonicalize_tool_schemas()` (sorted keys/properties) and `partition_system_prompt()`. |
| **`DISABLED`** | Small/local/ephemeral requests | Skips cache bookkeeping. |

### Supporting Components
- **LRU Registry**: `OrderedDict` LRU (`maxsize=256`) keyed by provider/model/prefix hash.
- **Usage Extraction (`extract_cached_tokens`)**: Normalizes cached-token telemetry across Gemini (`cached_content_token_count`), OpenAI/DashScope (`prompt_tokens_details.cached_tokens`), and Anthropic/OpenRouter headers.
- **`PromptCacheMetrics`**: Aggregates `total_requests`, `cache_hits`, `cache_hit_rate`, `total_prompt_tokens`, `total_cached_tokens`, and `estimated_token_savings_pct`—surfaced live in `/api/status` and UI telemetry dashboards.

---

## 5. Gemini Adapter (`makima/provider/adapters/gemini.py`)

`GeminiProvider` wraps `google.genai` with extensive protocol adaptation:

1. **Global Live Rate Guard (`RollingTPMTracker`)**: Enforces a sliding **55,000 tokens-per-minute / 60s window** across live API calls to reduce HTTP 429 resource exhaustion bursts.
2. **Schema Normalization (`_sanitize_gemini_schema`)**: Recursively unwraps `anyOf`/`oneOf` nullables, inlines/strips `$ref`, `$defs`, `$schema`, `additionalProperties`, and guarantees object types when `properties` is present. Cached via SHA-256 hash inside `_convert_tools()`.
3. **Strict Message & Reasoning Preservation (`_convert_messages`)**:
   - Merges consecutive same-role messages (required by strict Gemini alternating-turn validation).
   - Preserves `thought_parts` (`thought=True`) and `ToolCall.thought_signature` byte blobs across multi-turn tool execution loops.
   - **Tool-Free Synthesis Safety**: On `force_synthesis` turns where tools are disabled (`tools=None`) yet historical messages still contain `function_call` / `function_response` turns, synthesizes historical function declarations automatically so the Gemini API does not reject past tool calls with schema errors.
4. **Explicit Context Caching (`_get_or_create_context_cache`)**:
   - Caches static system instruction + tool schemas for **3600 seconds**.
   - Tracks `_context_cache_supported`; if a model returns unsupported/minimum-token errors, flips support off to avoid retrying failing cache-creation RPCs.
5. **Shared Request & Thinking Config (`_prepare_standard_request`, `_resolve_thinking_config`, `_build_generate_config`)**: Centralizes historical function-declaration synthesis, context cache resolution, and thinking config across `generate()` and `stream()`, mapping Makima's `thinking_mode` (`"off"`, `"auto"`, `"on"`) into Gemini thinking budgets while validating model capabilities.
6. **Live Audio Fallback (`_prepare_live_turn`, `_generate_live`, `_stream_live`)**: Connects via `client.aio.live` for live-audio-tagged backends (`gemini_live`) using a shared turn builder and compact `_compact_live_system_instruction()` prompt. *(Note: unlike `DEFAULT_HERMES_SYSTEM_PROMPT`'s Yukino persona, `_compact_live_system_instruction()` uses the Makima persona.)*

---

## 6. OpenAI-Compatible Adapter (`makima/provider/adapters/openai_compatible.py`)

`OpenAICompatibleProvider` wraps `openai.AsyncOpenAI` for DashScope (Qwen models), Groq, OpenRouter (e.g., `nvidia/nemotron-3.5-lightning:free`), DeepSeek, and local Ollama endpoints:

- **Thinking & Reasoning Controls (`_apply_thinking_kwargs`)**:
  - Passes DashScope `extra_body={"enable_thinking": ...}` for Alibaba Qwen models.
  - Passes `reasoning_effort` for Groq / OpenRouter reasoning models.
  - `_supports_reasoning_replay()` identifies reasoning models (`deepseek-reasoner`, `r1`, `qwq`, `o1`, `o3`, `qwen3-thinking`, `nemotron`, or explicit `enable_thinking`) and preserves `reasoning_content` cleanly in message replays.
- **Token Floor (`REASONING_MIN_MAX_TOKENS = 4096`)**: Automatically raises `max_tokens` to at least `4096` whenever reasoning/thinking is enabled so chain-of-thought never starves the final answer.
- **Strict Tool Schema Gate (`_supports_strict_tool_schemas`)**: Enables OpenAI `strict: true` structured tool calling only on endpoints known to comply; falls back to standard non-strict schemas on permissive endpoints (DashScope, Ollama, OpenRouter free tiers) so optional/defaulted fields work safely.
- **Streaming Tool-Call Assembly**: Accumulates indexed chunked tool call fragments (`id`, `function.name`, chunked `arguments` JSON strings) across SSE chunks before emitting finalized `ToolCall` objects on completion.
