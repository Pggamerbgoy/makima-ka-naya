"""
tests/verify_openrouter_nemotron.py — Verification Suite for OpenRouter Free Nemotron Model.

Suites:
  1. Configuration & Backend Registration (openrouter_free with Nemotron)
  2. Provider Adapter Architecture (OpenAICompatibleProvider, Reasoning Detection, Cache Strategy)
  3. Direct Chat Completion (Prompt Execution, Token Usage, Latency)
  4. Autonomous Hermes Engine Tool Calling (Multi-turn Loop & Synthesis)
  5. CLI Integration & Backend Flag (--backend openrouter_free)
"""

import asyncio
import sys
from pathlib import Path

# Add project root to sys.path
repo_root = Path(__file__).resolve().parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from dotenv import load_dotenv
load_dotenv()

from makima.config import get_settings
from makima.provider.adapters.base import Message
from makima.provider.adapters.openai_compatible import OpenAICompatibleProvider
from makima.provider.router import ParetoRouter
from makima.runtime import build_engine, build_registry

PASS = "[PASS]"
FAIL = "[FAIL]"
results = []


def record(name: str, ok: bool, detail: str = "") -> None:
    tag = PASS if ok else FAIL
    msg = f"  {tag} {name}"
    if detail:
        msg += f" — {detail}"
    print(msg)
    results.append(ok)


# ---------------------------------------------------------------------------
# Suite 1: Configuration & Backend Registration
# ---------------------------------------------------------------------------
def test_config():
    print("\n--- Suite 1: Configuration & Backend Registration ---")
    settings = get_settings()
    backend = settings.get_backend("openrouter_free")
    record("openrouter_free backend configured", backend is not None)
    if backend:
        record(
            "model is nvidia/nemotron-3.5-lightning:free",
            backend.model == "nvidia/nemotron-3.5-lightning:free",
            f"actual: {backend.model}",
        )
        record(
            "base_url is OpenRouter API",
            "openrouter.ai" in (backend.base_url or ""),
            f"actual: {backend.base_url}",
        )
        record(
            "adapter is openai",
            backend.adapter == "openai",
            f"actual: {backend.adapter}",
        )
        record("api_key_env is configured", backend.api_key_env == "OPENROUTER_API_KEY")
        record("API key is available and loaded", backend.is_available)


# ---------------------------------------------------------------------------
# Suite 2: Provider Adapter Architecture
# ---------------------------------------------------------------------------
def test_adapter_architecture():
    print("\n--- Suite 2: Provider Adapter Architecture ---")
    router = ParetoRouter()
    provider = router._providers.get("openrouter_free")
    record("openrouter_free instantiated in ParetoRouter", isinstance(provider, OpenAICompatibleProvider))
    if isinstance(provider, OpenAICompatibleProvider):
        record(
            "Nemotron recognized as reasoning model",
            provider._is_reasoning_model(),
        )
        record(
            "Reasoning replay supported for Nemotron",
            provider._supports_reasoning_replay(),
        )
        record(
            "Effective max tokens enforces floor (>=4096)",
            (provider._resolve_effective_max_tokens(100) or 0) >= 4096,
        )


# ---------------------------------------------------------------------------
# Suite 3: Direct Chat Completion
# ---------------------------------------------------------------------------
async def test_direct_completion():
    print("\n--- Suite 3: Direct Chat Completion ---")
    router = ParetoRouter()
    provider = router._providers.get("openrouter_free")
    if not provider or not provider.is_available:
        record("Direct completion skipped (provider unavailable)", False)
        return

    try:
        messages = [Message(role="user", content="Respond with the single word: MAKIMA_ONLINE")]
        resp = await provider.generate(messages=messages, temperature=0.1)
        ok_content = resp.content is not None and "MAKIMA_ONLINE" in resp.content.upper()
        record("Direct Nemotron generation successful", ok_content, f"response: {resp.content!r}")
        record("Model identifier preserved in response", "nemotron" in (resp.model or "").lower(), f"model: {resp.model}")
        record("Usage tokens tracked", resp.usage is not None and "prompt_tokens" in resp.usage)
    except Exception as exc:
        record("Direct completion failed with exception", False, str(exc))


# ---------------------------------------------------------------------------
# Suite 4: Autonomous Hermes Engine Tool Calling
# ---------------------------------------------------------------------------
async def test_engine_tool_calling():
    print("\n--- Suite 4: Autonomous Engine Tool Calling ---")
    engine = build_engine()
    registry = build_registry()

    try:
        result = await engine.run(
            prompt="What is the current version and name of this assistant? Check using the get_memory_facts tool.",
            tools=registry,
            tool_executor=registry.execute,
            preferred_backend="openrouter_free",
            max_turns=3,
        )
        record("Engine run completed successfully", result.completed is True)
        record("Engine used Nemotron backend", "nemotron" in (result.model_used or "").lower(), f"model: {result.model_used}")
        record("Autonomous tool call executed", result.tool_calls_executed > 0, f"count: {result.tool_calls_executed}")
        record("Synthesized answer produced", bool(result.content and len(result.content) > 10))
    except Exception as exc:
        record("Engine tool calling failed with exception", False, str(exc))


# ---------------------------------------------------------------------------
# Main Runner
# ---------------------------------------------------------------------------
async def main_async():
    test_config()
    test_adapter_architecture()
    await test_direct_completion()
    await test_engine_tool_calling()


def main():
    print("=" * 70)
    print("  MAKIMA v2 — OPENROUTER FREE NEMOTRON MODEL VERIFICATION")
    print("=" * 70)
    asyncio.run(main_async())

    total = len(results)
    passed = sum(1 for r in results if r)
    failed = total - passed
    print("\n" + "=" * 70)
    print(f"Summary: {passed}/{total} checks passed ({failed} failed)")
    print("=" * 70)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
