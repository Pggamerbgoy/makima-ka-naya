---
trigger: always_on
description: Mandatory start-of-chat reading of docs/engineering/ and post-change registration of any modifications made to Makima.
---

# MANDATORY: Living Engineering Docs Read-First & Change-Registration Protocol

> **Core Mandate (Strict — Always On)**:
> Every session touching `makima_v2` MUST start by reading the living architecture docs under `docs/engineering/`, and every session that modifies Makima MUST register those changes back into `docs/engineering/` before finishing.

---

## 1. Gate A — Start-of-Chat Mandatory Read

At the **beginning of every new chat / conversation** (before proposing plans, answering architecture questions, or editing any file in Makima):

1. **Always read `docs/engineering/00_INDEX.md` first** — especially Section 2 (Directory Architecture), Section 6 (Doc Drift), and Section 7 (Engineering Change Register) so you have full awareness of recent changes and the exact current architecture.
2. **Read the relevant subsystem doc(s)** matching the user's request:

| Task Domain / Directories | Required Engineering Doc |
| :--- | :--- |
| Config (`config.py`, `settings.yaml`), CLI/Desktop launchers, `HermesAgentEngine`, context compression, guardrails, prompts, telemetry | `docs/engineering/01_CORE_ENGINE_AND_RUNTIME.md` |
| LLM providers, `ParetoRouter`, `CircuitBreaker`, prompt caching, Gemini or OpenAI-compatible adapters | `docs/engineering/02_PROVIDER_ROUTER_AND_CACHING.md` |
| `@tool` registry, schemas, `ToolSelectionService`, `ToolExecutionGateway`, or any package in `makima/tools/*` | `docs/engineering/03_TOOLS_REGISTRY_AND_SUBSYSTEMS.md` |
| Memory (`StateMemory`, `EpisodicMemory`, `VectorSearchEngine`, `reflection.py`), `makima/skills/*`, `makima/plugins/*` | `docs/engineering/04_MEMORY_SKILLS_AND_PLUGINS.md` |
| FastAPI REST/WS/Voice WS, `SessionStore`, `makima/voice/*`, `makima/gateway/*`, `makima/sentinel/*`, `makima/overlay/*` | `docs/engineering/05_API_VOICE_GATEWAY_SENTINEL_OVERLAY.md` |
| Native Rust/Node sidecars (`native/*`), design tokens, `apps/chat_ui/*`, or `apps/chat_ui_new/*` | `docs/engineering/06_NATIVE_SIDECARS_AND_FRONTENDS.md` |
| `benchmarks/*`, pytest suites (`tests/`, `tests_fresh/`), CI, or known issues / doc-vs-code drift | `docs/engineering/07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md` |

3. **Pair with Live Code Inspection**: `docs/engineering/` provides architecture and context; before editing or making claims about implementation details, still read the target source file(s) and their callers directly (per `.agents/rules/reasoning.md`). If you spot any discrepancy between docs and disk, update the doc cleanly.

---

## 2. Gate B — Mandatory Change Registration (After Any Edit to Makima)

Whenever you create, edit, refactor, rename, or remove code, tools, configs, schemas, native binaries, UI components, or tests anywhere in `makima/`, `native/`, `apps/`, `configs/`, `benchmarks/`, `tests/`, `tests_fresh/`, `pyproject.toml`, `.github/`, or `.agents/`:

Before ending your turn, you **MUST** register the changes in two places:

1. **Sync the Affected Subsystem Doc (`docs/engineering/01..07_*.md`)**:
   - Update changed symbol names, config keys/defaults, REST/WS schemas, tool signatures, security rules, architecture diagrams, or resolved known issues in `07_BENCHMARKS_TESTING_AND_KNOWN_ISSUES.md`.
   - Update `docs/engineering/00_INDEX.md` (Sections 2–6) if directory topology, dependencies, commands, or drift entries changed.
2. **Append to the Engineering Change Register (`docs/engineering/00_INDEX.md` -> `## 7. Engineering Change Register`)**:
   - Add a new row chronologically with:
     - `Date (Local)` (`YYYY-MM-DD HH:MM`)
     - `Summary of Change` (concise factual description of what actually changed)
     - `Code Files Touched` (exact file paths modified/added/deleted)
     - `Docs Synced` (`0X_*.md` updated)
     - `Verification` (exact command/check run and observed result, or `"docs-only"` / `"not run"`)

*(For major architectural decisions or non-obvious tradeoffs, also append an ADR entry to `docs/DEVLOG.md` as required by `.agents/rules/reasoning.md`.)*

---

## 3. Compatibility & Anti-Hallucination Rules

- **Header Ordering**: `.agents/rules/reasoning.md` remains the hard first-line formatting gate. **Always** output `[SKILL CHECK]` as the very first line of every response; place any brief doc-sync confirmation inside the response body after `[SKILL CHECK]`.
- **Factual Registration Only**: Only register changes that were **actually written to disk and verified** in the current session. Never log planned, speculative, or unverified edits in `docs/engineering/`.
- **Zero Duplicate Rules**: Always check existing `docs/engineering/*.md` and `.agents/rules/*.md` before introducing new conventions.
