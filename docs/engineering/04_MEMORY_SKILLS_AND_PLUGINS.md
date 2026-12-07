# 04 — Memory Engine, Skills & Extensibility Hub

This document details Makima's MemGPT-style persistent memory architecture, compatibility layer, procedural Markdown skills engine, and the plugin/MCP/OpenAPI Extensibility Hub.

---

## 1. Memory Engine (`makima/memory/`)

The production runtime uses SQLite as the source of truth for bounded core blocks and archival facts, episodic SQLite for raw conversation history, and an optional vector index for semantic retrieval. Markdown files are human-readable compatibility views. Recall is on demand through the runtime memory tools; old vector chunks are no longer injected into every prompt.

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ Core: CoreMemoryStore (~/.makima/state/core_memory.db)                  │
│   Four bounded blocks injected in a stable <core_memory> prefix         │
│   USER.md / MEMORY.md are atomically synced compatibility views          │
└─────────────────────────────────────────────────────────────────────────┘
                                    ▲
                                    │ Sleep-time consolidation after idle/batch
                                    │ Explicit memory tools + Sentinel summaries
┌─────────────────────────────────────────────────────────────────────────┐
│ Tier 2: EpisodicMemory (~/.makima/state/history.db — SQLite WAL + FTS5) │
│   Stores raw turns + OR-based turns_fts lexical recall                  │
│   Keyset-paginated atomic turn loading up to model's context budget     │
└─────────────────────────────────────────────────────────────────────────┘
                                    ▲
                                    │ Digest/fact indexing only
┌─────────────────────────────────────────────────────────────────────────┐
│ Tier 3: VectorSearchEngine (~/.makima/state/vector_store.db)            │
│   fastembed ONNX MiniLM-L12 (384-d, 0 PyTorch) + sqlite-vec (vec0)      │
│   Model-scoped 1000-entry LRU + cosine fallback                         │
└─────────────────────────────────────────────────────────────────────────┘
```

`HybridMemoryRetriever` combines archival fact FTS, episodic turn FTS, and optional vector matches with reciprocal-rank fusion and recency weighting. `search_memory(query, scope, top_k)` is the foreground recall interface. `save_memory` writes durable facts, and `update_core_block` uses compare-and-swap to avoid overwriting a concurrent block edit.

### 1.1 Core blocks and archival facts (`core_store.py`)
- The four blocks are `user_profile` (900 chars), `preferences` (1,200), `active_projects` (1,400), and `working_notes` (1,000). A hard cap is enforced on writes.
- `core_memory.db` stores blocks, bi-temporal facts (`valid_from`, `valid_until`), FTS data, migration state, and per-session consolidation cursors.
- On first use, legacy `USER.md` and `MEMORY.md` content is imported once. Before the Markdown views are rewritten, their original contents are preserved as `USER.md.legacy` and `MEMORY.md.legacy`. Re-import is not automatic after migration completes.
- The Markdown views are atomically written. Runtime tools unregister legacy memory mutation tools when binding the new runtime services so those tools cannot bypass the SQLite source of truth.
- `StateMemory` remains available for direct legacy callers and fallback prompt injection when no `CoreMemoryStore` is supplied. The production `build_engine()` supplies the core store and disables the regex-based learner.

### 1.2 Episodic history (`episodic.py`)
- Raw conversation turns stay in `history.db`; they are not blindly copied into the vector index.
- `search_fts` uses OR semantics for conversational queries and degrades to `LIKE` when FTS5 is unavailable. History rehydration remains token-budgeted and repairs missing tool IDs or interrupted mid-turn tool calls via `_repair_turn_tool_pairs()` (`_bind_group_tool_ids` + `_prune_unpaired_tool_calls`) instead of dropping entire user turns; `search_memory` is registered with `always_loaded=True` in `makima/tools/memory.py`.
- Consolidation uses the persisted cursor and paginates after it, so a large session can be processed across bounded pages. Cursor advancement occurs after each page succeeds; invalid planner output leaves that page eligible for retry.

### 1.3 Semantic index (`vector_search.py`)
- `VectorSearchEngine` indexes durable facts and episode digests produced by consolidation (`embedding_model` unified to `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` in `makima/config.py` and `configs/settings.yaml`, matching tool selection). It does not receive every raw turn from the engine's persistence path.
- Embedding cache keys include `(model_name, text)` and hits update LRU order; `_reconcile_embedding_model()` stores `meta_kv['embedding_model']` and automatically re-indexes persisted `doc_metadata` rows if the configured embedding model changes. sqlite-vec uses cosine distance when available; Python cosine is the fallback backend.
- The vector index is optional. Lexical fact and chat search remain available without it. Vector index update failures are logged and do not undo the SQLite fact write.

### 1.4 Sleep-time consolidation (`sleep_consolidator.py`)
- `HermesAgentEngine` schedules an idle-debounce worker per active session, `FastAPI lifespan` spawns a periodic `sweep_idle_sessions()` background loop on live `ParetoRouter` runtimes, and `GatewayDaemon` runs its periodic sweep; defaults use `consolidation_min_user_turns: 1` (ensuring even single-exchange sessions consolidate durable facts when idle).
- `_plan()` strips markdown code fences and surrounding prose via `_extract_json_object()` before Pydantic validation, returning `ADD`, `UPDATE`, `SUPERSEDE`, or `NOOP` fact operations, bounded block rewrites, and an optional episode digest. Update/supersede IDs must refer to active memories supplied to the planner. Block writes use revisions to detect concurrent edits.
- Sentinel summaries enter through `consolidate_sentinel_summary`. Secrets are excluded by the planner instructions; this is a model instruction, not a substitute for upstream secret filtering.
- `ImplicitPreferenceLearner` in `reflection.py` remains as a compatibility API for direct callers and legacy tests. It is not wired into the production engine when `CoreMemoryStore` is present. Do not delete it until downstream imports are migrated.
- Failures are logged and retried on a later idle/sweep pass. A page is not marked processed before the plan is applied. Vector-index failures can leave a saved fact available by FTS but absent from semantic results until reindexed.

### 1.5 StateMemory compatibility API (`state.py`)
`StateMemory` retains its atomic Markdown CRUD and mtime cache for callers that instantiate it directly. Production runtime uses it only as a fallback when a core store is unavailable. Legacy `ImplicitPreferenceLearner` is retained for compatibility, but `build_engine()` disables it when the SQLite core store is present; do not treat it as the active consolidation path.

## 2. Procedural Skills Engine (`makima/skills/`)

- **`SkillsLoader` (`makima/skills/loader.py`)**:
  - Scans `settings.skills_dir_path` (default `~/.makima/skills`) and any `extra_paths` recursively (`*.md`, ignoring dotfiles; supports both `<name>/SKILL.md` and `<name>.md`).
  - Parses YAML frontmatter (`name`, `description`, `tags`, `version`), falling back cleanly to the first Markdown `# Heading` or parent/file stem if frontmatter is absent.
  - `search_skills(query, tags)` performs case-insensitive matching across name, description, body, and tag filters; returns `[]` when both query and tags are empty.
  - `build_system_prompt_section(skills, max_tokens_estimate)` packs matched skill SOPs into `## Active Learned Skills` without exceeding `max_tokens_estimate * 4` characters.
- Skills are curated Markdown procedures loaded from disk. Makima does not autonomously author or persist new skills from conversation turns.

---

## 3. Extensibility Hub: Local, MCP & OpenAPI Plugins (`makima/plugins/`)

| Module | Responsibility | Key Security & Performance Mechanics |
| :--- | :--- | :--- |
| **`manifest.py`** | `PluginKind` (`local`, `mcp_stdio`, `mcp_sse`, `openapi`) & `PluginManifest` dataclass | Normalizes `args`/`env_allowlist` tuples; `to_dict()` redacts sensitive `env`, `headers`, and replaces raw secrets with boolean `auth_configured` |
| **`manager.py`** | `PluginManager` lifecycle & persistence (`<plugins_dir>/<id>/plugin.json`) | `_sanitize_plugin_id()` rejects path traversal/`/`/`\`/`:`/null bytes and validates `relative_to(directory)`. Separates all sensitive tokens, `TOKEN`/`SECRET`/`PASSWORD`/`API_KEY`/`AUTH`/`CREDENTIAL` env vars, and auth headers into `.secrets.json` (`0o600` chmod on POSIX) using temp-file + `fsync` + `os.replace()` atomic writes. Merges secrets back in RAM only. |
| **`discovery.py`** | `discover_plugin_or_api()` website probe | Direct `.json`/`.yaml` URL detection -> ChatGPT manifest probe (`/.well-known/ai-plugin.json`) -> **parallel** `asyncio.gather` probe across `COMMON_OPENAPI_PATHS` (`/openapi.json`, `/openapi.yaml`, `/swagger.json`, `/swagger/v1/swagger.json`, `/api-docs`, etc.). Includes 100-entry **10-minute TTL** cache. |
| **`catalog.py`** | `get_marketplace_catalog()` + `fetch_external_catalog()` | Ships 6 built-in curated entries (`open_meteo`, `coingecko`, `hackernews`, `github_mcp`, `sqlite_mcp` dynamically wired to `settings.sqlite_db_path`, `fetch_mcp`). `fetch_external_catalog()` parses remote JSON feeds or Official MCP Registry wrappers (`server` metadata), rejects accidental HTML responses, resolves GitHub/Google favicons, and prevents ID collisions. |
| **`importer.py`** | `import_claude_desktop_config()` & `import_openapi_manifest()` | **Trust Gate**: Imported MCP servers from `claude_desktop_config.json` default strictly to **`trusted=False, enabled=False`** so untrusted external commands/endpoints never run automatically without user UI toggle approval. |
| **`mcp_client.py`** | `MCPManager` (stdio & SSE client) & `build_mcp_subprocess_env()` | **Env Sandboxing**: Spawns stdio MCP servers with **only** explicit `BASELINE_MCP_ENV_KEYS` + `manifest.env_allowlist` + `manifest.env`—never leaking host `GEMINI_API_KEY`, AWS keys, etc.<br/>**MCP ToolAnnotations Safety Mapping**: Maps `readOnlyHint` / `destructiveHint` / `idempotentHint` / `openWorldHint` directly into `Tool(...)`: non-read-only or unannotated tools default to **`requires_approval=True`** and `parallel_safe=False`. Registers tools prefixed as `mcp_<plugin>_<tool>`. |
| **`openapi_client.py`** | `OpenAPIClient` REST-to-Tool compiler | Parses OpenAPI 3 / Swagger 2 specs, resolves `$ref`, merges path-level and operation-level parameters (`path`, `query`, `header`, `cookie`, `requestBody`), registers tools prefixed `<plugin>_<op>`. Uses a persistent HTTP/2 `httpx.AsyncClient`, caches `GET` responses for **30s** (max 128 entries, invalidated on mutations), compacts/truncates outputs at `MAX_ARRAY_ITEMS=25` / `MAX_RESPONSE_CHARS=4000`, and sets `requires_approval=True` for all non-`GET`/`HEAD` methods. |

