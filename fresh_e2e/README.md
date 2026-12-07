# Makima v2 Fresh Opaque-Box E2E Test Suite (`fresh_e2e/`)

100% brand-new, requirement-driven, opaque-box 4-tier E2E verification suite for the Makima v2 3-phase production fix plan (Features `F1`–`F15`).

## Strict R4 Isolation Mandate

This suite is strictly isolated from all pre-existing/legacy tests and benchmarks:
- Zero imports, reads, executions, or dependencies on `tests/`, `tests_fresh/`, `benchmarks/`, or `apps/chat_ui_new/**/__tests__`.
- All runtime state (`HOME`, `USERPROFILE`, `MAKIMA_*`, SQLite DBs, `ui_state.json`, `inbox.sqlite3`, `island_settings.json`, skills, workspaces, `.env`) is redirected into ephemeral temporary directories per test via `IsolatedMakimaEnv`, and every suite run verifies zero contamination of `~/.makima`.
- Transport-boundary fakes (`FakeRouter`, `FakeProvider`, `FakeGeminiLiveSession`, and Telegram/Discord/WhatsApp/Email transport doubles) are used **only** at external network/platform boundaries when live API keys or messaging credentials are absent.

## Suite Layout

| File | Tier | Coverage |
|---|---|---|
| `fresh_e2e/harness.py` | Infra | `IsolatedMakimaEnv`, `~/.makima` snapshot guard, transport doubles, `create_e2e_app()`, `ManagedServers` (`uvicorn` + Vite) |
| `fresh_e2e/run_e2e.py` | Runner | Standalone CLI runner (`--tier`, `--feature`, `--only-id`, `--allow-pending`, `--report-json`) + coverage matrix |
| `fresh_e2e/test_tier1_features.py` | Tier 1 | 75 isolated feature tests (5 per feature across `F1`–`F15`, including `tsc`, `vite build`, zero-`console.*`, `cargo check/build`) |
| `fresh_e2e/test_tier2_boundaries.py` | Tier 2 | 75 boundary & corner-case tests (5 per feature across `F1`–`F15`) |
| `fresh_e2e/test_tier3_combinations.py` | Tier 3 | 21 pairwise cross-feature combination tests |
| `fresh_e2e/test_tier4_playwright.py` | Tier 4 | 8 real-world multi-feature scenarios with live `uvicorn` + Vite + Playwright Chromium (`--use-fake-ui-for-media-stream`) |

## Running the Suite

```powershell
# Compile check
python -m compileall -q fresh_e2e

# Run all 4 tiers in strict mode (exit code 0 only if 100% pass)
python fresh_e2e/run_e2e.py --tier all

# Run with --allow-pending while M1-M5 are in flight
python fresh_e2e/run_e2e.py --tier all --allow-pending --report-json fresh_e2e_report.json

# Run a single tier or feature
python fresh_e2e/run_e2e.py --tier 1
python fresh_e2e/run_e2e.py --tier 4 --feature F14
```
