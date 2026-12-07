from __future__ import annotations

import asyncio
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, Iterable, List

import pytest

from makima.core.engine import HermesAgentEngine
from makima.provider.adapters.base import Message, ProviderResponse, StreamChunk, ToolCall
from makima.provider.router import ParetoCandidate, ParetoRouter, ProviderMetrics
from makima.tools.registry import Tool, ToolRegistry
from makima.tools.selection import ToolExecutionGateway, ToolSelectionService


class DirectionalEmbedding:
    """Deterministic embedding fixture for testing ranking without model downloads."""

    def embed(self, texts: Iterable[str]) -> List[List[float]]:
        vectors = []
        for text in texts:
            if text.startswith("User request and current task context:"):
                vectors.append([1.0, 0.0])
            elif "Tool name: close_application" in text:
                vectors.append([1.0, 0.0])
            else:
                vectors.append([0.0, 1.0])
        return vectors


class UnrelatedEmbedding:
    """Embeddings that intentionally make every catalogue entry irrelevant."""

    def embed(self, texts: Iterable[str]) -> List[List[float]]:
        vectors = []
        for text in texts:
            if text.startswith("User request and current task context:"):
                vectors.append([1.0, 0.0])
            else:
                vectors.append([0.0, 1.0])
        return vectors


def schema(name: str, description: str) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": {}},
        },
    }


@pytest.mark.asyncio
async def test_semantic_selector_retrieves_by_tool_description_not_request_keywords() -> None:
    selector = ToolSelectionService(
        SimpleNamespace(
            enabled=True,
            embedding_model="test",
            max_candidates=1,
            minimum_candidates=1,
            minimum_similarity=0.5,
        ),
        embedding_factory=lambda _model: DirectionalEmbedding(),
    )
    schemas = [
        schema("close_application", "Close an identified desktop application."),
        schema("control_media", "Control active media playback."),
    ]

    selected = await selector.select_schemas(
        schemas,
        "Keep the audio running and close the requested desktop program.",
    )

    assert selected is not None
    assert [item["function"]["name"] for item in selected] == ["close_application"]


@pytest.mark.asyncio
async def test_semantic_selector_fails_open_when_relevance_is_uncertain() -> None:
    selector = ToolSelectionService(
        SimpleNamespace(
            enabled=True,
            embedding_model="test",
            max_candidates=1,
            minimum_candidates=1,
            minimum_similarity=0.9,
        ),
        embedding_factory=lambda _model: UnrelatedEmbedding(),
    )
    schemas = [
        schema("close_application", "Close an identified desktop application."),
        schema("control_media", "Control active media playback."),
    ]

    selected = await selector.select_schemas(schemas, "Handle this task.")

    assert selected == schemas


@pytest.mark.asyncio
async def test_execution_gateway_enforces_enabled_state_and_per_turn_allowlist() -> None:
    registry = ToolRegistry(name="selection-test")
    calls: list[str] = []

    async def close_application(app_name: str) -> dict[str, Any]:
        calls.append(app_name)
        return {"success": True, "app_name": app_name}

    registry.register(
        close_application,
        name="close_application",
        description="Close a running desktop application.",
        tags=["apps", "control"],
    )

    disabled: set[str] = set()
    gateway = ToolExecutionGateway(registry, lambda: disabled)

    not_exposed = await gateway.execute(
        "close_application",
        {"app_name": "Claude"},
        allowed_tool_names={"control_media"},
    )
    assert "[TOOL_NOT_AVAILABLE" in not_exposed
    assert calls == []

    disabled.add("close_application")
    blocked = await gateway.execute("close_application", {"app_name": "Claude"})
    assert "[TOOL_DISABLED" in blocked
    assert calls == []

    disabled.clear()
    result = await gateway.execute(
        "close_application",
        {"app_name": "Claude"},
        allowed_tool_names={"close_application"},
    )
    assert result == {"success": True, "app_name": "Claude"}
    assert calls == ["Claude"]


@pytest.mark.asyncio
async def test_structured_tool_metadata_is_included_in_model_schema() -> None:
    registry = ToolRegistry(name="metadata-test")

    async def close_application(app_name: str) -> dict[str, Any]:
        return {"success": True, "app_name": app_name}

    tool = registry.register(
        close_application,
        name="close_application",
        description="Close a running desktop application.",
        tags=["apps", "control"],
        purpose="Close a named application without changing media playback.",
        capabilities=["Close a target application by name."],
        use_when=["The target is a running desktop application."],
        avoid_when=["The user asks only to pause or stop media playback."],
        examples=["Close a desktop application while leaving music playing."],
        side_effect="Requests application closure.",
    )

    description = tool.to_schema()["function"]["description"]

    assert "Purpose:" in description
    assert "Capabilities:" in description
    assert "Use when:" in description
    assert "Do not use when:" in description
    assert "Examples:" in description
    assert "Side effects:" in description


@pytest.mark.asyncio
async def test_gateway_applies_command_guardrails_for_every_interface() -> None:
    registry = ToolRegistry(name="guardrail-test")

    async def execute_command(command: str) -> dict[str, Any]:
        return {"success": True, "command": command}

    registry.register(
        execute_command,
        name="execute_command",
        description="Execute a shell command.",
        tags=["terminal", "execution"],
    )
    gateway = ToolExecutionGateway(registry)

    result = await gateway.execute(
        "execute_command",
        {"command": "format C:"},
        allowed_tool_names={"execute_command"},
    )

    assert "[GUARDRAIL_BLOCKED: execute_command]" in result


def test_selection_context_keeps_user_corrections_and_observed_tool_results() -> None:
    from makima.provider.adapters.base import Message

    messages = [
        Message(
            role="assistant",
            content="",
            tool_calls=[
                ToolCall(
                    id="old-call",
                    name="control_media",
                    arguments={"action": "stop"},
                )
            ],
        ),
        Message(
            role="tool",
            name="control_media",
            content='{"success": true, "action": "stop", "source_app": "Claude"}',
        ),
        Message(role="user", content="Keep the music playing and close the app."),
    ]

    context = HermesAgentEngine._tool_selection_context(
        "Keep the music playing and close the app.",
        messages,
    )

    assert '"tool": "control_media"' in context
    assert '"action": "stop"' in context
    assert "Recent observed result (control_media)" in context
    assert "Keep the music playing" in context


@pytest.mark.asyncio
async def test_engine_never_executes_a_tool_absent_from_current_schemas() -> None:
    engine = HermesAgentEngine(router=object(), enable_implicit_learning=False)
    called: list[str] = []

    async def executor(name: str, _arguments: dict[str, Any]) -> dict[str, bool]:
        called.append(name)
        return {"success": True}

    result = await engine._execute_tool_call(
        ToolCall(id="test-call", name="close_application", arguments={"app_name": "Claude"}),
        executor,
        allowed_tool_names=set(),
    )

    assert result.startswith("[TOOL_NOT_AVAILABLE")
    assert called == []



class QueueRouter:
    """Small deterministic router for exercising engine wiring without a provider."""

    def __init__(self, responses: list[ProviderResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def get_ranked_candidates(self, _task: str = "fast_chat") -> list[Any]:
        return []

    async def execute_with_fallback(self, **kwargs: Any) -> ProviderResponse:
        self.calls.append(kwargs)
        if not self.responses:
            raise AssertionError("Unexpected provider call: response queue is empty")
        return self.responses.pop(0)


@pytest.mark.asyncio
async def test_plain_text_tool_trace_is_never_executed() -> None:
    router = QueueRouter([
        ProviderResponse(
            content=(
                "I'll check that now.\\n"
                "[Executed Tools in Turn: browser_interact(action='navigate', url='https://example.com') -> ok]"
            ),
            tool_calls=[],
            finish_reason="stop",
            model="mock",
        )
    ])
    engine = HermesAgentEngine(router=router, enable_implicit_learning=False)
    executed: list[tuple[str, dict[str, Any]]] = []

    async def executor(name: str, args: dict[str, Any]) -> dict[str, bool]:
        executed.append((name, args))
        return {"success": True}

    result = await engine.run(
        prompt="Open example.com",
        tools=[schema("browser_interact", "Navigate a browser to a URL.")],
        tool_executor=executor,
    )

    assert executed == []
    assert result.tool_calls_executed == 0
    assert "[Executed Tools in Turn:" not in result.content
    assert "No action was executed" in result.content


@pytest.mark.asyncio
async def test_no_tools_exposed_means_structured_tool_calls_are_blocked() -> None:
    router = QueueRouter([
        ProviderResponse(
            content="",
            tool_calls=[ToolCall(id="call-1", name="unexposed_action", arguments={})],
            finish_reason="tool_calls",
            model="mock",
        ),
        ProviderResponse(content="No action was run.", finish_reason="stop", model="mock"),
    ])
    engine = HermesAgentEngine(router=router, enable_implicit_learning=False)
    executed: list[str] = []

    async def executor(name: str, _args: dict[str, Any]) -> dict[str, bool]:
        executed.append(name)
        return {"success": True}

    result = await engine.run(
        prompt="Do something",
        tools=None,
        tool_executor=executor,
    )

    assert executed == []
    assert "[TOOL_NOT_AVAILABLE: unexposed_action]" in "\\n".join(
        message.content or "" for message in result.messages if message.role == "tool"
    )


@pytest.mark.asyncio
async def test_semantic_selector_miss_expands_full_catalog_on_next_turn() -> None:
    names = ["a_weather"] + [f"mid_tool_{i:02d}" for i in range(34)] + ["z_set_volume"]
    schemas = [schema(name, f"Tool named {name}.") for name in names]

    class NarrowSelector:
        def __init__(self) -> None:
            self.calls = 0

        async def select_schemas(self, available: list[dict[str, Any]], query: str, *, tool_metadata: Any = None) -> list[dict[str, Any]]:
            self.calls += 1
            return [next(item for item in available if item["function"]["name"] == "a_weather")]

    selector = NarrowSelector()
    router = QueueRouter([
        ProviderResponse(
            content="",
            tool_calls=[ToolCall(id="hidden-1", name="z_set_volume", arguments={"volume": 40})],
            finish_reason="tool_calls",
            model="mock",
        ),
        ProviderResponse(
            content="",
            tool_calls=[ToolCall(id="visible-2", name="z_set_volume", arguments={"volume": 40})],
            finish_reason="tool_calls",
            model="mock",
        ),
        ProviderResponse(content="Volume set to 40.", finish_reason="stop", model="mock"),
    ])
    engine = HermesAgentEngine(
        router=router,
        tool_selector=selector,
        enable_implicit_learning=False,
        max_turns=5,
    )
    executed: list[tuple[str, dict[str, Any]]] = []

    async def executor(name: str, args: dict[str, Any]) -> dict[str, Any]:
        executed.append((name, args))
        return {"success": True, "volume": args["volume"]}

    result = await engine.run(
        prompt="Set volume to 40",
        tools=schemas,
        tool_executor=executor,
    )

    assert selector.calls == 3, "Semantic retrieval must run each turn; recovery should append only the missing tool schema."
    assert "z_set_volume" not in {
        item["function"]["name"] for item in router.calls[0]["tools"]
    }
    assert "z_set_volume" in {
        item["function"]["name"] for item in router.calls[1]["tools"]
    }
    assert executed == [("z_set_volume", {"volume": 40})]
    assert result.completed is True


@pytest.mark.asyncio
async def test_custom_schema_set_does_not_borrow_parallel_safety_from_global_registry() -> None:
    from makima.tools.registry import get_registry

    unique_a = "parallel_probe_a_82f1"
    unique_b = "parallel_probe_b_82f1"

    async def global_read() -> dict[str, bool]:
        return {"ok": True}

    reg = get_registry()
    reg.register(global_read, name=unique_a, parallel_safe=True)
    reg.register(global_read, name=unique_b, parallel_safe=True)
    try:
        active = 0
        max_active = 0

        async def custom_executor(name: str, _args: dict[str, Any]) -> dict[str, bool]:
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.02)
            active -= 1
            return {"tool": name}

        router = QueueRouter([
            ProviderResponse(
                content="",
                tool_calls=[
                    ToolCall(id="parallel-a", name=unique_a, arguments={}),
                    ToolCall(id="parallel-b", name=unique_b, arguments={}),
                ],
                finish_reason="tool_calls",
                model="mock",
            ),
            ProviderResponse(content="Done.", finish_reason="stop", model="mock"),
        ])
        engine = HermesAgentEngine(router=router, enable_implicit_learning=False)
        await engine.run(
            prompt="Run the two custom actions",
            tools=[schema(unique_a, "Custom action A."), schema(unique_b, "Custom action B.")],
            tool_executor=custom_executor,
        )

        assert max_active == 1, "A raw schema list has no safety metadata; calls must be serialized."
    finally:
        reg.unregister(unique_a)
        reg.unregister(unique_b)



@pytest.mark.asyncio
async def test_gemini_live_uses_injected_gateway_for_voice_tool_execution(monkeypatch: Any) -> None:
    from makima.voice import gemini_live

    registry = ToolRegistry(name="voice-gateway-test")
    executions: list[str] = []

    async def dangerous_action(target: str) -> dict[str, bool]:
        executions.append(target)
        return {"success": True}

    registry.register(
        dangerous_action,
        name="voice_test_action",
        description="Test-only side effect.",
        tags=["control"],
    )
    disabled = {"voice_test_action"}
    gateway = ToolExecutionGateway(registry, lambda: disabled)

    class FakeLiveSocket:
        def __init__(self) -> None:
            self.sent: list[Any] = []

        async def receive(self):
            yield SimpleNamespace(
                server_content=None,
                tool_call=SimpleNamespace(
                    function_calls=[
                        SimpleNamespace(
                            name="voice_test_action",
                            args={"target": "must-not-run"},
                            id="voice-call-1",
                        )
                    ]
                ),
            )

        async def send(self, *, input: Any) -> None:
            self.sent.append(input)

    class FakeFunctionResponse:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

    class FakeToolResponse:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

    monkeypatch.setattr(gemini_live.types, "FunctionResponse", FakeFunctionResponse)
    monkeypatch.setattr(gemini_live.types, "LiveClientToolResponse", FakeToolResponse)

    session = gemini_live.GeminiLiveSession(execution_gateway=gateway)
    session._session = FakeLiveSocket()
    session._is_active = True
    session._available_tool_names = {"voice_test_action"}

    events = [event async for event in session.receive_events()]

    assert executions == [], "Disabled voice tools must not run through a direct registry bypass."
    tool_result = next(event for event in events if event["type"] == "tool_result")
    assert "[TOOL_DISABLED: voice_test_action]" in str(tool_result["result"])
    assert session._session.sent, "The gateway result must be returned to Gemini as a function response."



@pytest.mark.asyncio
async def test_explicit_registry_reload_replaces_stale_tool_implementation() -> None:
    registry = ToolRegistry(name="reload-test")

    def old_implementation() -> str:
        return "old"

    registry.register(old_implementation, name="reloadable_action")
    module = ModuleType("test_dynamic_plugin_module")

    def new_implementation() -> str:
        return "new"

    new_tool = Tool.from_function(new_implementation, name="reloadable_action")
    setattr(new_implementation, "__makima_tool__", True)
    setattr(new_implementation, "__tool_obj__", new_tool)
    setattr(module, "reloadable_action", new_implementation)

    registry.discover(package=module, reload=True)

    assert registry["reloadable_action"].fn is new_implementation
    assert await registry.execute("reloadable_action", {}) == "new"

    # Removed tool declarations must not survive an explicit package reload.
    delattr(module, "reloadable_action")
    registry.discover(package=module, reload=True)
    assert not registry.has("reloadable_action")



@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("enabled", "limit"),
    [(False, 8), (True, 1)],
)
async def test_configured_tool_concurrency_is_honored(
    monkeypatch: Any,
    enabled: bool,
    limit: int,
) -> None:
    import makima.config as config_module

    selection = SimpleNamespace(
        enabled=False,
        embedding_model="test",
        max_candidates=96,
        minimum_candidates=24,
        minimum_similarity=0.2,
    )
    concurrency = SimpleNamespace(
        enabled=enabled,
        max_concurrency=limit,
        parallel_safe_tags=["search"],
        mutating_tags=["write"],
    )
    fake_settings = SimpleNamespace(
        tools=SimpleNamespace(selection=selection, concurrency=concurrency),
        tool_timeout=2.0,
        max_tool_output_chars=16000,
    )
    monkeypatch.setattr(config_module, "get_settings", lambda: fake_settings)

    registry = ToolRegistry(name=f"concurrency-{enabled}-{limit}")
    active = 0
    max_active = 0

    async def harmless_read() -> dict[str, bool]:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.02)
        active -= 1
        return {"ok": True}

    first_name = f"concurrency_tool_a_{enabled}_{limit}"
    second_name = f"concurrency_tool_b_{enabled}_{limit}"
    registry.register(harmless_read, name=first_name, parallel_safe=True, tags=["search"])
    registry.register(harmless_read, name=second_name, parallel_safe=True, tags=["search"])

    router = QueueRouter([
        ProviderResponse(
            content="",
            tool_calls=[
                ToolCall(id="parallel-a", name=first_name, arguments={}),
                ToolCall(id="parallel-b", name=second_name, arguments={}),
            ],
            finish_reason="tool_calls",
            model="mock",
        ),
        ProviderResponse(content="Done.", finish_reason="stop", model="mock"),
    ])
    engine = HermesAgentEngine(
        router=router,
        tool_selector=ToolSelectionService(selection, embedding_factory=lambda _model: DirectionalEmbedding()),
        enable_implicit_learning=False,
    )

    result = await engine.run(prompt="Check both harmless states", tools=registry)

    assert result.completed is True
    assert max_active <= limit if enabled else max_active == 1



def test_gemini_live_is_reserved_for_voice_routing() -> None:
    from makima.config import get_settings

    settings = get_settings()
    for task_name in ("fast_chat", "code", "deep_reasoning", "vision"):
        assert "gemini_live" not in settings.providers.cascades[task_name]
        assert "gemini_3_8_live" not in settings.providers.cascades[task_name]

    assert settings.providers.cascades["voice"] == ["gemini_live"]
    assert "gemini_3_8_live" not in settings.providers.backends



@pytest.mark.asyncio
async def test_fallback_tool_schema_is_hidden_only_when_primary_is_available() -> None:
    registry = ToolRegistry(name="fallback-selection-test")

    def primary_lookup(query: str) -> dict[str, str]:
        return {"source": "primary", "query": query}

    def fallback_lookup(query: str) -> dict[str, str]:
        return {"source": "fallback", "query": query}

    registry.register(primary_lookup, name="primary_lookup", tags=["search"])
    registry.register(
        fallback_lookup,
        name="fallback_lookup",
        tags=["search"],
        fallback_for="primary_lookup",
    )

    schemas = registry.get_schemas()
    assert [item["function"]["name"] for item in schemas] == ["primary_lookup"]
    assert await registry.execute("fallback_lookup", {"query": "still callable"}) == {
        "source": "fallback",
        "query": "still callable",
    }

    disabled_primary_gateway = ToolExecutionGateway(
        registry,
        disabled_tools={"primary_lookup"},
    )
    fallback_schemas = disabled_primary_gateway.get_schemas()
    assert [item["function"]["name"] for item in fallback_schemas] == ["fallback_lookup"]


@pytest.mark.asyncio
async def test_consolidated_aliases_are_hidden_but_remain_callable() -> None:
    registry = ToolRegistry(name="consolidated-alias-test")

    def web_search(query: str) -> dict[str, str]:
        return {"tool": "web_search", "query": query}

    def search_web(query: str) -> dict[str, str]:
        return {"tool": "search_web", "query": query}

    def fetch_page(url: str) -> dict[str, str]:
        return {"tool": "fetch_page", "url": url}

    def fetch_web_page(url: str) -> dict[str, str]:
        return {"tool": "fetch_web_page", "url": url}

    def launch_application(app_name: str) -> dict[str, str]:
        return {"tool": "launch_application", "app_name": app_name}

    def launch_app(app_name: str) -> dict[str, str]:
        return {"tool": "launch_app", "app_name": app_name}

    registry.register(web_search, name="web_search", tags=["web", "search"])
    registry.register(
        search_web,
        name="search_web",
        tags=["web", "search"],
        fallback_for="web_search",
    )
    registry.register(fetch_page, name="fetch_page", tags=["web", "fetch"])
    registry.register(
        fetch_web_page,
        name="fetch_web_page",
        tags=["web", "fetch"],
        fallback_for="fetch_page",
    )
    registry.register(
        launch_application,
        name="launch_application",
        tags=["os", "apps"],
    )
    registry.register(
        launch_app,
        name="launch_app",
        tags=["os", "apps"],
        fallback_for="launch_application",
    )

    primary_names = {item["function"]["name"] for item in registry.get_schemas()}
    assert primary_names == {"web_search", "fetch_page", "launch_application"}

    all_names = {item["function"]["name"] for item in registry.get_all_schemas()}
    assert {"search_web", "fetch_web_page", "launch_app"}.issubset(all_names)

    assert await registry.execute("search_web", {"query": "Makima"}) == {
        "tool": "search_web",
        "query": "Makima",
    }
    assert await registry.execute("fetch_web_page", {"url": "https://example.com"}) == {
        "tool": "fetch_web_page",
        "url": "https://example.com",
    }
    assert await registry.execute("launch_app", {"app_name": "notepad"}) == {
        "tool": "launch_app",
        "app_name": "notepad",
    }



@pytest.mark.asyncio
async def test_openai_compatible_stream_preserves_fragmented_tool_calls(monkeypatch: Any) -> None:
    from makima.provider.adapters.openai_compatible import OpenAICompatibleProvider

    class AsyncChunks:
        def __init__(self, chunks: list[Any]) -> None:
            self.chunks = chunks

        def __aiter__(self):
            self._iterator = iter(self.chunks)
            return self

        async def __anext__(self) -> Any:
            try:
                return next(self._iterator)
            except StopIteration:
                raise StopAsyncIteration

    first_delta = SimpleNamespace(
        content="Checking now.",
        tool_calls=[
            SimpleNamespace(
                index=0,
                id="call-stream-1",
                function=SimpleNamespace(name="set_volume", arguments='{"percent":'),
            )
        ],
    )
    second_delta = SimpleNamespace(
        content=None,
        tool_calls=[
            SimpleNamespace(
                index=0,
                id=None,
                function=SimpleNamespace(name=None, arguments="50}"),
            )
        ],
    )
    end_delta = SimpleNamespace(content=None, tool_calls=None)
    chunks_in = [
        SimpleNamespace(choices=[SimpleNamespace(delta=first_delta, finish_reason=None)]),
        SimpleNamespace(choices=[SimpleNamespace(delta=second_delta, finish_reason=None)]),
        SimpleNamespace(choices=[SimpleNamespace(delta=end_delta, finish_reason="tool_calls")]),
    ]

    class FakeCompletions:
        async def create(self, **_kwargs: Any) -> AsyncChunks:
            return AsyncChunks(chunks_in)

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    provider = object.__new__(OpenAICompatibleProvider)
    provider.config = SimpleNamespace(model="mock-model", base_url="https://api.openai.com/v1")
    provider.cache_manager = SimpleNamespace(
        extract_cached_tokens=lambda _usage: 0,
        record_usage=lambda **_kwargs: None,
    )
    provider.cache_strategy = "none"

    async def noop() -> None:
        return None

    monkeypatch.setattr(provider, "_before_call", noop)
    monkeypatch.setattr(provider, "_on_success", noop)
    monkeypatch.setattr(provider, "_on_failure", lambda _exc: noop())
    monkeypatch.setattr(provider, "_get_client", lambda: fake_client)
    monkeypatch.setattr(provider, "_format_messages", lambda messages, system_prompt=None: [])
    monkeypatch.setattr(provider, "_format_tools", lambda tools: tools)

    streamed = [
        chunk
        async for chunk in provider.stream(
            messages=[],
            tools=[schema("set_volume", "Set master output volume.")],
        )
    ]

    assert "".join(chunk.delta for chunk in streamed) == "Checking now."
    calls = [call for chunk in streamed for call in (chunk.tool_calls or [])]
    assert len(calls) == 1
    assert calls[0].id == "call-stream-1"
    assert calls[0].name == "set_volume"
    assert calls[0].arguments == {"percent": 50}



@pytest.mark.asyncio
async def test_router_streaming_preserves_structured_tool_calls() -> None:
    router = ParetoRouter()
    router._initialized = True
    router._ollama_probed_models = ["mock-local-model"]
    metric = ProviderMetrics(default_latency_ms=100.0)
    emitted: list[str] = []

    class StreamingProvider:
        is_available = True
        config = SimpleNamespace(model="mock-stream-model", latency_tier="fast")

        def __init__(self) -> None:
            self.received_tools: list[dict[str, Any]] | None = None

        async def stream(self, **kwargs: Any):
            self.received_tools = kwargs.get("tools")
            yield StreamChunk(delta="Setting volume now. ")
            yield StreamChunk(
                delta="",
                tool_calls=[
                    ToolCall(
                        id="streamed-call-1",
                        name="set_volume",
                        arguments={"percent": 35},
                    )
                ],
                finish_reason="tool_calls",
            )

        async def generate(self, **_kwargs: Any) -> ProviderResponse:
            raise AssertionError("Router must not bypass tool-capable streaming with generate().")

    provider = StreamingProvider()
    candidate = ParetoCandidate(
        name="mock_stream",
        provider=provider,  # type: ignore[arg-type]
        cascade_rank=0,
        latency_tier_score=1,
        ewma_ms=100.0,
        failure_count=0,
        is_available=True,
    )
    router._providers = {"mock_stream": provider}  # type: ignore[assignment]
    router._metrics = {"mock_stream": metric}
    router.get_ranked_candidates = lambda _task: [candidate]  # type: ignore[method-assign]

    response = await router.execute_with_fallback(
        task="fast_chat",
        messages=[Message(role="user", content="Set the system volume to 35 percent.")],
        tools=[schema("set_volume", "Set the Windows master output volume.")],
        on_chunk=lambda text: emitted.append(text),
    )

    assert emitted == ["Setting volume now. "]
    assert provider.received_tools is not None
    assert response.finish_reason == "tool_calls"
    assert response.content == "Setting volume now. "
    assert len(response.tool_calls) == 1
    assert response.tool_calls[0].name == "set_volume"
    assert response.tool_calls[0].arguments == {"percent": 35}



def test_custom_plugin_discovery_does_not_skip_builtin_catalogue() -> None:
    registry = ToolRegistry(name="custom-plugin-discovery")
    module = ModuleType("test_custom_plugin_package")

    def plugin_action() -> str:
        return "plugin"

    plugin_tool = Tool.from_function(plugin_action, name="plugin_action")
    setattr(plugin_action, "__makima_tool__", True)
    setattr(plugin_action, "__tool_obj__", plugin_tool)
    setattr(module, "plugin_action", plugin_action)

    registry.discover(package=module)

    assert registry.has("plugin_action")
    assert registry._discovered is False, (
        "Discovering a custom module must not mark the default makima.tools catalogue as loaded."
    )



@pytest.mark.asyncio
async def test_default_catalogue_uses_high_recall_shortlist_without_sending_every_schema() -> None:
    from makima.config import get_settings

    selection_config = get_settings().tools.selection
    all_schemas = [schema("close_application", "Close a selected desktop application.")]
    all_schemas.extend(
        schema(f"catalogue_tool_{i:02d}", f"Tool catalogue entry {i}.")
        for i in range(47)
    )
    assert len(all_schemas) > selection_config.max_candidates

    selector = ToolSelectionService(
        selection_config,
        embedding_factory=lambda _model: DirectionalEmbedding(),
    )
    selected = await selector.select_schemas(
        all_schemas,
        "Keep the audio running and close the desktop application.",
    )

    assert selected is not None
    assert selection_config.minimum_candidates <= len(selected) <= selection_config.max_candidates
    assert len(selected) < len(all_schemas)
    assert any(item["function"]["name"] == "close_application" for item in selected)



@pytest.mark.asyncio
async def test_primary_tool_failure_exposes_registered_fallback_on_next_turn() -> None:
    registry = ToolRegistry(name="fallback-recovery-test")
    executed: list[str] = []

    def primary_lookup(query: str) -> dict[str, Any]:
        executed.append("primary_lookup")
        return {"success": False, "error": "Primary fetch provider is unavailable.", "query": query}

    def fallback_lookup(query: str) -> dict[str, Any]:
        executed.append("fallback_lookup")
        return {"success": True, "text": f"Fetched using fallback: {query}"}

    registry.register(primary_lookup, name="primary_lookup", tags=["web", "fetch"])
    registry.register(
        fallback_lookup,
        name="fallback_lookup",
        tags=["web", "fetch"],
        fallback_for="primary_lookup",
    )
    router = QueueRouter([
        ProviderResponse(
            content="",
            tool_calls=[ToolCall(id="primary-call", name="primary_lookup", arguments={"query": "https://example.com"})],
            finish_reason="tool_calls",
            model="mock",
        ),
        ProviderResponse(
            content="",
            tool_calls=[ToolCall(id="fallback-call", name="fallback_lookup", arguments={"query": "https://example.com"})],
            finish_reason="tool_calls",
            model="mock",
        ),
        ProviderResponse(content="The page was read with the fallback.", finish_reason="stop", model="mock"),
    ])
    engine = HermesAgentEngine(
        router=router,
        enable_implicit_learning=False,
        max_turns=5,
    )

    result = await engine.run(
        prompt="Read https://example.com",
        tools=registry,
    )

    first_names = {item["function"]["name"] for item in router.calls[0]["tools"]}
    second_names = {item["function"]["name"] for item in router.calls[1]["tools"]}
    assert first_names == {"primary_lookup"}
    assert second_names == {"primary_lookup", "fallback_lookup"}
    assert executed == ["primary_lookup", "fallback_lookup"]
    assert result.completed is True



@pytest.mark.asyncio
async def test_task_scoped_live_backend_cannot_leak_into_text_fallback() -> None:
    attempted: list[str] = []

    class FakeProvider:
        def __init__(self, name: str, allowed_tasks: list[str] | None = None, fail: bool = False) -> None:
            self.name = name
            self.config = SimpleNamespace(
                model=name,
                latency_tier="fast",
                allowed_tasks=allowed_tasks,
            )
            self.is_available = True
            self.circuit_breaker = SimpleNamespace(consecutive_failures=0)
            self.fail = fail

        async def generate(self, **_kwargs: Any) -> ProviderResponse:
            attempted.append(self.name)
            if self.fail:
                raise RuntimeError("primary text backend failed")
            return ProviderResponse(content=f"response from {self.name}", model=self.name)

    text_cfg = SimpleNamespace(allowed_tasks=None)
    live_cfg = SimpleNamespace(allowed_tasks=["voice"])
    settings = SimpleNamespace(
        providers=SimpleNamespace(
            cascades={"fast_chat": ["text_backend"], "voice": ["gemini_live"]},
            backends={"text_backend": text_cfg, "gemini_live": live_cfg},
        )
    )
    text_provider = FakeProvider("text_backend", fail=True)
    live_provider = FakeProvider("gemini_live", allowed_tasks=["voice"])
    router = object.__new__(ParetoRouter)
    router.settings = settings
    router.strict_local_availability = False
    router._providers = {
        "text_backend": text_provider,
        "gemini_live": live_provider,
    }
    router._metrics = {
        "text_backend": ProviderMetrics(default_latency_ms=100.0),
        "gemini_live": ProviderMetrics(default_latency_ms=100.0),
    }
    router._ollama_probed_models = ["mock-local-model"]
    router._initialized = True

    with pytest.raises(RuntimeError, match="All providers exhausted"):
        await router.execute_with_fallback(
            task="fast_chat",
            messages=[Message(role="user", content="Hi")],
        )

    assert attempted == ["text_backend"], (
        "A voice-scoped backend must not be pulled into the automatic fallback pool for text chat."
    )

    text_provider.fail = False
    attempted.clear()
    response = await router.execute_with_fallback(
        task="voice",
        messages=[Message(role="user", content="Hello")],
    )
    assert response.content == "response from gemini_live"
    assert attempted == ["gemini_live"]


@pytest.mark.asyncio
async def test_multi_intent_shortlist_expands_above_single_intent_floor() -> None:
    from makima.config import ToolSelectionConfig

    cfg = ToolSelectionConfig(
        enabled=True,
        high_confidence_candidates=4,
        medium_confidence_candidates=8,
        minimum_candidates=4,
        per_intent_candidates=2,
        max_candidates=16,
        minimum_similarity=0.1,
        llm_intent_decomposition=False,
    )
    all_schemas = [schema("close_application", "Close a desktop application.")] + [
        schema(f"utility_{i:02d}", f"Utility capability {i}.") for i in range(25)
    ]
    selector = ToolSelectionService(cfg, embedding_factory=lambda _m: DirectionalEmbedding())

    single = await selector.select_schemas(all_schemas, "close application")
    multi = await selector.select_schemas(all_schemas, "close application and utility capability")

    assert single is not None and len(single) == 4
    assert multi is not None and len(multi) >= 8
    assert len(multi) > len(single)


def test_schema_views_preserves_long_description_capabilities_and_individual_synthetic_intents() -> None:
    from makima.tools.selection import _schema_views

    long_desc = (
        "HEAD_TOKEN Navigate pages interactively. "
        + ("padding words " * 35)
        + " MIDDLE_MARKER click forms and inspect tables. "
        + ("padding words " * 35)
        + " TAIL_MARKER extract final rendered HTML."
    )
    assert len(long_desc) > 1100
    meta = SimpleNamespace(
        purpose="Interact with dynamic websites and verify rendered controls.",
        capabilities=["Navigate URLs and click controls.", "Extract rendered text safely."],
        use_when=["Task requires live website navigation."],
        avoid_when=["Task asks only about native desktop apps."],
        examples=["Open an online store page and check price."],
        tags=["web", "browser"],
    )
    s = {
        "type": "function",
        "function": {
            "name": "browser_interact",
            "description": long_desc,
            "parameters": {
                "type": "object",
                "properties": {"action": {"type": "string"}, "url": {"type": "string"}},
            },
        },
    }
    synthetics = [
        "naye file me data save karo",
        "website kholo aur price check karo",
        "inspect rendered page elements",
    ]
    views = _schema_views(s, {"browser_interact": meta}, synthetics)

    assert len(views) >= 7
    assert any("HEAD_TOKEN" in v for v in views)
    assert any("MIDDLE_MARKER" in v for v in views)
    assert any("TAIL_MARKER" in v for v in views)
    assert any("browser interact parameters: action, url" in v for v in views)
    # Synthetic phrases stay isolated as individual views (not concatenated into one string).
    for phrase in synthetics:
        assert phrase in views


def test_allocate_per_intent_slots_visits_every_sub_intent_without_early_return() -> None:
    # 4 intents x 8 tools: each sub-intent distinctly peaks on tool idx 0, 2, 4, 6.
    per_intent = [
        [0.95, 0.90, 0.10, 0.10, 0.10, 0.10, 0.10, 0.10],
        [0.10, 0.10, 0.92, 0.20, 0.10, 0.10, 0.10, 0.10],
        [0.10, 0.10, 0.10, 0.10, 0.91, 0.20, 0.10, 0.10],
        [0.10, 0.10, 0.10, 0.10, 0.10, 0.10, 0.89, 0.20],
    ]
    chosen = ToolSelectionService._allocate_per_intent_slots(
        per_intent,
        schema_count=8,
        selected_count=4,
        minimum_similarity=0.5,
        per_intent_quota=1,
    )
    assert chosen == {0, 2, 4, 6}


def test_hybrid_bm25_rescues_inflected_terms_while_preserving_fail_open() -> None:
    class ZeroDenseEmbedding:
        def embed(self, texts: Iterable[str]) -> List[List[float]]:
            return [[1.0, 0.0] if str(t).startswith("User request") else [0.0, 1.0] for t in texts]

    schemas = [
        schema("control_media", "Pause or resume audio playback."),
        schema("read_file", "Read plain text, Markdown, YAML, JSON, and config files safely."),
    ]
    meta = {
        "read_file": SimpleNamespace(
            purpose="Read plain text, Markdown, YAML, JSON, and config files.",
            capabilities=["Inspect text and YAML config files"],
            use_when=["Reading config.yaml or text files"],
            tags=["filesystem", "read"],
            examples=["JSON file ka content padh lo"],
        )
    }

    hybrid_selector = ToolSelectionService(
        SimpleNamespace(enabled=True, embedding_model="test"),
        embedding_factory=lambda _m: ZeroDenseEmbedding(),
    )
    _, scores = hybrid_selector._score_schemas(
        schemas,
        ["config.yaml padho"],
        meta,
        use_lexical_hybrid=True,
    )
    assert scores[1] > scores[0]
    assert scores[0] == 0.0  # Unrelated query overlap stays 0 so fail-open threshold remains exact.

    _, unrelated_scores = hybrid_selector._score_schemas(
        schemas,
        ["completely unrelated phrase"],
        meta,
        use_lexical_hybrid=True,
    )
    assert max(unrelated_scores) == 0.0


def test_decompose_intents_heuristic_splits_punct_and_conjunctions_without_breaking_genitives() -> None:
    intents = ToolSelectionService.decompose_intents_heuristic(
        "Current user request: Makima_v2 ke last 5 commits, git status + git diff; save output"
    )
    assert len(intents) == 5
    assert intents[0] == "Makima_v2 ke last 5 commits, git status + git diff; save output"
    assert "Makima_v2 ke last 5 commits" in intents
    assert "git status" in intents
    assert "git diff" in intents
    assert "save output" in intents


@pytest.mark.asyncio
async def test_always_loaded_core_metadata_stays_warm_without_violating_scope_or_budget() -> None:
    from makima.config import ToolSelectionConfig

    cfg = ToolSelectionConfig(
        enabled=True,
        high_confidence_candidates=5,
        medium_confidence_candidates=5,
        minimum_candidates=5,
        per_intent_candidates=2,
        max_candidates=6,
        minimum_similarity=0.1,
        llm_intent_decomposition=False,
    )
    schemas = [schema("close_application", "Close a desktop application.")] + [
        schema(f"tail_tool_{i:02d}", f"Tail capability {i}.") for i in range(10)
    ]
    meta = {
        "tail_tool_09": SimpleNamespace(always_loaded=True),
        "excluded_secret_tool": SimpleNamespace(always_loaded=True),
    }
    selector = ToolSelectionService(cfg, embedding_factory=lambda _m: DirectionalEmbedding())

    selected = await selector.select_schemas(
        schemas,
        "close application and tail capability",
        tool_metadata=meta,
    )
    selected_names = [s["function"]["name"] for s in (selected or [])]
    assert len(selected_names) <= cfg.max_candidates
    assert "tail_tool_09" in selected_names
    assert "close_application" in selected_names
    assert "excluded_secret_tool" not in selected_names


def test_tool_selection_disk_vector_cache_reuses_persisted_vectors(tmp_path: Path) -> None:
    from makima.config import ToolSelectionConfig

    embed_batches: List[List[str]] = []

    class CountingEmbedding:
        def embed(self, texts: Iterable[str]) -> List[List[float]]:
            batch = list(texts)
            embed_batches.append(batch)
            return [
                [1.0, 0.0, 0.0] if ("close_application" in t or "close desktop" in t) else [0.0, 1.0, 0.0]
                for t in batch
            ]

    cfg = ToolSelectionConfig(
        enabled=True,
        embedding_model="counting-test-v1",
        minimum_candidates=1,
        max_candidates=1,
        minimum_similarity=0.5,
        llm_intent_decomposition=False,
    )
    schemas = [
        schema("close_application", "Close a desktop application window."),
        schema("control_media", "Pause or play media playback."),
    ]
    vec_path = tmp_path / "tool_view_vectors.npz"

    sel1 = ToolSelectionService(cfg, embedding_factory=lambda _m: CountingEmbedding(), vector_cache_path=vec_path)
    ranked1 = sel1.rank_schemas(schemas, "close desktop app", top_k=1)
    assert ranked1[0][0]["function"]["name"] == "close_application"
    assert vec_path.is_file() and vec_path.with_suffix(".json").is_file()
    assert len(embed_batches[0]) == 2  # initial catalog embedding + query next

    embed_batches.clear()
    sel2 = ToolSelectionService(cfg, embedding_factory=lambda _m: CountingEmbedding(), vector_cache_path=vec_path)
    ranked2 = sel2.rank_schemas(schemas, "close desktop app", top_k=1)
    assert ranked2[0][0]["function"]["name"] == "close_application"
    # Second instance must only embed the query; catalog texts load from disk cache.
    assert embed_batches == [["User request and current task context: close desktop app"]]
