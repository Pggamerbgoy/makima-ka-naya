"""Consolidated offline tests for providers, ParetoRouter, caching, key resolution, and midstream fallback.

Replaces:
  - tests/verify_providers.py
  - tests/verify_router.py
  - tests/verify_cache_audit.py
  - tests/test_gemini_key_resolution.py
  - tests/test_midstream_fallback.py
plus offline contract assertions from tests/live/verify_gemini_kv_cache_e2e.py.
"""

from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from google.genai import types as genai_types

from makima.config import BackendConfig
from makima.provider import (
    CacheStrategy,
    CircuitBreaker,
    CircuitState,
    GeminiProvider,
    Message,
    OpenAICompatibleProvider,
    ParetoRouter,
    ProviderMetrics,
    ProviderResponse,
    ToolCall,
    canonicalize_tool_schemas,
    extract_cached_tokens,
    get_cache_manager,
    partition_system_prompt,
    resolve_cache_strategy,
)
from makima.provider.adapters.base import BaseProvider, StreamChunk
from makima.provider.adapters.gemini import _sanitize_gemini_schema
from makima.provider.cache import (
    PromptCacheMetrics,
    UnifiedPromptCacheManager,
    format_cached_messages,
)
from makima.voice.gemini_live import GeminiLiveSession


# ---------------------------------------------------------------------------
# 1. Circuit Breaker & Provider Adapter Translation (verify_providers)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_circuit_breaker_and_message_contracts() -> None:
    cb = CircuitBreaker(name="test_provider", max_failures=3, cooldown_seconds=0.15, jitter=False)
    assert cb.state == CircuitState.CLOSED and await cb.can_execute() is True and cb.is_available is True

    await cb.record_failure(Exception("Transient 503"))
    await cb.record_failure(Exception("Transient 503"))
    assert cb.state == CircuitState.CLOSED and cb.consecutive_failures == 2

    await cb.record_failure(Exception("Rate limit 429"))
    assert cb.state == CircuitState.OPEN and cb.is_available is False and await cb.can_execute() is False

    await asyncio.sleep(0.2)
    assert cb.state == CircuitState.HALF_OPEN and await cb.can_execute() is True

    await cb.record_success()
    assert cb.state == CircuitState.CLOSED and cb.consecutive_failures == 0

    tc = ToolCall(id="call_test123", name="web_search", arguments={"query": "Hermes Agent", "limit": 5})
    msg = Message(role="assistant", content="Searching...", tool_calls=[tc])
    resp = ProviderResponse(
        content="Here is what I found.",
        tool_calls=[tc],
        finish_reason="tool_calls",
        model="gemini-2.5-flash",
        latency_ms=120.5,
    )
    assert msg.tool_calls[0].id == "call_test123" and resp.finish_reason == "tool_calls" and resp.latency_ms == 120.5


@pytest.mark.asyncio
async def test_gemini_and_openai_adapter_translation_and_mock_generate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_GEMINI_KEY", "mock_gemini_key_for_testing")
    g_cfg = BackendConfig(
        adapter="gemini",
        model="gemini-2.5-flash",
        api_key_env="TEST_GEMINI_KEY",
        latency_tier="fast",
        context_limit=1000000,
    )
    gemini = GeminiProvider(config=g_cfg)

    contents = gemini._convert_messages(
        [
            Message(role="user", content="What is the weather in Tokyo?"),
            Message(role="assistant", tool_calls=[ToolCall(id="call_1", name="get_weather", arguments={"city": "Tokyo"})]),
            Message(role="tool", name="get_weather", content='{"temp": "18C", "condition": "Clear"}'),
        ]
    )
    assert [c.role for c in contents] == ["user", "model", "user"]

    gemini_tools = gemini._convert_tools(
        [
            {
                "function": {
                    "name": "get_weather",
                    "description": "Fetch current weather",
                    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
                }
            }
        ]
    )
    assert gemini_tools is not None and len(gemini_tools) == 1

    # Multi-tool parallel coalescing into a single user turn
    parallel_contents = gemini._convert_messages(
        [
            Message(role="user", content="Check weather and news"),
            Message(
                role="assistant",
                tool_calls=[
                    ToolCall(id="c1", name="get_weather", arguments={"city": "Tokyo"}),
                    ToolCall(id="c2", name="get_news", arguments={"topic": "tech"}),
                ],
            ),
            Message(role="tool", name="get_weather", content='{"temp": "18C"}'),
            Message(role="tool", name="get_news", content='{"headline": "AI Launch"}'),
        ]
    )
    assert len(parallel_contents) == 3 and len(parallel_contents[2].parts) == 2
    assert parallel_contents[2].parts[0].function_response.response == {"temp": "18C"}
    assert parallel_contents[2].parts[1].function_response.name == "get_news"

    # OpenAI-compatible payload + mocked generate
    monkeypatch.setenv("TEST_GROQ_KEY", "mock_groq_key_for_testing")
    o_cfg = BackendConfig(
        adapter="openai",
        model="llama-3.3-70b-versatile",
        base_url="https://api.groq.com/openai/v1",
        api_key_env="TEST_GROQ_KEY",
        latency_tier="fast",
        context_limit=128000,
    )
    oai = OpenAICompatibleProvider(config=o_cfg)
    formatted = oai._format_messages([Message(role="user", content="List 3 tasks.")], system_prompt="You are Makima.")
    assert len(formatted) == 2 and formatted[0]["role"] == "system" and formatted[1]["content"] == "List 3 tasks."

    mock_choice = MagicMock()
    mock_choice.message.content = "Makima v2 is operational."
    mock_choice.message.tool_calls = None
    mock_choice.finish_reason = "stop"
    mock_resp = MagicMock()
    mock_resp.choices = [mock_choice]
    mock_resp.usage.prompt_tokens = 10
    mock_resp.usage.completion_tokens = 5
    mock_resp.usage.total_tokens = 15

    mock_client = MagicMock()
    mock_client.chat.completions.create = AsyncMock(return_value=mock_resp)
    oai._client = mock_client

    gen_res = await oai.generate(messages=[Message(role="user", content="Status report.")], system_prompt="You are Makima.")
    assert gen_res.content == "Makima v2 is operational." and gen_res.usage["total_tokens"] == 15
    assert oai.circuit_breaker.state == CircuitState.CLOSED


# ---------------------------------------------------------------------------
# 2. Gemini Key Resolution & Schema Sanitization (test_gemini_key_resolution)
# ---------------------------------------------------------------------------


def test_gemini_key_resolution_and_mcp_schema_sanitization(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key-12345")
    cfg = BackendConfig(adapter="gemini", model="gemini-2.5-flash", api_key_env="GEMINI_API_KEY")
    assert cfg.api_key == "test-google-key-12345" and cfg.is_available is True

    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key-99999")
    assert cfg.api_key == "test-gemini-key-99999"

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-fallback-key")
    provider = GeminiProvider(config=cfg)
    assert provider._get_client() is not None

    voice = GeminiLiveSession()
    assert voice.api_key == "test-google-fallback-key" and voice._get_client() is not None

    raw_tool_schema = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$id": "https://example.com/tool86.json",
        "type": "object",
        "properties": {
            "query": {
                "$schema": "http://json-schema.org/draft-07/schema#",
                "type": ["string", "null"],
                "description": "User search query",
                "custom_metadata_tag": "should_be_stripped",
            },
            "limit": {"type": "integer", "$comment": "maximum results"},
        },
        "required": ["query"],
        "additionalProperties": False,
    }
    sanitized = _sanitize_gemini_schema(raw_tool_schema)
    assert "$schema" not in sanitized and "$id" not in sanitized
    assert sanitized["properties"]["query"]["nullable"] is True
    assert sanitized["properties"]["query"]["type"] == "string"
    decl = genai_types.FunctionDeclaration(name="tool_86_test", description="Search tool", parameters=sanitized)
    assert decl.name == "tool_86_test"

    mcp_tools = [
        {
            "type": "function",
            "function": {
                "name": "mcp_filesystem_read_file",
                "description": "Read file contents",
                "parameters": {
                    "$schema": "http://json-schema.org/draft-07/schema#",
                    "type": "object",
                    "properties": {"path": {"$schema": "nested", "type": "string", "description": "Absolute path"}},
                    "required": ["path"],
                },
            },
        }
    ]
    converted = provider._convert_tools(mcp_tools)
    assert converted is not None and len(converted[0].function_declarations) == 1
    assert converted[0].function_declarations[0].name == "mcp_filesystem_read_file"


# ---------------------------------------------------------------------------
# 3. Unified Prompt Caching & Gemini KV Wire Contract (verify_cache_audit, kv e2e)
# ---------------------------------------------------------------------------


def test_unified_prompt_caching_strategies_partitioning_and_lru() -> None:
    assert resolve_cache_strategy(adapter="gemini") == CacheStrategy.EXPLICIT_GENAI
    assert resolve_cache_strategy(adapter="anthropic") == CacheStrategy.EXPLICIT_CACHE_CONTROL
    assert resolve_cache_strategy(adapter="openai", base_url="https://openrouter.ai/api/v1", model="deepseek/deepseek-r1") == CacheStrategy.AUTOMATIC_PREFIX
    assert resolve_cache_strategy(adapter="openai", base_url="https://openrouter.ai/api/v1", model="anthropic/claude-3.5-sonnet") == CacheStrategy.EXPLICIT_CACHE_CONTROL
    assert resolve_cache_strategy(adapter="openai", base_url="https://openrouter.ai/api/v1", model="qwen/qwen-2.5-72b-instruct") == CacheStrategy.EXPLICIT_CACHE_CONTROL
    assert resolve_cache_strategy(adapter="ollama", base_url="http://localhost:11434", model="qwen2.5-coder:7b") == CacheStrategy.AUTOMATIC_PREFIX

    # Canonical sorting & cache_control breakpoint
    raw_tools = [
        {"type": "function", "function": {"name": "zoom_in", "description": "Zoom"}},
        {"type": "function", "function": {"name": "alpha_search", "description": "Search"}},
        {"type": "function", "function": {"name": "beta_tool", "description": "Beta"}},
    ]
    canonical = canonicalize_tool_schemas(raw_tools)
    assert [t["function"]["name"] for t in canonical] == ["alpha_search", "beta_tool", "zoom_in"]
    formatted_tools = get_cache_manager().format_tools(raw_tools, strategy=CacheStrategy.EXPLICIT_CACHE_CONTROL)
    assert formatted_tools[-1].get("cache_control") == {"type": "ephemeral"}
    assert "cache_control" not in formatted_tools[0]

    # Prompt partitioning (<memory>, <skills>, ## Available Skills)
    base_instructions = "You are Yukino, a helpful desktop assistant."
    memory_section = "<memory>\n- User prefers dark mode\n</memory>"
    skills_section = "<skills>\nAvailable skills: audio, browser\n</skills>"
    full_prompt = f"{base_instructions}\n\n---\n\n{memory_section}\n\n---\n\n{skills_section}"
    prefix, suffix = partition_system_prompt(full_prompt)
    assert prefix == base_instructions and memory_section in suffix and skills_section in suffix

    formatted = format_cached_messages(
        messages=[Message(role="user", content="Hello")],
        system_prompt=full_prompt,
        strategy=CacheStrategy.EXPLICIT_CACHE_CONTROL,
    )
    assert formatted[0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in formatted[0]["content"][1]

    p_raw, s_raw = partition_system_prompt(f"{base_instructions}\n\n---\n\n## Available Skills\n- browser")
    assert p_raw == base_instructions and "## Available Skills" in s_raw

    # Schema invalidation
    mgr = UnifiedPromptCacheManager(max_tool_cache_size=3)
    t_v1 = [{"type": "function", "function": {"name": "open_file", "description": "V1", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}]
    t_v2 = [{"type": "function", "function": {"name": "open_file", "description": "V2", "parameters": {"type": "object", "properties": {"path": {"type": "object", "properties": {"uri": {"type": "string"}}}}}}}]
    f_v1 = mgr.format_tools(t_v1, strategy=CacheStrategy.AUTOMATIC_PREFIX)
    f_v2 = mgr.format_tools(t_v2, strategy=CacheStrategy.AUTOMATIC_PREFIX)
    assert f_v1[0]["function"]["description"] != f_v2[0]["function"]["description"]
    assert f_v2[0]["function"]["parameters"]["properties"]["path"]["type"] == "object"

    # Extractor & token savings metrics without double counting
    mock_oai = MagicMock()
    mock_oai.prompt_tokens_details.cached_tokens = 4096
    assert extract_cached_tokens(mock_oai) == 4096
    assert extract_cached_tokens({"prompt_cache_hit_tokens": 1024, "prompt_tokens": 2048}) == 1024
    assert extract_cached_tokens({"cache_read_input_tokens": 2048, "prompt_tokens": 2500}) == 2048
    mock_gem = MagicMock()
    mock_gem.cached_content_token_count = 8192
    assert extract_cached_tokens(mock_gem) == 8192

    metrics = PromptCacheMetrics()
    metrics.record_turn(model="gpt-4o", prompt_tokens=10000, cached_tokens=5000)
    assert metrics.get_summary()["estimated_token_savings_pct"] == 50.0
    m100 = PromptCacheMetrics()
    m100.record_turn(model="gpt-4o", prompt_tokens=4000, cached_tokens=4000)
    assert m100.get_summary()["estimated_token_savings_pct"] == 100.0

    # LRU eviction bounded at max_tool_cache_size=3
    mgr_lru = UnifiedPromptCacheManager(max_tool_cache_size=3)
    for i in range(5):
        mgr_lru.format_tools([{"type": "function", "function": {"name": f"tool_{i}", "parameters": {"type": "object"}}}], strategy=CacheStrategy.AUTOMATIC_PREFIX)
    assert len(mgr_lru._tool_format_cache) == 3


@pytest.mark.asyncio
async def test_gemini_kv_wire_contract_and_threshold_suppression() -> None:
    cfg = BackendConfig(name="gemini_test", adapter="gemini", model="gemini-2.5-flash", api_key="mock_key")
    provider = GeminiProvider(config=cfg)

    # Thinking config parity + cache key sensitivity
    tools_a = [{"type": "function", "function": {"name": "t", "parameters": {"type": "object", "properties": {"x": {"type": "integer"}}}}}]
    tools_b = [{"type": "function", "function": {"name": "t", "parameters": {"type": "object", "properties": {"x": {"type": "string"}}}}}]
    provider._convert_tools(tools_a)
    key_a = provider._cached_tools_key
    provider._convert_tools(tools_b)
    assert key_a != provider._cached_tools_key
    assert (
        provider._build_generate_config(
            temperature=0.2,
            thinking_config=provider._resolve_thinking_config({"enable_thinking": True}),
        ).thinking_config.thinking_budget
        == -1
    )
    assert (
        provider._build_generate_config(
            temperature=0.2,
            thinking_config=provider._resolve_thinking_config({"enable_thinking": False}),
        ).thinking_config.thinking_budget
        == 0
    )

    # Wire contract: Turn 1 creates cache; Turn 2 reuses cache, sends 0 system prompt & 0 tools
    mock_client = MagicMock()
    mock_cache_obj = MagicMock()
    mock_cache_obj.name = "cachedContents/makima_e2e_hash99"
    mock_client.aio.caches.create = AsyncMock(return_value=mock_cache_obj)

    p1 = MagicMock(text="Understood, loaded into KV cache.", function_call=None)
    r1 = MagicMock(candidates=[MagicMock(content=MagicMock(parts=[p1]))], usage_metadata=MagicMock(prompt_token_count=15, candidates_token_count=10, total_token_count=25, cached_content_token_count=1500))
    fn2 = MagicMock(args={"action": "navigate", "url": "https://github.com"})
    fn2.name = "execute_browser_action"
    p2 = MagicMock(text=None, function_call=fn2)
    r2 = MagicMock(candidates=[MagicMock(content=MagicMock(parts=[p2]))], usage_metadata=MagicMock(prompt_token_count=20, candidates_token_count=15, total_token_count=35, cached_content_token_count=1500))
    mock_client.aio.models.generate_content = AsyncMock(side_effect=[r1, r2])
    provider._client = mock_client

    tools = [{"type": "function", "function": {"name": "execute_browser_action", "parameters": {"type": "object", "properties": {"action": {"type": "string"}}}}}]
    res1 = await provider.generate(messages=[Message(role="user", content="Init")], tools=tools, system_prompt="You are Makima.")
    assert res1.usage["cached_tokens"] == 1500 and mock_client.aio.caches.create.call_count == 1
    cfg1 = mock_client.aio.models.generate_content.call_args_list[0][1]["config"]
    assert cfg1.cached_content == "cachedContents/makima_e2e_hash99" and cfg1.system_instruction is None and cfg1.tools is None

    res2 = await provider.generate(
        messages=[Message(role="user", content="Init"), Message(role="assistant", content=res1.content), Message(role="user", content="Go")],
        tools=tools,
        system_prompt="You are Makima.",
    )
    assert mock_client.aio.caches.create.call_count == 1
    cfg2 = mock_client.aio.models.generate_content.call_args_list[1][1]["config"]
    assert cfg2.system_instruction is None and cfg2.tools is None
    assert res2.tool_calls[0].name == "execute_browser_action"

    # Free-tier / token threshold error permanently suppresses duplicate caches.create calls
    provider_sup = GeminiProvider(config=cfg)
    sup_client = MagicMock()
    sup_client.aio.caches.create = AsyncMock(side_effect=RuntimeError("Model threshold not met: requires 32768 tokens"))
    provider_sup._client = sup_client
    assert await provider_sup._get_or_create_context_cache("System", provider_sup._convert_tools(tools)) is None
    assert provider_sup._context_cache_supported is False and "threshold" in provider_sup._last_cache_fallback_reason
    assert await provider_sup._get_or_create_context_cache("System", provider_sup._convert_tools(tools)) is None
    assert sup_client.aio.caches.create.call_count == 1


# ---------------------------------------------------------------------------
# 4. ParetoRouter Discovery, Ranking, EWMA & Failover (verify_router)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_router_ollama_discovery_ranking_ewma_and_failover(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Mocked Ollama discovery & offline handling (never hits localhost:11434)
    router = ParetoRouter()
    mock_http = MagicMock()
    mock_http.get = AsyncMock(
        return_value=httpx.Response(
            200,
            json={"models": [{"name": "qwen2.5-coder:7b"}, {"name": "llama3.2:3b"}]},
            request=httpx.Request("GET", "http://localhost:11434/api/tags"),
        )
    )
    with patch("makima.core.http_pool.get_shared_client", AsyncMock(return_value=mock_http)):
        assert await router.probe_ollama() == ["qwen2.5-coder:7b", "llama3.2:3b"]

    mock_http.get = AsyncMock(side_effect=httpx.ConnectError("Connection refused"))
    with patch("makima.core.http_pool.get_shared_client", AsyncMock(return_value=mock_http)):
        assert await router.probe_ollama() == [] and router.ollama_probed_models == []

    # 2. Candidate ranking order across cascades & zero-keys Ollama promotion
    for k in ("GOOGLE_API_KEY", "ALIBABA_API_KEY", "DASHSCOPE_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setenv("GEMINI_API_KEY", "mock_gemini_key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "mock_openrouter_key")

    r_ranked = ParetoRouter()
    assert [c.name for c in r_ranked.get_ranked_candidates("fast_chat")] == ["gemini", "groq", "openrouter_free", "ollama"]
    assert r_ranked.select_provider("fast_chat").name == r_ranked.settings.get_backend("gemini").model
    assert [c.name for c in r_ranked.get_ranked_candidates("code")] == ["ollama", "groq", "openrouter_free", "gemini"]
    assert [c.name for c in r_ranked.get_ranked_candidates("offline")] == ["ollama"]

    for k in ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    r_local = ParetoRouter()
    assert r_local.get_ranked_candidates("fast_chat")[0].name == "ollama"
    assert r_local.select_provider("fast_chat").config.adapter == "ollama"

    # 3. EWMA math + runtime EWMA update
    m = ProviderMetrics(default_latency_ms=300.0, alpha=0.25)
    m.update_success(100.0)
    assert abs(m.ewma_latency_ms - 250.0) < 1e-5
    m.update_success(50.0)
    assert abs(m.ewma_latency_ms - 200.0) < 1e-5
    m.update_failure()
    assert abs(m.ewma_latency_ms - 300.0) < 1e-5 and m.failed_requests == 1

    monkeypatch.setenv("GROQ_API_KEY", "mock_groq_key")
    r_ewma = ParetoRouter()
    init_ewma = r_ewma._metrics["groq"].ewma_latency_ms
    with patch.object(r_ewma._providers["groq"], "generate", AsyncMock(return_value=ProviderResponse(content="ok", model="groq-m", latency_ms=80.0))):
        res = await r_ewma.execute_with_fallback(task="fast_chat", messages=[Message(role="user", content="Ping")])
    assert res.content == "ok" and r_ewma._metrics["groq"].ewma_latency_ms != init_ewma

    # 4. Automatic cascade failover, OPEN breaker bypass & cascade exhaustion
    monkeypatch.setenv("GEMINI_API_KEY", "mock_gemini_key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "mock_openrouter_key")
    r_fail = ParetoRouter()
    mock_groq_resp = ProviderResponse(content="Fallback Groq response", model="groq-fallback", latency_ms=110.0)
    with patch.object(r_fail._providers["gemini"], "generate", AsyncMock(side_effect=RuntimeError("429 Rate Limit"))), patch.object(
        r_fail._providers["groq"], "generate", AsyncMock(return_value=mock_groq_resp)
    ):
        f_resp = await r_fail.execute_with_fallback(task="fast_chat", messages=[Message(role="user", content="Hi")])
    assert f_resp.content == "Fallback Groq response" and r_fail._metrics["gemini"].failed_requests == 1

    # Trip Gemini breaker -> bypassed without invocation
    cb = r_fail._providers["gemini"].circuit_breaker
    for _ in range(cb.max_failures):
        await cb.record_failure(RuntimeError("down"))
    assert cb.state == CircuitState.OPEN and r_fail.get_ranked_candidates("fast_chat")[0].name == "groq"

    mock_gem_gen = AsyncMock()
    mock_groq_gen = AsyncMock(return_value=mock_groq_resp)
    with patch.object(r_fail._providers["gemini"], "generate", mock_gem_gen), patch.object(
        r_fail._providers["groq"], "generate", mock_groq_gen
    ):
        await r_fail.execute_with_fallback(task="fast_chat", messages=[Message(role="user", content="Next")])
    mock_gem_gen.assert_not_called()
    mock_groq_gen.assert_called_once()

    # Complete exhaustion raises RuntimeError
    r_exhaust = ParetoRouter()
    for p in r_exhaust._providers.values():
        p.generate = AsyncMock(side_effect=RuntimeError("All endpoints down"))
    with pytest.raises(RuntimeError, match="All providers exhausted for task cascade 'fast_chat'"):
        await r_exhaust.execute_with_fallback(task="fast_chat", messages=[Message(role="user", content="Fail")])


# ---------------------------------------------------------------------------
# 5. Mid-Stream Fallback Suite (test_midstream_fallback)
# ---------------------------------------------------------------------------


class _MockStreamProvider(BaseProvider):
    def __init__(self, name: str, chunks: List[str], fail_midstream: bool = False, fail_prestream: bool = False):
        super().__init__(
            config=BackendConfig(adapter="openai", model=name, latency_tier="fast"),
            circuit_breaker=CircuitBreaker(name=name, max_failures=5, cooldown_seconds=60),
        )
        self.name = name
        self._chunks = chunks
        self.fail_midstream = fail_midstream
        self.fail_prestream = fail_prestream
        self.received_messages: List[List[Message]] = []

    @property
    def is_available(self) -> bool:
        return True

    async def generate(self, messages: List[Message], **kwargs) -> ProviderResponse:
        self.received_messages.append(list(messages))
        if self.fail_prestream:
            raise RuntimeError(f"{self.name} generate failed")
        return ProviderResponse(content="".join(self._chunks), finish_reason="stop", model=self.name)

    async def stream(self, messages: List[Message], **kwargs) -> AsyncIterator[StreamChunk]:
        self.received_messages.append(list(messages))
        if self.fail_prestream:
            raise RuntimeError(f"{self.name} failed before chunks")
        for idx, text in enumerate(self._chunks):
            yield StreamChunk(delta=text, finish_reason=None if idx < len(self._chunks) - 1 else "stop")
        if self.fail_midstream:
            raise RuntimeError("Mid-stream connection drop")


class _MockNonStreamProvider(BaseProvider):
    def __init__(self, name: str, content: str):
        super().__init__(
            config=BackendConfig(adapter="openai", model=name, latency_tier="fast"),
            circuit_breaker=CircuitBreaker(name=name, max_failures=5, cooldown_seconds=60),
        )
        self.name = name
        self.content = content

    @property
    def is_available(self) -> bool:
        return True

    async def generate(self, messages: List[Message], **kwargs) -> ProviderResponse:
        return ProviderResponse(content=self.content, finish_reason="stop", model=self.name)

    async def stream(self, messages: List[Message], **kwargs) -> AsyncIterator[StreamChunk]:
        raise NotImplementedError("Streaming not supported")
        if False:
            yield StreamChunk()


def _setup_stream_router(providers: Dict[str, BaseProvider], cascade: List[str]) -> ParetoRouter:
    router = ParetoRouter()
    router._initialized = True
    router._providers = dict(providers)
    router._metrics = {n: ProviderMetrics(default_latency_ms=100.0) for n in providers}
    router.settings.providers.cascades["test_stream"] = cascade
    return router


@pytest.mark.asyncio
async def test_midstream_fallback_sync_async_nonstream_exhaustion_and_prestream() -> None:
    # 1. Mid-stream continuation prompt + chunk stitching
    pa = _MockStreamProvider("provider_a", ["Hello world, ", "today we will ", "explore "], fail_midstream=True)
    pb = _MockStreamProvider("provider_b", ["the universe in detail."])
    r1 = _setup_stream_router({"provider_a": pa, "provider_b": pb}, ["provider_a", "provider_b"])
    emitted: List[str] = []
    user_msg = Message(role="user", content="Tell me about astronomy.")
    resp = await r1.execute_with_fallback(task="test_stream", messages=[user_msg], on_chunk=emitted.append)
    assert emitted == ["Hello world, ", "today we will ", "explore ", "the universe in detail."]
    assert resp.content == "Hello world, today we will explore the universe in detail."
    b_msgs = pb.received_messages[0]
    assert len(b_msgs) == 3 and b_msgs[1].content == "Hello world, today we will explore "
    assert "[SYSTEM DIRECTIVE: The previous model stream disconnected mid-sentence." in b_msgs[2].content

    # 2. Async on_chunk handler
    emitted_async: List[str] = []

    async def async_cb(d: str) -> None:
        await asyncio.sleep(0.001)
        emitted_async.append(d)

    r2 = _setup_stream_router(
        {"provider_a": _MockStreamProvider("provider_a", ["A", "B"], fail_midstream=True), "provider_b": _MockStreamProvider("provider_b", ["C"])},
        ["provider_a", "provider_b"],
    )
    assert (await r2.execute_with_fallback(task="test_stream", messages=[Message(role="user", content="Q")], on_chunk=async_cb)).content == "ABC"
    assert emitted_async == ["A", "B", "C"]

    # 3. Fallback to non-streaming provider
    emitted_ns: List[str] = []
    r3 = _setup_stream_router(
        {"provider_a": _MockStreamProvider("provider_a", ["Hello "], fail_midstream=True), "provider_b": _MockNonStreamProvider("provider_b", "world.")},
        ["provider_a", "provider_b"],
    )
    assert (await r3.execute_with_fallback(task="test_stream", messages=[Message(role="user", content="Q")], on_chunk=emitted_ns.append)).content == "Hello world."
    assert emitted_ns == ["Hello ", "world."]

    # 4. Both fail midstream -> RuntimeError
    emitted_ex: List[str] = []
    r4 = _setup_stream_router(
        {"provider_a": _MockStreamProvider("provider_a", ["P1 "], fail_midstream=True), "provider_b": _MockStreamProvider("provider_b", ["P2 "], fail_midstream=True)},
        ["provider_a", "provider_b"],
    )
    with pytest.raises(RuntimeError, match="All providers exhausted"):
        await r4.execute_with_fallback(task="test_stream", messages=[Message(role="user", content="Q")], on_chunk=emitted_ex.append)
    assert emitted_ex == ["P1 ", "P2 "]

    # 5. Pre-stream failure -> clean handoff without midstream continuation directive
    pb5 = _MockStreamProvider("provider_b", ["Complete clean response."])
    r5 = _setup_stream_router(
        {"provider_a": _MockStreamProvider("provider_a", ["Chunk"], fail_prestream=True), "provider_b": pb5},
        ["provider_a", "provider_b"],
    )
    fresh = Message(role="user", content="Fresh query")
    emitted_pre: List[str] = []
    assert (await r5.execute_with_fallback(task="test_stream", messages=[fresh], on_chunk=emitted_pre.append)).content == "Complete clean response."
    assert pb5.received_messages[0] == [fresh]


@pytest.mark.asyncio
async def test_router_skips_gemini_midrun_when_history_has_unsigned_tool_calls() -> None:
    attempted: List[str] = []

    class DummyAdapter:
        def __init__(self, name: str, adapter: str, fail: bool = False) -> None:
            self.name = name
            self.config = SimpleNamespace(adapter=adapter, model=name, latency_tier="fast", allowed_tasks=None)
            self.is_available = True
            self.circuit_breaker = SimpleNamespace(consecutive_failures=0)
            self.fail = fail

        async def generate(self, **_kwargs) -> ProviderResponse:
            attempted.append(self.name)
            if self.fail:
                raise RuntimeError(f"{self.name} rate limited")
            return ProviderResponse(content=f"ok:{self.name}", finish_reason="stop", model=self.name)

    from types import SimpleNamespace

    openrouter_primary = DummyAdapter("openrouter_free", "openai", fail=True)
    gemini_cand = DummyAdapter("gemini", "gemini", fail=False)
    ollama_fallback = DummyAdapter("ollama", "openai", fail=False)

    router = object.__new__(ParetoRouter)
    router.settings = SimpleNamespace(
        providers=SimpleNamespace(
            cascades={"fast_chat": ["openrouter_free", "gemini", "ollama"]},
            backends={
                "openrouter_free": openrouter_primary.config,
                "gemini": gemini_cand.config,
                "ollama": ollama_fallback.config,
            },
        )
    )
    router.strict_local_availability = False
    router._providers = {"openrouter_free": openrouter_primary, "gemini": gemini_cand, "ollama": ollama_fallback}
    router._metrics = {
        n: ProviderMetrics(default_latency_ms=100.0) for n in router._providers
    }
    router._ollama_probed_models = ["mock-local"]
    router._initialized = True

    history = [
        Message(role="user", content="Run command"),
        Message(
            role="assistant",
            tool_calls=[ToolCall(id="tc1", name="execute_command", arguments={"command": "echo hi"}, thought_signature=None)],
        ),
        Message(role="tool", name="execute_command", tool_call_id="tc1", content="hi"),
    ]

    resp = await router.execute_with_fallback(
        task="fast_chat",
        messages=history,
        preferred_backend="openrouter_free",
    )
    assert resp.content == "ok:ollama"
    assert attempted == ["openrouter_free", "ollama"]

    # If Gemini is the only remaining backend, do not deadlock by skipping it.
    attempted.clear()
    router._providers = {"gemini": gemini_cand}
    router.settings.providers.cascades["fast_chat"] = ["gemini"]
    router.settings.providers.backends = {"gemini": gemini_cand.config}
    resp_solo = await router.execute_with_fallback(task="fast_chat", messages=history)
    assert resp_solo.content == "ok:gemini"
    assert attempted == ["gemini"]


@pytest.mark.asyncio
async def test_fast_thinking_controls_permanent_breaker_fast_trip_and_extra_ranking(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Provider-specific thinking suppression for NIM, OpenRouter, and Groq reasoners
    nim = OpenAICompatibleProvider(
        BackendConfig(
            adapter="openai",
            model="nvidia/nemotron-3.5-super-vl-120b-a12b",
            base_url="https://integrate.api.nvidia.com/v1",
            api_key_env="NVIDIA_API_KEY",
            latency_tier="fast",
        )
    )
    nim_off: Dict[str, Any] = {}
    nim._apply_thinking_kwargs(nim_off, {"enable_thinking": False})
    assert nim_off.get("extra_body", {}).get("chat_template_kwargs") == {"enable_thinking": False}

    or_nem = OpenAICompatibleProvider(
        BackendConfig(
            adapter="openai",
            model="nvidia/nemotron-3.5-lightning:free",
            base_url="https://openrouter.ai/api/v1",
            api_key_env="OPENROUTER_API_KEY",
        )
    )
    or_off: Dict[str, Any] = {}
    or_nem._apply_thinking_kwargs(or_off, {"enable_thinking": False})
    assert or_off.get("extra_body", {}).get("reasoning") == {"effort": "none"}
    assert "reasoning_effort" not in or_off.get("extra_body", {})

    groq_oss = OpenAICompatibleProvider(
        BackendConfig(
            adapter="openai",
            model="openai/gpt-oss-120b",
            base_url="https://api.groq.com/openai/v1",
            api_key_env="GROQ_API_KEY",
        )
    )
    groq_off: Dict[str, Any] = {}
    groq_oss._apply_thinking_kwargs(groq_off, {"enable_thinking": False})
    assert groq_off.get("extra_body", {}).get("reasoning_effort") == "low"

    # 2. Permanent 404/exhausted-quota errors trip CircuitBreaker on 1st failure with extended cooldown
    cb = CircuitBreaker(name="dead_model", max_failures=3, cooldown_seconds=30.0, jitter=False)
    await cb.record_failure(RuntimeError("Error code: 404 - {'code': 'model_not_found', 'message': 'Model not exist.'}"))
    assert cb.state == CircuitState.OPEN and cb.is_available is False
    assert cb.get_retry_after() >= 290.0

    # 3. Extra available backends outside active cascade prefer latency_tier='fast' before 'standard'
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("DASHSCOPE_API_KEY", "mock_dash")
    monkeypatch.setenv("NVIDIA_API_KEY", "mock_nim")

    router = ParetoRouter(strict_local_availability=True)
    router._initialized = True
    router._ollama_probed_models = []
    router._providers = {
        k: v
        for k, v in router._providers.items()
        if k in ("gemini", "groq", "openrouter_free", "ollama", "alibaba_qwen_max", "nvidia_nim")
    }
    attempted: List[str] = []

    async def _fail_alibaba(*_args: Any, **_kwargs: Any) -> ProviderResponse:
        attempted.append("alibaba_standard")
        raise RuntimeError("standard exhausted")

    async def _ok_nim(*_args: Any, **_kwargs: Any) -> ProviderResponse:
        attempted.append("nvidia_nim")
        return ProviderResponse(content="fast nim ok", model="nvidia/nemotron-3.5-super-vl-120b-a12b")

    router._providers["alibaba_qwen_max"].generate = _fail_alibaba  # type: ignore[method-assign]
    router._providers["nvidia_nim"].generate = _ok_nim  # type: ignore[method-assign]
    resp = await router.execute_with_fallback(task="fast_chat", messages=[Message(role="user", content="hi")])
    assert resp.content == "fast nim ok"
    assert attempted == ["nvidia_nim"]
