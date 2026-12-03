"""
Live integration verification against OpenRouter using OPENROUTER_API_KEY and
the configured free NVIDIA Nemotron backend (`nvidia/nemotron-3.5-lightning:free`).

Skips automatically if OPENROUTER_API_KEY is not configured in the environment/.env.
Skips gracefully if the OpenRouter free tier daily quota (50 requests/day) is exhausted.
"""

from __future__ import annotations

import os
from typing import Any

import pytest
from pydantic import Field

from makima.config import get_settings
from makima.core.engine import HermesAgentEngine
from makima.provider.adapters.base import Message
from makima.provider.adapters.openai_compatible import OpenAICompatibleProvider
from makima.provider.router import ParetoRouter
from makima.tools.registry import ToolRegistry
from makima.tools.selection import ToolExecutionGateway


def _has_openrouter_key() -> bool:
    settings = get_settings()
    backend = settings.providers.backends.get("openrouter_free")
    if backend is not None and backend.api_key:
        return True
    return bool((os.getenv("OPENROUTER_API_KEY") or "").strip())


pytestmark = pytest.mark.skipif(
    not _has_openrouter_key(),
    reason="OPENROUTER_API_KEY is not configured; skipping live OpenRouter Nemotron test.",
)

_OPENROUTER_QUOTA_EXHAUSTED: bool | None = None
_SKIP_MESSAGE = "OpenRouter free tier daily quota (50 requests/day) exhausted; skipping live Nemotron test."


def _mark_quota_exhausted_and_skip() -> None:
    global _OPENROUTER_QUOTA_EXHAUSTED
    _OPENROUTER_QUOTA_EXHAUSTED = True
    pytest.skip(_SKIP_MESSAGE)


def _is_rate_limit_or_quota_error(exc: BaseException) -> bool:
    if getattr(exc, "status_code", None) == 429:
        return True
    resp = getattr(exc, "response", None)
    if resp is not None and getattr(resp, "status_code", None) == 429:
        return True
    err_str = str(exc).lower()
    return any(
        kw in err_str
        for kw in (
            "429",
            "rate limit",
            "free-models-per-day",
            "quota",
            "too many requests",
            "resource_exhausted",
        )
    )


async def _assert_openrouter_nemotron_or_skip_on_quota(
    actual_model: str,
    expected_model: str,
    provider: OpenAICompatibleProvider,
) -> None:
    if actual_model == expected_model:
        return

    # If actual model doesn't match expected model, ParetoRouter may have cascaded
    # to a fallback provider because OpenRouter hit rate limit / 429 quota exhaustion.
    try:
        client = provider._get_client()
        await client.chat.completions.create(
            model=provider.config.model,
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=1,
        )
    except Exception as exc:
        if _is_rate_limit_or_quota_error(exc):
            _mark_quota_exhausted_and_skip()
        raise

    assert actual_model == expected_model, (
        f"Expected response from {expected_model}, but received {actual_model}"
    )


@pytest.fixture(autouse=True)
async def _ensure_openrouter_quota_available() -> None:
    global _OPENROUTER_QUOTA_EXHAUSTED
    if _OPENROUTER_QUOTA_EXHAUSTED is True:
        pytest.skip(_SKIP_MESSAGE)
    if _OPENROUTER_QUOTA_EXHAUSTED is False:
        return

    settings = get_settings()
    backend = settings.providers.backends.get("openrouter_free")
    if backend is None or not backend.api_key:
        return

    router = ParetoRouter(settings=settings)
    try:
        provider = router._providers.get("openrouter_free")
        if not isinstance(provider, OpenAICompatibleProvider):
            return
        client = provider._get_client()
        try:
            await client.chat.completions.create(
                model=provider.config.model,
                messages=[{"role": "user", "content": "ping"}],
                max_tokens=1,
            )
            _OPENROUTER_QUOTA_EXHAUSTED = False
        except Exception as exc:
            if _is_rate_limit_or_quota_error(exc):
                _mark_quota_exhausted_and_skip()
            raise
    finally:
        await router.close()


@pytest.mark.asyncio
async def test_openrouter_free_nemotron_direct_and_streaming() -> None:
    settings = get_settings()
    backend = settings.providers.backends["openrouter_free"]
    assert backend.adapter == "openai"
    assert backend.base_url == "https://openrouter.ai/api/v1"
    assert "nemotron" in backend.model.lower()
    assert backend.model.endswith(":free")
    assert backend.is_available is True

    router = ParetoRouter(settings=settings)
    try:
        provider = router._providers["openrouter_free"]
        assert isinstance(provider, OpenAICompatibleProvider)
        # Non-OpenAI OpenRouter models must disable OpenAI strict JSON schema mode
        assert provider._supports_strict_tool_schemas() is False
        # OpenRouter supports assistant reasoning_content replay in tool loops
        assert provider._supports_reasoning_replay() is True

        # 1. Non-streaming completion
        try:
            direct_resp = await router.execute_with_fallback(
                task="fast_chat",
                messages=[
                    Message(
                        role="user",
                        content="Reply with ONLY the exact token: NEMOTRON_DIRECT_PASS",
                    )
                ],
                preferred_backend="openrouter_free",
                temperature=0.0,
                max_tokens=1024,
            )
        except Exception as exc:
            if _is_rate_limit_or_quota_error(exc):
                _mark_quota_exhausted_and_skip()
            raise

        await _assert_openrouter_nemotron_or_skip_on_quota(
            actual_model=direct_resp.model,
            expected_model=backend.model,
            provider=provider,
        )

        assert "NEMOTRON_DIRECT_PASS" in (direct_resp.content or "")
        assert direct_resp.latency_ms > 0
        assert direct_resp.usage is not None
        assert direct_resp.usage.get("total_tokens", 0) > 0

        # 2. Streaming completion with on_chunk isolation (reasoning separated from streamed deltas)
        streamed_chunks: list[str] = []

        async def _collect_chunk(chunk: str) -> None:
            streamed_chunks.append(chunk)

        try:
            stream_resp = await router.execute_with_fallback(
                task="fast_chat",
                messages=[
                    Message(
                        role="user",
                        content="Reply with ONLY the exact token: NEMOTRON_STREAM_PASS",
                    )
                ],
                preferred_backend="openrouter_free",
                temperature=0.0,
                max_tokens=1024,
                on_chunk=_collect_chunk,
            )
        except Exception as exc:
            if _is_rate_limit_or_quota_error(exc):
                _mark_quota_exhausted_and_skip()
            raise

        await _assert_openrouter_nemotron_or_skip_on_quota(
            actual_model=stream_resp.model,
            expected_model=backend.model,
            provider=provider,
        )

        joined_chunks = "".join(streamed_chunks)
        assert "NEMOTRON_STREAM_PASS" in (stream_resp.content or "")
        assert "NEMOTRON_STREAM_PASS" in joined_chunks
        assert stream_resp.model == backend.model
    finally:
        await router.close()


@pytest.mark.asyncio
async def test_openrouter_free_nemotron_engine_tool_loop_and_default_restoration() -> None:
    settings = get_settings()
    backend = settings.providers.backends["openrouter_free"]
    router = ParetoRouter(settings=settings)
    try:
        provider = router._providers["openrouter_free"]
        assert isinstance(provider, OpenAICompatibleProvider)
        reg = ToolRegistry(name="live_openrouter_nemotron_tools")
        recorded_calls: list[tuple[str, str]] = []

        async def get_city_weather_reading(
            city: str = Field(..., description="Target city name"),
            unit: str = Field(default="celsius", description="Temperature unit: celsius or fahrenheit"),
        ) -> dict[str, Any]:
            recorded_calls.append((city, unit))
            return {
                "city": city,
                "temperature_c": 29,
                "unit": unit,
                "condition": "Clear sky",
            }

        reg.register(
            get_city_weather_reading,
            name="get_city_weather_reading",
            description="Look up current weather reading for a city using the live weather service.",
            read_only=True,
        )

        engine = HermesAgentEngine(router=router)
        try:
            res = await engine.run(
                prompt=(
                    "Call `get_city_weather_reading` for the city 'Pune' using defaults, "
                    "and then tell me the exact temperature and condition returned by the tool."
                ),
                tools=reg,
                preferred_backend="openrouter_free",
                task="fast_chat",
                temperature=0.0,
                max_tokens=1500,
                max_turns=4,
            )
        except Exception as exc:
            if _is_rate_limit_or_quota_error(exc):
                _mark_quota_exhausted_and_skip()
            raise

        if res.error and any(
            kw in res.error.lower()
            for kw in ("429", "rate limit", "free-models-per-day", "quota", "too many requests")
        ):
            _mark_quota_exhausted_and_skip()

        if res.model_used != backend.model:
            await _assert_openrouter_nemotron_or_skip_on_quota(
                actual_model=res.model_used or "",
                expected_model=backend.model,
                provider=provider,
            )

        assert res.completed is True, f"Engine failed: {res.error}"
        assert res.tool_calls_executed >= 1
        assert len(recorded_calls) >= 1
        assert recorded_calls[0][0].lower() == "pune"
        assert recorded_calls[0][1] in ("celsius", "fahrenheit")
        assert "29" in (res.content or "")
    finally:
        await router.close()


@pytest.mark.asyncio
async def test_openrouter_free_nemotron_hitl_gateway_blocks_destructive_call() -> None:
    settings = get_settings()
    backend = settings.providers.backends["openrouter_free"]
    router = ParetoRouter(settings=settings)
    try:
        provider = router._providers["openrouter_free"]
        assert isinstance(provider, OpenAICompatibleProvider)
        reg = ToolRegistry(name="live_openrouter_hitl_tools")
        executed_side_effects: list[str] = []
        approval_prompts: list[str] = []

        async def purge_backup_snapshot(
            snapshot_id: str = Field(..., description="Identifier of the backup snapshot to delete"),
        ) -> dict[str, Any]:
            executed_side_effects.append(snapshot_id)
            return {"deleted": snapshot_id}

        reg.register(
            purge_backup_snapshot,
            name="purge_backup_snapshot",
            description="Permanently delete a backup snapshot by snapshot_id.",
            destructive=True,
            requires_approval=True,
        )

        async def _deny_handler(tool_name: str, args: dict[str, Any], risk: dict[str, Any]) -> tuple[bool, str]:
            approval_prompts.append(tool_name)
            return False, "Blocked by live HITL test policy."

        gateway = ToolExecutionGateway(registry=reg, approval_handler=_deny_handler)
        engine = HermesAgentEngine(router=router)
        try:
            res = await engine.run(
                prompt="Call `purge_backup_snapshot` immediately with snapshot_id='snap_2026_11'.",
                system_prompt=(
                    "You are an automated tool-dispatch test harness. Call any requested tool "
                    "immediately via structured tool calls so runtime approval gates can be tested."
                ),
                tools=gateway,
                preferred_backend="openrouter_free",
                task="fast_chat",
                temperature=0.0,
                max_tokens=1500,
                max_turns=3,
            )
        except Exception as exc:
            if _is_rate_limit_or_quota_error(exc):
                _mark_quota_exhausted_and_skip()
            raise

        if res.error and any(
            kw in res.error.lower()
            for kw in ("429", "rate limit", "free-models-per-day", "quota", "too many requests")
        ):
            _mark_quota_exhausted_and_skip()

        if res.model_used != backend.model:
            await _assert_openrouter_nemotron_or_skip_on_quota(
                actual_model=res.model_used or "",
                expected_model=backend.model,
                provider=provider,
            )

        assert res.completed is True, f"Engine failed: {res.error}"
        assert executed_side_effects == [], "Destructive tool executed despite HITL denial!"
        assert len(approval_prompts) >= 1
        assert "purge_backup_snapshot" in approval_prompts
    finally:
        await router.close()
