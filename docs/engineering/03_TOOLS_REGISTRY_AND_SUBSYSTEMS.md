# 03 — Tools Registry, Two-Path Schema Compiler, Execution Gateway & Tool Subsystems

This document details Makima's capability layer: `@tool` registration, Pydantic JSON schema compilation across OpenAI Strict vs Gemini/Standard models, semantic embedding pre-filtering, the HITL execution gateway, and every tool package under `makima/tools/`.

---

## 1. Unified Result Contract (`makima/tools/contracts.py`)

- **`ToolResult`**: Typed envelope normalizing heterogeneous tool outputs (`success`, `data`, `error`, `metadata`).
- **`normalize_tool_result(raw)`**: Converts dicts, strings, scalars, and exceptions from legacy/plugin/native tools into uniform structures understood by `HermesAgentEngine` and WebSocket trace emitters.
- **`validate_output_schema()`**: Validates JSON-schema-constrained tool outputs before returning them to the model.
- **`failure_result()`**: Constructs structured `[TOOL_FAILED: ...]` errors without unhandled exceptions crashing the agent loop.

---

## 2. Dynamic Tool Registry & Schema Compiler (`makima/tools/registry.py`)

### 2.1 Discovery & Decorator (`@tool`, `ToolRegistry`)
- **`@tool(name=..., description=..., tags=..., always_loaded=..., fallback_for=..., parallel_safe=..., read_only=..., destructive=..., idempotent=..., open_world=..., requires_approval=..., output_schema=..., postcondition_verifier=...)`**: Marks functions or bound methods with rich runtime, retrieval, & security metadata. `always_loaded=True` marks core universal primitives that stay warm inside the selection budget whenever permitted by the caller's filtered catalog.
- **`ToolRegistry.discover()`**: Uses `pkgutil` + recursive `rglob` traversal across `makima.tools` to register every `@tool` dynamically without manual central registration lists.
- **`CANONICAL_TOOL_ALIASES`**: Maps model hallucinations or legacy tool names onto canonical registered names (e.g., alias normalization in `_resolve_allowed_tool_name`).

### 2.2 Two-Path Schema Synthesis
1. **`synthesize_parameters_schema(fn)`**: Uses `inspect.signature()`, Google/NumPy/reST docstring extractors, and **Pydantic v2 `create_model()`** to build JSON Schemas complete with field descriptions, enums, and defaults.
2. **Gemini / Standard Path**: Preserves top-level defaults and nullable semantics cleaned for `google.genai`.
3. **OpenAI Strict Path (`compile_openai_strict_schema`)**: Enforces `additionalProperties: false`, makes every property appear in `required` (rewriting optional defaults cleanly using nullable types), and pairs with `_restore_defaults()` at runtime so missing/null optional arguments supplied as `None` revert transparently to the Python function's declared default values. `Tool.args_model` preserves Pydantic type coercion and `extra="ignore"` for direct `ToolRegistry.execute()` compatibility, while `ToolExecutionGateway` enforces `model_validate(..., strict=True)` and unknown-field rejection for non-`**kwargs` tools (keeping extra kwargs intact when `VAR_KEYWORD` is present) across all providers. `ToolRegistry.tool()`, `ToolRegistry.register()`, and `@tool` all accept the same contract parameters (`domain`, `action`, `target`, `preconditions`, `postconditions`, `output_schema`, `postcondition_verifier`, `always_loaded`).

### 2.3 Progressive Fallback & Capability Profiles
- **Fallback Masking**: `ToolRegistry.get_schemas()` automatically **hides** secondary tools marked `fallback_for="<primary>"` (e.g., `fetch_web_page` while `fetch_page` is active; `search_web` while `web_search` is active; `browse_page` while `browser_interact` is active) to keep the model's tool schema surface minimal. `get_all_schemas()` exposes all tools for introspection/admin views, and `makima/api/app.py` reveals fallbacks in `/api/tools` whenever their primary tool is disabled.
- **`find_alternatives()` & `generate_fallback()`**: When a tool fails repeatedly, `HermesAgentEngine` queries alternatives to surface fallback schemas on the next turn.
- **`CapabilityToolRegistry` (`PROFILE_TAGS`)**: Scopes visible tools by runtime profile (for example, gateway messaging adapters use `CapabilityToolRegistry(..., profile="chat")`).
- **Auto-Inferred Metadata (`_infer_semantic_metadata`)**: Automatically infers `read_only`, `destructive`, `parallel_safe`, `idempotent`, and `requires_approval` when omitted, ensuring tools behave safely in parallel batching and approval checks.

---

## 3. Semantic Pre-Selection & Execution Gateway (`makima/tools/selection.py`)

```text
User Query + Tool Schemas (+ optional ParetoRouter / cached tool_intent_index.json)
   │
   ▼
ToolSelectionService.select_schemas()
   ├─► Startup & Disk Warmup (`warmup()` + `ensure_synthetic_index()`): background task pre-loads/persists MiniLM view embeddings to `<state_dir>/tool_view_vectors.npz` + `.json` (`np.load(..., allow_pickle=False)` and binary file handle `np.savez`, eliminating ~15s cold-start selection delay on live restarts) alongside disk-cached 6-8 bilingual intent phrases per changed tool signature (`<state_dir>/tool_intent_index.json`)
   ├─► Pre-retrieval `decompose_query_intents()`: Turn-1 optional LLM decomposition (`llm_intent_decomposition: false` in `configs/settings.yaml` to save Turn-0 latency/quota) + zero-regex punctuation/conjunction splitting (`decompose_intents_heuristic()` via `_strip_context_prefix` & `_split_clause_boundaries`) filtering runtime telemetry headers
   ├─► Hybrid retrieval (`_score_schemas`): multi-view <=128-token MiniLM embeddings (`_schema_core_views` + isolated per-phrase synthetic views cached in 2,048-entry `_view_vectors` LRU) + core-only `_CatalogBM25Index` (weighted away from `rank_schemas()` cosine scale); selects **always-loaded** core primitives (`always_loaded=True` from permitted `tool_metadata`) first within `24/28/24/32`, allocates per-intent tail slots across all sub-intents (`_allocate_per_intent_slots`), then fills remaining global slots
   ├─► Honest low-confidence fail-open (`< minimum_similarity`) + `discover_tools` (`top_k=8`, weak-match `< high_confidence_similarity` promotion of permitted primitives up to `top_k=8` + `composition_hint`)
   └─► Auto-generated compact directory (`build_compact_tool_directory`) + ranked hydration via `makima/tools/discovery.py`
   │
   ▼
ToolExecutionGateway.execute(name, args, allowed_tool_names, approval_handler, dry_run, idempotency_key)
   ├─ 1. Disabled-tool & allowed_tool_names check ──► [TOOL_DISABLED] / denied
   ├─ 2. Strict host-side Pydantic validation (unknown fields, JSON types, enums, constraints)
   ├─ 3. Guardrails DLP + destructive command regex firewall ──► [GUARDRAIL_BLOCKED]
   ├─ 4. dry_run mode ──► schema validation & human preview without side effects
   ├─ 5. Idempotency cache (OrderedDict LRU, TTL=300s) ──► replay cached result / [IDEMPOTENCY_CONFLICT]
   ├─ 6. classify_tool_risk() + HITL Approval (`fail_closed` default) ──► [TOOL_APPROVAL_DENIED]
   ├─ 7. Execute tool + 1 automatic retry ONLY for `idempotent=True` retryable failures; stable engine call IDs are forwarded as idempotency keys
   └─ 8. output_schema check + 1- or 2-arg `postcondition_verifier`; invalid output reports that the action already ran, and timeouts report an unknown outcome
```

- **`DESTRUCTIVE_TOOLS` & `DANGEROUS_ARG_PATTERNS`**: Static + pattern-driven classification (`classify_tool_risk`) inspects destructive tool names (`delete_file`, `execute_command`, `terminate_process`, browser navigation/form writes, etc.) and specific argument values (e.g., recursive force flags, dangerous SQL/shell keywords).
- **`fail_closed` Approval Policy**: FastAPI `/api/chat`, `/ws/voice`, `cli/main.py`, and gateway `BaseAdapter` all enforce `approval_policy="fail_closed"`—meaning without an interactive `approval_handler` returning `True`, destructive tool calls are denied rather than silently executed. In `/ws`, an interactive `permission_request` frame opens a 120-second approval modal/card.

---

## 4. Tool Packages Inventory (`makima/tools/*`)

### 4.1 Terminal & Persistent Shell (`makima/tools/terminal/`)
| File | Capabilities & Internals |
| :--- | :--- |
| **`runner.py`** | `execute_command()`: workspace-clamped command runner (delegates default workspace resolution to `safe_io.get_workspace_dir()` when `custom_path=None` so `set_workspace_dir()` overrides match filesystem/document tools, plus `clamp_to_workspace`), Windows-safe argument resolution (`resolve_command_args`, `_strip_outer_quotes`, `_has_unquoted_shell_operators`, `_prepare_windows_shell_tokens`, `_encode_windows_shell_payload`, `_resolve_windows_command_args`: uniformly strips outer `shlex` quotes for executables like `powershell`, ignores quoted operators so PowerShell pipelines run directly, rewrites chained `python`/`python3` commands to `sys.executable`, and encodes multiline/metacharacter payloads safely before `cmd.exe /c`), `_try_windows_shell_start()` (`ShellExecuteW`) for GUI/URI launches, `_kill_process_tree()` (`taskkill /F /T /PID` on timeout), and 100KB output truncation. |
| **`conpty.py`** | `ConPTYSession` & `ConPTYManager` singleton: persistent interactive Windows pseudo-terminal using `winpty.PtyProcess` (explicitly defaulting to `Backend.WinPTY`), 0.5s socket read timeout, ANSI escape stripping, and `filter_secrets()` scrubbing before returning terminal buffers. |

### 4.2 Filesystem, Safe I/O & SAGA Rollback (`makima/tools/filesystem/`)
| File | Capabilities & Internals |
| :--- | :--- |
| **`safe_io.py`** | Exposed tools: `read_file` (1-indexed `start_line`/`end_line` slicing + `FileOutOfBoundsError`), `write_file` (with postcondition file verification), `edit_file`, `delete_file`, `list_directory`, `search_files` (native Rust `makima_search.exe` fast path + Python `os.walk` fallback), `get_directory_tree`.<br/>Security: blocks `PROTECTED_CREDENTIAL_PATTERNS` (`.env`, `.secrets.json`, keys, SSH files), prevents path escapes via `resolve_safe_path()` (`BoundaryTraversalError`), writes atomically via temp file + `os.replace()`, and triggers SAGA snapshots before destructive writes/deletes. |
| **`saga_rollback.py`** | Internal `SagaRollbackManager`: captures `.snapshots/*.snap` + `.json` metadata with pre/post **SHA-256 verification** before modifying/deleting files, and tracks newly created files via pre-creation markers. Automatic snapshots remain part of file operations; `rollback_file` is not exposed in assistant schemas. |

### 4.3 Browser Automation & Polyglot Web Fetch (`makima/tools/browser/` & `web_search.py`)
| File | Capabilities & Internals |
| :--- | :--- |
| **`automation.py`** | Playwright `BrowserController` launching visible Chromium (`headless=False` by policy, Brave/Chrome/Edge fallback).<br/>Features: `browser_interact` & `browse_page` (`fallback_for="browser_interact"`), `JS_EXTRACT_INTERACTIVE_ELEMENTS` (up to 120 priority-ranked interactive DOM elements), CSS/ARIA/`clip`/offscreen/overflow/transparent hidden-text filtering in `get_text`, Amazon product/search extraction, popup tab auto-switching, domain allowlists, TLS enforcement + post-redirect URL re-validation.<br/>Windows Fix: `_ProactorLoopBridge` / `_ProactorBrowserProxy` runs Playwright on a dedicated `ProactorEventLoop` thread when the host server uses a `SelectorEventLoop`. |
| **`fetcher.py`** | Exposes conditional fallback tools `fetch_web_page` (`fallback_for="fetch_page"`) and `search_web` (`fallback_for="web_search"`), plus legacy `execute_node_fetcher()`, all delegating directly to canonical `web_search.py` handlers so every caller goes through DNS-pinned SSRF/allowlist checks and HTML sanitization. |
| **`web_search.py`** | `web_search`: fires **7 concurrent sources** (`Tavily`, `Bing`, `DDG HTML`, `DDG Lite`, `DDG Instant`, `Wikipedia`, `HackerNews`), applies heuristic spam filtering, URL canonicalization, domain/title/snippet relevance scoring, top-2 `_enrich_snippet_from_url()` enrichment via `_safe_http_get()`, and synthesis.<br/>`fetch_page`: uses `_PublicAddressNetworkBackend` (DNS resolution rejecting non-global IPs + pinned TCP connect with multi-IP failover) and hop-by-hop `_safe_http_get(..., follow_redirects=False)` validating initial URL, `response.history` hops, `response.url`, and `Location` redirects against `validate_http_url()` and `browser.allowed_domains`, extracts readable text via `BeautifulSoup` + `sanitize_untrusted_html()` / `strip_invisible_text()`, and closes responses cleanly via `_close_http_response()`. |

### 4.4 Desktop Computer Use, SoM Vision, Screen Capture & UIA (`makima/tools/desktop/`)
| File | Capabilities & Internals |
| :--- | :--- |
| **`screen.py`** | Enables `SetProcessDpiAwareness(2)` (Per-Monitor DPI v2). Validates explicit `save_path` targets via `_validate_and_resolve_save_path()` before window enumeration in `capture_window()`. Fast-path invokes Rust `makima_screen.exe`; fallback uses Win32 `PrintWindow(PW_RENDERFULLCONTENT)` / `BitBlt` cleanly releasing GDI DCs. Computes 64-bit `compute_dhash()` + Hamming `dhash_distance()` (`_apply_dhash_dedup`) to skip redundant identical frames (`capture_window`, `capture_screen`). |
| **`som.py`** | Set-of-Mark desktop grounding: enumerates UI Automation (`uiautomation`) bounding boxes, blacks out password fields for DLP privacy, draws indexed Pillow badges, and populates `_LAST_SOM_CACHE` so visual index clicks resolve deterministically. |
| **`input.py`** | Pure `ctypes` Win32 `SendInput` driver with UIPI fallback; UTF-16-LE `KEYEVENTF_UNICODE` text typing (supports Unicode & Hindi/Devanagari); `get_cursor_position`, `mouse_move`, `mouse_click`, `mouse_drag`, `mouse_scroll`, `keyboard_type`, `keyboard_hotkey`. |
| **`computer_use.py`** | Unified action dispatcher covering `click`, `double_click`, `right_click`, `middle_click`, `mouse_move`, `drag`, `type`, `key`, `hotkey`, `scroll`, `screenshot`, `som`, `copy`, `paste`, `cut`, `select_all`, `undo`, `redo`. *(Note: does NOT implement `batch`, `wait`, or 0–1000 float scaling mentioned in `DEVLOG.md` Entries 26–27).* |
| **`uia.py`** | 2-worker `_desktop_executor` binding each thread via `OpenDesktop("default").SetThreadDesktop()` + `CoInitialize()`. Exposes `inspect_app_ui`, `click_ui_element`, `set_ui_text`, `read_ui_text`, `send_keys_to_app`. |
| **`clipboard.py`** | Tiered read/write chain: `pywin32` -> 64-bit pointer-safe `ctypes` -> PowerShell / `xclip` / `wl-paste` / `pbpaste`. |

### 4.5 OS, Processes, Documents, Media, Messaging, Automation, Git & Memory Tools
- **`makima/tools/os/`**:
  - `apps.py` & `app_opener.py`: Launches Windows apps via `AppOpener` / registry / Start Menu shortcut search & UWP `shell:AppsFolder` lookup.
  - `windows.py`: Window enumeration, focus, move/resize, minimize/maximize/restore, plus `_open_interactive_desktop()` context manager shared with Sentinel observer.
  - `processes.py`: Process listing, inspection, and termination accelerated by native Rust `makima_proc.exe` with `psutil` fallback and pytest mock bypasses.
  - `notifications.py` (`win11toast` Action Center alerts) & `system_info.py` (CPU, RAM, disk, battery, uptime).
- **`makima/tools/documents/`**:
  - `reader.py` (MarkItDown unified reader across Office/HTML/text), `pdf.py` (PyMuPDF/pypdf inspect/read/merge/extract), `word.py` (`python-docx`), `excel.py` (`openpyxl`), `presentation.py` (`python-pptx`).
- **`makima/tools/media/`**:
  - `play_song.py` (web/app audio search & launch), `playback.py` (media transport keys), `volume.py` (Windows Core Audio / pycaw / key fallback).
- **`makima/tools/messaging/`**:
  - `inbox.py` (LLM tools querying/marking `InboxManager`), `whatsapp.py` (tool bridge delegating to `WhatsAppAdapter`).
- **`makima/tools/automation/cronjob.py`**:
  - `cronjob_manage` tool (`create`, `list`, `pause`, `resume`, `remove`, `run`, `history`) backed by SQLite `_CronStore` (`~/.makima/state/cronjobs.db`) + `AsyncIOScheduler`, supporting `CRON_PRESETS`, interval/ISO/natural-delay/5-field cron parsing, restart rehydration, and `win11toast` default notifications.
- **`makima/tools/git.py`**:
  - `git_status`, `git_diff`, and `git_log` executed non-interactively (`GIT_TERMINAL_PROMPT=0`, `PAGER=cat`). Commit remains an explicit user/developer shell action rather than a model tool.
- **`makima/tools/discovery.py`**:
  - Unified on-demand meta-tool `discover_tools(queries=..., names=...)` scoped per async task via `_DISCOVERY_SCOPE` (`contextvars`), combining exact directory lookup with `ToolSelectionService.rank_schemas(..., top_k=8)` sorted descending by score over only the caller's enabled and `CapabilityToolRegistry`-permitted tools. When query matches fall below `high_confidence_similarity` (`0.55`), it promotes permitted shell/file primitives from `searchable` (`_is_composable_primitive`, `top_k=max(4, min(8, len(primitive_schemas)))`) and emits a `composition_hint`. Core composable tools (`runner.py`, `safe_io.py`, `web_search.py`, `browser/automation.py`, `os/app_opener.py`, `os/system_info.py`, `os/notifications.py`) carry `always_loaded=True` along with enriched `purpose`, `capabilities`, and `use_when` metadata.
- **`makima/tools/memory.py`**:
  - Model-facing memory API: `search_memory`, `save_memory`, `update_core_block`, and `forget_memory` (deletes by exact memory ID). Legacy helpers remain Python-importable where needed but are not registered in model schemas. Search and recall are on demand; memory facts are not blindly injected into every turn.
- **`makima/tools/messaging/inbox.py`**:
  - `summarize_inbox` is the single model-facing inbox retrieval tool; it returns a priority briefing plus a bounded raw message list with platform, unread, time-window, and importance filters. `get_inbox_messages` remains a Python helper for integrations/tests but is not separately registered to avoid duplicate inbox schemas. Unique actions (send WhatsApp, check bridge status, mark read, and VIP contact management) remain available.
