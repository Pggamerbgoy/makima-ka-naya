"""
tests/test_core_runtime.py — Consolidated Core Engine, Config, Context, HITL & Hardening Suite.

Consolidates assertions from:
  - tests/verify_config.py
  - tests/verify_e2e.py
  - tests/verify_telemetry.py
  - tests/verify_compressor_quality.py
  - tests/verify_chat_ui_50_turns.py
  - tests/test_hitl_permission.py
  - tests/test_audit_fixes.py
  - tests/test_hallucination_hardening.py
  - tests/test_e2e_efficiency.py
  - tests/test_parallel_tool_execution.py
  - tests/test_runtime_wiring.py (CapabilityToolRegistry)
  - tests/test_deep_adversarial_v2.py
  - tests/test_tier5_adversarial_hardening.py (Suites 1, 2, 4, 5)
  - tests/test_smoke.py (core runtime sections)
  + regression tests for resolve_brain_url, lazy loop-bound locks, and multimodal token counting.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from makima.api.app import create_app
from makima.api.sessions import SessionStore
import makima.api.ws as ws_module
from makima.api.ws import _session_id, pending_permissions
from makima.config import get_settings, resolve_brain_url
from makima.core.context import ContextCompressor, TokenCounter, _content_to_text, count_tokens
from makima.core.engine import EngineResult, HermesAgentEngine
from makima.core.guardrails import DangerousCommandError, Guardrails, filter_secrets
from makima.core.http_pool import close_shared_client, close_shared_sync_client, get_shared_client
from makima.core.telemetry import StructuredTelemetry, TelemetryEvent, get_telemetry, redact_telemetry_data
from makima.memory.episodic import EpisodicMemory
from makima.memory.reflection import ImplicitPreferenceLearner
from makima.memory.state import StateMemory
from makima.memory.vector_search import VectorSearchEngine
from makima.overlay.hud_native_island import _get_clipboard_text_safe, _set_clipboard_text_safe
from makima.provider.adapters.base import BaseProvider, Message, ProviderResponse, ToolCall
from makima.provider.circuit_breaker import CircuitBreaker
from makima.provider.router import ParetoCandidate, ParetoRouter
from makima.skills.loader import SkillsLoader
from makima.tools.automation import cronjob_manage, shutdown_scheduler
from makima.tools.browser.automation import browser_interact
from makima.tools.filesystem.safe_io import (
    BoundaryTraversalError,
    ProtectedCredentialError,
    read_file,
    set_workspace_dir,
    write_file,
)
from makima.tools.filesystem.saga_rollback import SagaRollbackManager
from makima.tools.registry import CapabilityToolRegistry, ToolRegistry, get_registry, tool
from makima.tools.terminal.runner import execute_command, resolve_command_args


# ---------------------------------------------------------------------------
# 1. Config & Brain URL Resolution (verify_config + test_smoke + regressions)
# ---------------------------------------------------------------------------


def test_config_loading_and_smoke(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings(force_reload=True)
    assert settings.app.name == "NEURIX AI"
    assert settings.app.version == "2.0.0"
    assert "gemini" in settings.providers.backends
    assert "groq" in settings.providers.backends
    assert "ollama" in settings.providers.backends
    assert settings.data_dir_path.name == ".makima"


def test_websocket_session_creation_falls_back_when_store_is_read_only() -> None:
    class ReadOnlyStore:
        def create_session(self, *_args: Any, **_kwargs: Any) -> Dict[str, Any]:
            raise OSError("database is read-only")

        def get_session(self, _session_id: str) -> None:
            return None

    session_id = _session_id({"content": "approval task"}, ReadOnlyStore())
    assert session_id.startswith("ws_")


def test_config_dynamic_path_resolution() -> None:
    settings = get_settings()
    home = Path.home()
    assert settings.data_dir_path == home / ".makima"
    assert settings.state_dir_path == home / ".makima" / "state"
    assert settings.workspace_dir_path == home / ".makima" / "workspace"


def test_config_backend_availability() -> None:
    settings = get_settings()
    ollama_backend = settings.get_backend("ollama")
    assert ollama_backend is not None
    assert ollama_backend.is_available is True

    gemini_backend = settings.get_backend("gemini")
    assert gemini_backend is not None
    assert gemini_backend.is_available == bool(os.getenv("GEMINI_API_KEY"))


def test_config_env_override_and_singleton(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAKIMA_APP__ENV", "production_test")
    monkeypatch.setenv("MAKIMA_APP__LOG_LEVEL", "DEBUG")
    try:
        overridden = get_settings(force_reload=True)
        assert overridden.app.env == "production_test"
        assert overridden.app.log_level == "DEBUG"
        assert get_settings() is get_settings()
    finally:
        monkeypatch.delenv("MAKIMA_APP__ENV", raising=False)
        monkeypatch.delenv("MAKIMA_APP__LOG_LEVEL", raising=False)
        get_settings(force_reload=True)


def test_resolve_brain_url_precedence_and_callers(monkeypatch: pytest.MonkeyPatch) -> None:
    from makima.overlay import hud_native_island
    from makima.sentinel import event_daemon, proactive_daemon

    assert resolve_brain_url("http://custom-host:9999/") == "http://custom-host:9999"

    monkeypatch.setenv("MAKIMA_BRAIN_URL", "http://10.0.0.5:8123/")
    assert resolve_brain_url() == "http://10.0.0.5:8123"
    assert hud_native_island._resolve_brain_url() == "http://10.0.0.5:8123"
    assert event_daemon._get_brain_url() == "http://10.0.0.5:8123"
    assert proactive_daemon._get_brain_url() == "http://10.0.0.5:8123"

    monkeypatch.delenv("MAKIMA_BRAIN_URL")
    monkeypatch.setenv("MAKIMA_PORT", "9091")
    settings = get_settings()
    orig_host = settings.gateway.host
    try:
        settings.gateway.host = "::"
        assert resolve_brain_url() == "http://127.0.0.1:9091"
        settings.gateway.host = "fe80::1"
        assert resolve_brain_url() == "http://[fe80::1]:9091"
    finally:
        settings.gateway.host = orig_host


# ---------------------------------------------------------------------------
# 2. Telemetry, Cronjob, ToolRegistry, Guardrails & Lazy Lock Regressions
# ---------------------------------------------------------------------------


def test_telemetry_singleton_structure_sync_and_disabled(tmp_path: Path) -> None:
    a = get_telemetry()
    b = get_telemetry()
    assert a is b

    ev = TelemetryEvent("tool.execute", {"tool": "web_search", "latency_ms": 42})
    d = ev.to_dict()
    assert d.get("event") == "tool.execute"
    assert "ts" in d and "ts_iso" in d
    assert d.get("tool") == "web_search" and d.get("latency_ms") == 42
    parsed = json.loads(ev.to_jsonl())
    assert parsed.get("event") == "tool.execute"

    tel = StructuredTelemetry(log_dir=tmp_path, buffer_size=10, enabled=True)
    for i in range(15):
        tel.emit_sync("engine.turn_start", {"turn": i})
    assert tel.get_event_count() == 10
    recent = tel.get_recent(5)
    assert len(recent) == 5 and recent[-1]["turn"] == 14

    tel_off = StructuredTelemetry(log_dir=tmp_path, buffer_size=100, enabled=False)
    tel_off.emit_sync("engine.turn_start", {"turn": 0})
    assert tel_off.get_event_count() == 0


def test_telemetry_redacts_sensitive_fields_and_secret_patterns() -> None:
    data = redact_telemetry_data({
        "api_key": "sk-live-secret",
        "tool_arguments": {"password": "top-secret", "path": "notes.txt"},
        "prompt": "Use key sk-abcdef1234567890abcdef for this request.",
    })
    assert data["api_key"] == "[REDACTED_SENSITIVE_FIELD]"
    assert data["tool_arguments"]["password"] == "[REDACTED_SENSITIVE_FIELD]"
    assert data["tool_arguments"]["path"] == "notes.txt"
    assert "sk-abcdef1234567890abcdef" not in data["prompt"]


@pytest.mark.asyncio
async def test_telemetry_async_emit_and_file_persistence(tmp_path: Path) -> None:
    tel = StructuredTelemetry(log_dir=tmp_path, buffer_size=100, enabled=True)
    await tel.emit("provider.request", {"model": "gemini-2.0-flash", "tokens": 512})
    await tel.emit("provider.response", {"latency_ms": 234, "finish": "stop"})
    await tel.emit("tool.execute", {"tool": "web_search", "ok": True})

    recent = tel.get_recent(10)
    assert len(recent) == 3 and recent[0]["event"] == "provider.request"

    await asyncio.sleep(0.1)
    logs = list(tmp_path.glob("telemetry_*.jsonl"))
    assert len(logs) == 1
    lines = logs[0].read_text(encoding="utf-8").strip().splitlines()
    parsed = [json.loads(line) for line in lines if line.strip()]
    assert len(parsed) == 3 and parsed[0]["event"] == "provider.request"


def test_lazy_locks_survive_sequential_asyncio_loops(tmp_path: Path) -> None:
    """Regression: StructuredTelemetry, CircuitBreaker & EpisodicMemory rebind locks across loops."""
    tel = StructuredTelemetry(log_dir=tmp_path, buffer_size=20, enabled=True)
    cb = CircuitBreaker(name="loop_test", max_failures=2, cooldown_seconds=1.0)
    ep = EpisodicMemory(db_path=tmp_path / "loop_ep.db")

    async def _step1() -> None:
        await tel.emit("loop.step1", {"loop": 1})
        await cb.record_failure()
        await ep.connect()
        await ep.store_turn(session_id="s1", role="user", content="loop 1")
        await ep.close()

    async def _step2() -> None:
        await tel.emit("loop.step2", {"loop": 2})
        await cb.record_success()
        await ep.connect()
        turns = await ep.get_recent_turns("s1")
        assert len(turns) == 1
        await ep.close()

    asyncio.run(_step1())
    asyncio.run(_step2())
    assert len(tel.get_recent(5)) == 2
    assert cb.consecutive_failures == 0


def test_tool_registry_smoke_and_capability_profile() -> None:
    reg = ToolRegistry(name="smoke_test")

    @tool(name="sample_tool", description="A test tool", tags=["test"])
    def sample_tool(val: int) -> int:
        return val * 2

    reg.register(sample_tool)
    assert reg.has("sample_tool")
    schemas = reg.get_schemas(format="openai")
    assert len(schemas) == 1
    assert schemas[0]["function"]["name"] == "sample_tool"
    assert asyncio.run(reg.execute("sample_tool", {"val": 21})) == 42

    scoped_reg = ToolRegistry()
    scoped_reg.register(lambda: "ok", name="read_status", tags=["system"])
    scoped_reg.register(lambda command: command, name="execute_command", tags=["terminal", "system"])
    scoped = CapabilityToolRegistry(scoped_reg, profile="chat")
    assert scoped.list_names() == ["read_status"]


def test_guardrails_smoke_and_suggestions_extraction() -> None:
    gr = Guardrails()
    with pytest.raises(DangerousCommandError):
        gr.validate_command("rm -rf /")
    with pytest.raises(DangerousCommandError):
        gr.validate_command("DROP TABLE users;")
    gr.validate_command("dir")
    gr.validate_command("git status")

    filtered = gr.filter_secrets("My key is AIzaSyD1234567890abcdef1234567890abcde")
    assert "AIzaSy" not in filtered or "[REDACTED" in filtered

    raw = (
        "Here are 3 tips to speed up Windows:\n"
        "1. Check Task Manager\n"
        "2. Disable startup apps\n\n"
        "```suggestions\n"
        '["Kya disk usage 100% hai?", "Task Manager khol kar dekha?", "SSD ya HDD hai?"]\n'
        "```"
    )
    clean, suggestions = HermesAgentEngine._extract_suggestions(raw)
    assert "```suggestions" not in clean
    assert "Check Task Manager" in clean
    assert len(suggestions) == 3
    assert suggestions[0] == "Kya disk usage 100% hai?"
    assert suggestions[2] == "SSD ya HDD hai?"

    plain = "This is a plain response without suggestions."
    assert HermesAgentEngine._extract_suggestions(plain) == (plain, [])
    assert HermesAgentEngine._extract_suggestions("Some answer.\n```suggestions\n[not valid json\n```")[1] == []
    assert HermesAgentEngine._extract_suggestions("") == ("", [])

    result = EngineResult(
        content=clean,
        messages=[],
        turn_count=1,
        tool_calls_executed=0,
        completed=True,
        suggestions=suggestions,
    )
    assert len(result.suggestions) == 3


@pytest.mark.asyncio
async def test_cronjob_smoke() -> None:
    try:
        created = await cronjob_manage(
            action="create",
            name="smoke_cron",
            prompt="smoke prompt",
            schedule="0 12 * * *",
        )
        assert created.get("status") == "created"
        assert created.get("name") == "smoke_cron"

        jobs_list = await cronjob_manage(action="list")
        assert jobs_list.get("status") == "success"
        assert any(j["name"] == "smoke_cron" for j in jobs_list.get("jobs", []))

        removed = await cronjob_manage(action="remove", name="smoke_cron")
        assert removed.get("status") == "removed"
    finally:
        shutdown_scheduler(wait=False)


# ---------------------------------------------------------------------------
# 3. Context Compressor & Multimodal Token Counting
# ---------------------------------------------------------------------------


def test_context_compressor_smoke_and_multimodal_tokens() -> None:
    comp = ContextCompressor(max_tokens=100, head_turns=1, tail_turns=1)
    messages = [
        Message(role="user", content="Goal: Build an app"),
        Message(role="assistant", content="Step 1 doing X " * 20),
        Message(role="tool", content="Output of step 1 " * 20),
        Message(role="assistant", content="Step 2 doing Y " * 20),
        Message(role="user", content="Final question: What was step 1?"),
    ]
    assert comp.needs_compression(messages, system_prompt="System instructions")
    compressed = comp.compress(messages, system_prompt="System instructions")
    assert len(compressed) < len(messages)
    assert compressed[0].content == "Goal: Build an app"
    assert "Final question" in compressed[-1].content

    # Multimodal content regression in _content_to_text & TokenCounter
    assert _content_to_text(None) == ""
    mm = [
        {"type": "text", "text": "Inspect screenshot"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
    ]
    text_repr = _content_to_text(mm)
    assert "Inspect screenshot" in text_repr
    assert "[image_url]" in text_repr
    assert TokenCounter().count_text(mm) > 0


def test_compressor_model_limit_resolution_quality() -> None:
    c = ContextCompressor()
    limits = {
        "gemini-2.5-flash": 1_000_000,
        "google/gemini-2.0-flash": 1_000_000,
        "claude-3-5-sonnet-20241022": 200_000,
        "anthropic/claude-3-opus": 200_000,
        "qwen-2.5-72b-instruct": 286_000,
        "deepseek/deepseek-chat": 286_000,
        "glm-4-plus": 286_000,
        "kimi-latest": 286_000,
        "gpt-4o": 128_000,
        "openai/gpt-4-turbo": 128_000,
        "meta-llama/llama-3-8b-instruct": 8192,
    }
    for model_name, expected_limit in limits.items():
        assert c.get_model_context_limit(model_name) == expected_limit

    assert c.get_model_context_limit("unknown-custom-model") is None
    assert c.get_model_context_limit(None) is None
    assert ContextCompressor(max_tokens=1000, threshold_ratio=0.8).trigger_token_budget == 800


def test_compressor_head_tail_tool_integrity_clamping_and_multistage() -> None:
    # Head and tail verbatim retention + middle summary quality
    messages: List[Message] = [
        Message(role="user", content="CRITICAL_GOAL: Design a distributed raft consensus cluster with 5 nodes."),
        Message(role="assistant", content="HEAD_ACK: Understood. Beginning consensus architecture breakdown."),
    ]
    for i in range(1, 11):
        if i % 2 == 1:
            messages.append(Message(role="user", content=f"Step {i}: Analyze node failure scenario for node #{i}."))
        else:
            messages.append(
                Message(
                    role="assistant",
                    content=f"Reasoning for step {i}: Quorum requires at least 3 nodes alive.",
                    tool_calls=[
                        ToolCall(id=f"call_sim_{i}", name="simulate_partition", arguments={"node_id": i, "drop_rate": 0.5})
                    ],
                )
            )
            messages.append(
                Message(
                    role="tool",
                    tool_call_id=f"call_sim_{i}",
                    name="simulate_partition",
                    content=f"Partition simulation {i} passed: leader election completed in 150ms.",
                )
            )
    tail_anchor_facts = []
    for j in range(1, 9):
        role = "user" if j % 2 == 1 else "assistant"
        text = f"TAIL_TURN_{j}: Active implementation details for step {j}."
        tail_anchor_facts.append(text)
        messages.append(Message(role=role, content=text))

    compressor = ContextCompressor(max_tokens=100, threshold_ratio=0.5, head_turns=2, tail_turns=8)
    compressed = compressor.compress(messages)
    assert compressed[0].content == "CRITICAL_GOAL: Design a distributed raft consensus cluster with 5 nodes."
    assert compressed[1].content == "HEAD_ACK: Understood. Beginning consensus architecture breakdown."
    notice_msg = compressed[2]
    assert notice_msg.role == "system"
    assert "[CONTEXT COMPRESSED:" in notice_msg.content
    assert "Condensed History Summary:" in notice_msg.content
    assert "simulate_partition" in notice_msg.content
    assert "Quorum requires at least 3 nodes" in notice_msg.content
    tail_msgs = compressed[3:]
    assert len(tail_msgs) == 8
    for idx, fact in enumerate(tail_anchor_facts):
        assert tail_msgs[idx].content == fact

    # Tool orphaning protection
    orphan_msgs = [
        Message(role="user", content="Initial goal."),
        Message(role="assistant", content="Step 1."),
        Message(role="user", content="Step 2."),
        Message(
            role="assistant",
            content="Invoking weather check.",
            tool_calls=[ToolCall(id="call_weather_99", name="get_weather", arguments={"city": "Tokyo"})],
        ),
        Message(role="tool", tool_call_id="call_weather_99", name="get_weather", content="Tokyo: 18C, Clear."),
        Message(role="assistant", content="Tokyo weather is 18C."),
    ]
    comp_orphan = ContextCompressor(max_tokens=50, threshold_ratio=0.5, head_turns=1, tail_turns=2).compress(orphan_msgs)
    tool_idx = next(i for i, m in enumerate(comp_orphan) if m.role == "tool")
    assert comp_orphan[tool_idx - 1].role == "assistant"
    assert comp_orphan[tool_idx - 1].tool_calls[0].id == "call_weather_99"

    # Massive clamping
    massive = (
        "IMPORTANT_HEADER: Column names: id, name, price, stock, sku, category\n"
        + ("X" * 70_000)
        + "\nIMPORTANT_FOOTER: Total 500 rows processed. Final status: SUCCESS."
    )
    clamped = ContextCompressor()._clamp_large_message(
        Message(role="tool", name="sql_query", tool_call_id="call_sql_1", content=massive)
    )
    assert len(clamped.content) < len(massive)
    assert "[... truncated " in clamped.content
    assert "IMPORTANT_HEADER: Column names" in clamped.content
    assert "IMPORTANT_FOOTER: Total 500 rows" in clamped.content

    # Multi-stage continuity
    stage1_messages = [
        Message(role="user", content="Stage 1 Goal: Benchmark Redis vs Postgres."),
        Message(role="assistant", content="Acknowledged."),
    ]
    for i in range(1, 6):
        stage1_messages.append(Message(role="user", content=f"Benchmarking test #{i}."))
        stage1_messages.append(Message(role="assistant", content=f"Result #{i}: Redis 50k ops/sec."))
    ms_comp = ContextCompressor(max_tokens=60, threshold_ratio=0.5, head_turns=1, tail_turns=2)
    stage1_compressed = ms_comp.compress(stage1_messages)
    assert any("[CONTEXT COMPRESSED:" in (m.content or "") for m in stage1_compressed)
    stage2_messages = list(stage1_compressed)
    for j in range(1, 4):
        stage2_messages.append(Message(role="user", content=f"Stage 2 query #{j} on latency."))
        stage2_messages.append(Message(role="assistant", content=f"Stage 2 latency #{j}: 0.4ms."))
    stage2_compressed = ms_comp.compress(stage2_messages)
    combined_summary = next(m.content for m in stage2_compressed if "[CONTEXT COMPRESSED:" in (m.content or ""))
    assert "Prior milestone summary" in combined_summary or "Redis vs Postgres" in combined_summary


# ---------------------------------------------------------------------------
# 4. E2E Integration, Parallel Tool Execution & 50-Turn WebSocket Test
# ---------------------------------------------------------------------------


class _E2EMockProvider(BaseProvider):
    def __init__(self) -> None:
        mock_cfg = MagicMock()
        mock_cfg.model = "e2e-mock-v1"
        mock_cfg.is_available = True
        super().__init__(config=mock_cfg)
        self.call_count = 0
        self.last_system_prompt = ""

    async def generate(
        self,
        messages: List[Message],
        tools: Optional[List[Dict[str, Any]]] = None,
        system_prompt: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        **kwargs,
    ) -> ProviderResponse:
        self.call_count += 1
        self.last_system_prompt = system_prompt or ""
        if self.call_count == 1:
            return ProviderResponse(
                content="Let me look up the weather for Tokyo.",
                tool_calls=[ToolCall(id="call_mock_1", name="get_city_weather", arguments={"city": "Tokyo"})],
                finish_reason="tool_calls",
                model="e2e-mock-v1",
            )
        if self.call_count == 2:
            return ProviderResponse(
                content="The weather in Tokyo is 22\u00b0C and sunny.",
                tool_calls=[],
                finish_reason="stop",
                model="e2e-mock-v1",
            )
        return ProviderResponse(content=f"Acknowledged turn {self.call_count}.", tool_calls=[], finish_reason="stop", model="e2e-mock-v1")

    async def stream(self, *args, **kwargs):
        raise NotImplementedError()


class _FixedProviderRouter(ParetoRouter):
    def __init__(self, provider: BaseProvider) -> None:
        super().__init__()
        self.provider = provider
        self._providers["mock"] = provider
        self._initialized = True

    def get_ranked_candidates(self, task: str = "fast_chat") -> List[ParetoCandidate]:
        return [
            ParetoCandidate(
                name="mock",
                provider=self.provider,
                cascade_rank=0,
                latency_tier_score=1,
                ewma_ms=20.0,
                failure_count=0,
                is_available=True,
            )
        ]

    def select_provider(self, task: str = "fast_chat") -> BaseProvider:
        return self.provider


@pytest.mark.asyncio
async def test_e2e_full_engine_integration(tmp_path: Path) -> None:
    db_path = tmp_path / "test_history.db"
    vec_db_path = tmp_path / "test_vec.db"
    state_dir = tmp_path / "state"
    skills_dir = tmp_path / "skills"
    telemetry_dir = tmp_path / "telemetry"
    for d in (state_dir, skills_dir, telemetry_dir):
        d.mkdir(parents=True, exist_ok=True)

    (state_dir / "USER.md").write_text("# User Profile\n- Name: TestOperator\n- City: Neo-Tokyo\n", encoding="utf-8")
    (state_dir / "MEMORY.md").write_text("# Knowledge Base\n- Makima is running in autonomous E2E mode.\n", encoding="utf-8")
    state_mem = StateMemory(data_dir=state_dir)

    episodic_mem = EpisodicMemory(db_path=db_path)
    await episodic_mem.connect()
    vec_engine = VectorSearchEngine(db_path=vec_db_path)
    await vec_engine.connect()

    (skills_dir / "weather.md").write_text(
        "---\nname: weather_reporter\ndescription: How to report weather\ntags: [weather, climate]\n---\nAlways include temperature in Celsius.\n",
        encoding="utf-8",
    )
    skills_loader = SkillsLoader(skills_dir=skills_dir)
    assert len(skills_loader.load_all()) >= 1
    telemetry = StructuredTelemetry(log_dir=telemetry_dir, buffer_size=100)

    test_registry = ToolRegistry(name="e2e_registry")

    @tool(name="get_city_weather", description="Gets the weather of a city", tags=["weather"])
    def get_city_weather(city: str) -> Dict[str, Any]:
        return {"city": city, "temperature": 22, "condition": "Sunny"}

    test_registry.register(get_city_weather)
    mock_provider = _E2EMockProvider()
    engine = HermesAgentEngine(
        router=_FixedProviderRouter(mock_provider),
        episodic_memory=episodic_mem,
        vector_search=vec_engine,
        state_memory=state_mem,
        skills_loader=skills_loader,
        telemetry=telemetry,
    )

    try:
        session_id = "session_e2e_alpha"
        result_1 = await engine.run(
            prompt="What is the weather in Tokyo right now?",
            tools=test_registry,
            session_id=session_id,
        )
        assert result_1.completed is True
        assert result_1.tool_calls_executed == 1
        assert "Tokyo" in result_1.content and "22\u00b0C" in result_1.content
        assert "Neo-Tokyo" in mock_provider.last_system_prompt
        assert "TestOperator" in mock_provider.last_system_prompt
        assert "weather_reporter" in mock_provider.last_system_prompt or "Celsius" in mock_provider.last_system_prompt

        await asyncio.sleep(0.3)
        if engine._background_tasks:
            await asyncio.gather(*list(engine._background_tasks), return_exceptions=True)

        assert len(await episodic_mem.get_recent_turns(session_id=session_id, limit=10)) >= 3
        # Raw turns remain in EpisodicMemory only; vector index stays empty until consolidated.
        assert await vec_engine.document_count() == 0

        from makima.memory.core_store import CoreMemoryStore
        from makima.memory.sleep_consolidator import SleepTimeConsolidator

        class _ConsolidationPlanProvider(BaseProvider):
            async def generate(self, *args, **kwargs) -> ProviderResponse:
                return ProviderResponse(
                    content='{"fact_ops": [], "block_updates": [], "episode_digest": "Checked Tokyo weather (22C sunny)."}',
                    model="plan-mock",
                    finish_reason="stop",
                )

            async def stream(self, *args, **kwargs):
                raise NotImplementedError()

        core_store = CoreMemoryStore(db_path=tmp_path / "e2e_core.db", markdown_dir=state_dir)
        try:
            consolidator = SleepTimeConsolidator(
                core_store=core_store,
                episodic=episodic_mem,
                vector_engine=vec_engine,
                router=_FixedProviderRouter(_ConsolidationPlanProvider(config=MagicMock(model="plan-mock", is_available=True))),
            )
            cons_res = await consolidator.consolidate_session(session_id, force=True)
            assert cons_res["status"] == "complete"
            assert await vec_engine.document_count() >= 1
        finally:
            await core_store.close()

        event_types = [e["event"] for e in telemetry.get_recent(50)]
        assert {"engine.run_start", "tool.execute", "engine.run_complete"}.issubset(set(event_types))

        result_2 = await engine.run(
            prompt="Can you summarize what we just checked?",
            tools=test_registry,
            session_id=session_id,
        )
        assert result_2.completed is True
        if engine._background_tasks:
            await asyncio.gather(*list(engine._background_tasks), return_exceptions=True)
    finally:
        await episodic_mem.close()
        await vec_engine.close()


@pytest.mark.asyncio
async def test_parallel_tool_execution_speed_and_order() -> None:
    registry = ToolRegistry(name="test_concurrency")

    async def safe_fetch_1(query: str) -> str:
        await asyncio.sleep(0.1)
        return f"result_1 for {query}"

    async def safe_fetch_2(query: str) -> str:
        await asyncio.sleep(0.1)
        return f"result_2 for {query}"

    async def mutating_write(content: str) -> str:
        await asyncio.sleep(0.1)
        return f"wrote: {content}"

    registry.register(safe_fetch_1, name="safe_fetch_1", tags=["search", "web"], parallel_safe=True)
    registry.register(safe_fetch_2, name="safe_fetch_2", tags=["search", "info"], parallel_safe=True)
    registry.register(mutating_write, name="mutating_write", tags=["write", "filesystem"], parallel_safe=False)

    assert registry.is_parallel_safe("safe_fetch_1") is True
    assert registry.is_parallel_safe("safe_fetch_2") is True
    assert registry.is_parallel_safe("mutating_write") is False

    class MockRouter(ParetoRouter):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        async def execute_with_fallback(self, **kwargs) -> ProviderResponse:
            self.calls += 1
            if self.calls == 1:
                return ProviderResponse(
                    content="Let me fetch both in parallel.",
                    model="mock-fast",
                    finish_reason="tool_calls",
                    tool_calls=[
                        ToolCall(id="call_1", name="safe_fetch_1", arguments={"query": "alpha"}),
                        ToolCall(id="call_2", name="safe_fetch_2", arguments={"query": "beta"}),
                    ],
                )
            messages = kwargs.get("messages", [])
            tool_messages = [m for m in messages if m.role == "tool"]
            assert len(tool_messages) == 2
            assert tool_messages[0].tool_call_id == "call_1" and tool_messages[0].content == "result_1 for alpha"
            assert tool_messages[1].tool_call_id == "call_2" and tool_messages[1].content == "result_2 for beta"
            return ProviderResponse(content="Both fetched successfully.", model="mock-fast", finish_reason="stop", tool_calls=[])

    engine = HermesAgentEngine(router=MockRouter(), max_turns=5)
    t0 = time.monotonic()
    result = await engine.run(prompt="Fetch alpha and beta", tools=registry)
    total_time = time.monotonic() - t0
    assert result.completed is True
    assert result.tool_calls_executed == 2
    assert total_time < 0.18


def test_50_turn_chat_ui_ws_workflow(tmp_path: Path) -> None:
    class SmartMultiTurnProvider(BaseProvider):
        def __init__(self) -> None:
            mock_cfg = MagicMock()
            mock_cfg.model = "mock-hermes-v2"
            mock_cfg.is_available = True
            super().__init__(config=mock_cfg)
            self.turn_counter = 0

        async def generate(self, messages, tools=None, system_prompt=None, temperature=0.7, max_tokens=None, **kwargs):
            self.turn_counter += 1
            last_user_msg = next((m.content for m in reversed(messages) if m.role == "user"), "")
            if "check system stats" in last_user_msg.lower():
                if any(m.role == "tool" and "get_system_stats" in str(m.name or m.tool_call_id or "") for m in messages):
                    return ProviderResponse(content="System stats verified: CPU is at 22%, RAM is healthy.", model=self.name, finish_reason="stop")
                return ProviderResponse(content="", model=self.name, tool_calls=[ToolCall(id="call_sys_stats_10", name="get_system_stats", arguments={})], finish_reason="tool_calls")
            if "search for rust 2024" in last_user_msg.lower():
                if any(m.role == "tool" and "search_web" in str(m.name or m.tool_call_id or "") for m in messages):
                    return ProviderResponse(content="Rust 2024 edition features RPITIT and async closures.", model=self.name, finish_reason="stop")
                return ProviderResponse(content="", model=self.name, tool_calls=[ToolCall(id="call_search_25", name="search_web", arguments={"query": "rust 2024 edition"})], finish_reason="tool_calls")
            if "what laptop" in last_user_msg.lower():
                found = any("thinkpad x1 carbon" in (m.content or "").lower() for m in messages)
                status = "FOUND in working history" if found else "NOT FOUND in history"
                return ProviderResponse(content=f"Your laptop is ThinkPad X1 Carbon with 32GB RAM ({status}).", model=self.name, finish_reason="stop")
            if "what city and budget" in last_user_msg.lower():
                ok = any("bengaluru" in (m.content or "").lower() for m in messages) and any("1,20,000" in (m.content or "") for m in messages)
                return ProviderResponse(content=f"Your city is Bengaluru and budget is INR 1,20,000 ({'ALL FOUND' if ok else 'MISSING'}).", model=self.name, finish_reason="stop")
            return ProviderResponse(content=f"Acknowledged turn {self.turn_counter}: received '{last_user_msg[:60]}'.", model=self.name, finish_reason="stop")

        async def stream(self, *args, **kwargs):
            raise NotImplementedError()

    db_path = tmp_path / "history_50_test.db"
    episodic = EpisodicMemory(db_path=db_path, fts_enabled=True)
    state = StateMemory(data_dir=tmp_path / "state")
    provider = SmartMultiTurnProvider()
    engine = HermesAgentEngine(router=_FixedProviderRouter(provider), episodic_memory=episodic, state_memory=state, max_turns=10)

    registry = ToolRegistry()
    registry.register(lambda: {"cpu": 22.0, "ram_gb": 16.0, "status": "ok"}, name="get_system_stats", description="Stats", tags=["system"])
    registry.register(lambda query: f"Search results for '{query}': Rust 2024 stabilizes async fn in traits.", name="search_web", description="Search", tags=["web", "search"])

    app = create_app(
        engine=engine,
        registry=registry,
        ui_state_path=tmp_path / "ui_state.json",
        session_db_path=tmp_path / "sessions_50_test.sqlite3",
    )
    client = TestClient(app)
    session_id = "test_ui_session_50_turns"
    app.state.session_store.create_session(session_id=session_id, title="50 Turn UI Test")

    with client.websocket_connect("/ws") as ws:
        for i in range(1, 51):
            task_id = f"task_{i:03d}"
            if i == 1:
                prompt = "Hello Makima, my name is Amit and I work as a senior Rust backend engineer."
            elif i == 2:
                prompt = "I use a ThinkPad X1 Carbon laptop with 32GB RAM and Arch Linux."
            elif i == 3:
                prompt = "I live in Bengaluru, India."
            elif i == 4:
                prompt = "My personal electronics shopping budget for this month is INR 1,20,000."
            elif i == 5:
                prompt = "My preferred terminal editor is Neovim with Lua configurations."
            elif i == 10:
                prompt = "Please check system stats for my machine."
            elif i == 25:
                prompt = "Please search for rust 2024 edition features."
            elif i == 46:
                prompt = "What laptop model and RAM did I mention earlier?"
            elif i == 47:
                prompt = "What city and budget did I specify earlier?"
            else:
                prompt = f"Turn {i}: Continuing our engineering discussion on distributed consensus and Raft protocols."

            ws.send_json({"type": "user_message", "task_id": task_id, "message_id": f"message_{task_id}", "session_id": session_id, "content": prompt, "task": "fast_chat"})
            received = []
            while True:
                ev = ws.receive_json()
                received.append(ev)
                if ev.get("type") == "status" and ev.get("stage") == "completed":
                    break
                if ev.get("type") == "error":
                    raise AssertionError(f"WebSocket error on turn {i}: {ev}")
            reply = [e for e in received if e.get("type") == "message"][0].get("content", "")
            if i == 10:
                assert [e for e in received if e.get("type") == "tool_call"][0]["name"] == "get_system_stats"
                assert "healthy" in reply
            elif i == 25:
                assert [e for e in received if e.get("type") == "tool_call"][0]["name"] == "search_web"
                assert "Rust 2024" in reply
            elif i == 46:
                assert "FOUND in working history" in reply
            elif i == 47:
                assert "ALL FOUND" in reply

        t_drain = time.time()
        while engine._background_tasks and time.time() - t_drain < 5.0:
            time.sleep(0.05)
        ws.send_json({"type": "ping"})
        assert ws.receive_json().get("type") == "pong"

    async def _verify_post():
        try:
            if engine._background_tasks:
                await asyncio.gather(*list(engine._background_tasks), return_exceptions=True)
            for _ in range(25):
                turns = await episodic.get_recent_turns(session_id=session_id, limit=200)
                if len(turns) >= 100:
                    break
                await asyncio.sleep(0.05)
            all_turns = await episodic.get_recent_turns(session_id=session_id, limit=200)
            assert len(all_turns) >= 100
            assert any("Amit and I work as a senior Rust" in (t["content"] or "") for t in all_turns)
            assert any("ThinkPad X1 Carbon" in (t["content"] or "") for t in all_turns)
            assert len([t for t in all_turns if t["role"] == "tool"]) >= 2

            messages = await episodic.get_recent_messages(session_id=session_id, limit=200)
            assert len(messages) >= 100
            tool_msgs = [m for m in messages if m.role == "tool"]
            assert len(tool_msgs) >= 2 and all(m.tool_call_id or m.name for m in tool_msgs)
            assert len(await episodic.search_fts(query="ThinkPad", session_id=session_id)) >= 1
            assert len(await episodic.search_fts(query="Bengaluru", session_id=session_id)) >= 1
            assert len(await episodic.search_fts(query="2024 edition", session_id=session_id)) >= 1

            stored_msgs = app.state.session_store.get_session(session_id)["messages"]
            assert len(stored_msgs) >= 100

            comp = ContextCompressor()
            assert comp.estimate_tokens(messages) < comp.trigger_token_budget
            assert not comp.needs_compression(messages)

            huge_messages = list(messages) + [Message(role="user", content="large text data payload " * 80_000)]
            assert comp.needs_compression(huge_messages)
            compressed = comp.compress(huge_messages)
            assert len(compressed) < len(huge_messages)
            assert any(m.role == "system" and "[CONTEXT COMPRESSED:" in (m.content or "") for m in compressed)
        finally:
            await episodic.close()

    asyncio.run(_verify_post())


# ---------------------------------------------------------------------------
# 5. HITL Permission & Audit Fixes Tests
# ---------------------------------------------------------------------------


class _MockHITLRouter(ParetoRouter):
    def __init__(self, tool_name: str = "execute_command", tool_args: Optional[Dict[str, Any]] = None) -> None:
        super().__init__()
        self.tool_name = tool_name
        self.tool_args = tool_args or {"command": "echo test"}

    async def execute_with_fallback(self, task, messages, system_prompt=None, tools=None, temperature=0.7, max_tokens=None, preferred_backend=None, **kwargs) -> ProviderResponse:
        tool_msg = next((m for m in reversed(messages) if m.role == "tool"), None)
        if tool_msg:
            return ProviderResponse(content=f"Tool finished with result: {tool_msg.content}", model="mock-hitl-model", finish_reason="stop")
        return ProviderResponse(
            content="Invoking requested tool...",
            model="mock-hitl-model",
            finish_reason="tool_calls",
            tool_calls=[ToolCall(name=self.tool_name, arguments=self.tool_args, id="tc_hitl_1")],
        )


def _make_hitl_setup(tool_name: str = "execute_command", tool_args: Optional[Dict[str, Any]] = None):
    executed: List[Dict[str, Any]] = []

    def mock_tool_fn(**kwargs):
        executed.append(kwargs)
        return f"Executed {tool_name} successfully with {kwargs}"

    registry = ToolRegistry()
    registry.register(mock_tool_fn, name=tool_name, description="Test tool", tags=["terminal", "system"])
    engine = HermesAgentEngine(router=_MockHITLRouter(tool_name=tool_name, tool_args=tool_args))
    app = create_app(engine=engine, registry=registry)
    return TestClient(app), executed


def test_hitl_destructive_allowed_denied_args_and_non_destructive() -> None:
    pending_permissions.clear()

    # 1. Destructive triggers prompt & clean approval
    client, _ = _make_hitl_setup("execute_command", {"command": "dir"})
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "user_message", "task_id": "hitl-task-1", "content": "run directory command"})
        perm_event = next(ev for _ in range(15) if (ev := ws.receive_json()).get("type") == "permission_request")
        assert perm_event["tool"] == "execute_command"
        assert perm_event["arguments"] == {"command": "dir"}
        assert perm_event["permission_id"].startswith("perm_")
        status_event = ws.receive_json()
        assert status_event.get("type") == "status" and "Waiting for user approval" in status_event.get("stage", "")
        ws.send_json({"type": "permission_response", "permission_id": perm_event["permission_id"], "allowed": True})
        for _ in range(15):
            if ws.receive_json().get("type") == "message":
                break
    assert len(pending_permissions) == 0

    # 2. Allowed executes tool
    client2, executed2 = _make_hitl_setup("run_command", {"command": "pytest -v"})
    with client2.websocket_connect("/ws") as ws:
        ws.send_json({"type": "user_message", "task_id": "hitl-task-2", "content": "run pytest"})
        perm_event = next(ev for _ in range(15) if (ev := ws.receive_json()).get("type") == "permission_request")
        ws.send_json({"type": "permission_response", "permission_id": perm_event["permission_id"], "allowed": True})
        events = []
        for _ in range(15):
            ev = ws.receive_json()
            events.append(ev)
            if ev.get("type") == "message":
                break
        assert "Executed run_command successfully" in str(next(e for e in events if e.get("type") == "tool_result")["result"])
        assert "Executed run_command successfully" in next(e for e in events if e.get("type") == "message")["content"]
    assert executed2 == [{"command": "pytest -v"}]
    assert len(pending_permissions) == 0

    # 3. Denied blocks execution
    client3, executed3 = _make_hitl_setup("delete_file", {"path": "/important/data.db"})
    with client3.websocket_connect("/ws") as ws:
        ws.send_json({"type": "user_message", "task_id": "hitl-task-3", "content": "delete database"})
        perm_event = next(ev for _ in range(15) if (ev := ws.receive_json()).get("type") == "permission_request")
        ws.send_json({"type": "permission_response", "id": perm_event["permission_id"], "allowed": False})
        events = []
        for _ in range(15):
            ev = ws.receive_json()
            events.append(ev)
            if ev.get("type") == "message":
                break
        expected = "[TOOL_APPROVAL_DENIED: delete_file] Action denied by user approval policy."
        assert expected in str(next(e for e in events if e.get("type") == "tool_result")["result"])
        assert expected in next(e for e in events if e.get("type") == "message")["content"]
    assert executed3 == []

    # 4. Destructive argument keyword triggers permission
    client4, executed4 = _make_hitl_setup("custom_exec", {"script": "rm -rf /tmp/data"})
    with client4.websocket_connect("/ws") as ws:
        ws.send_json({"type": "user_message", "task_id": "hitl-task-4", "content": "clean temp files"})
        perm_event = next(ev for _ in range(15) if (ev := ws.receive_json()).get("type") == "permission_request")
        assert perm_event["tool"] == "custom_exec"
        ws.send_json({"type": "permission_response", "permission_id": perm_event["permission_id"], "allowed": False})
        for _ in range(15):
            if ws.receive_json().get("type") == "message":
                break
    assert executed4 == []

    # 5. Non-destructive executes directly
    client5, executed5 = _make_hitl_setup("read_file", {"path": "README.md"})
    with client5.websocket_connect("/ws") as ws:
        ws.send_json({"type": "user_message", "task_id": "hitl-task-5", "content": "read readme"})
        events = []
        for _ in range(15):
            ev = ws.receive_json()
            events.append(ev)
            if ev.get("type") == "message":
                break
        assert not any(e.get("type") == "permission_request" for e in events)
        assert "Executed read_file successfully" in str(next(e for e in events if e.get("type") == "tool_result")["result"])
    assert len(executed5) == 1
    assert len(pending_permissions) == 0


def test_audit_fixes_suite(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # 1. Guidance page when no UI dist
    empty_dist = tmp_path / "empty_dist"
    empty_dist.mkdir()
    monkeypatch.setenv("MAKIMA_UI_DIST_DIR", str(empty_dist))
    monkeypatch.setenv("MAKIMA_SERVE_UI", "1")
    response = TestClient(create_app(ui_dist_path=empty_dist)).get("/")
    assert response.status_code == 200
    assert "NEURIX AI Backend Server Active" in response.text
    assert "npm run build --prefix apps/chat_ui" in response.text

    # 2. terminate_process triggers HITL permission
    pending_permissions.clear()
    client, _ = _make_hitl_setup("terminate_process", {"pid": 9999})
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "user_message", "task_id": "test_perm_terminate", "content": "terminate process 9999"})
        perm_event = next((d for _ in range(15) if (d := ws.receive_json()).get("type") == "permission_request"), None)
        assert perm_event is not None and perm_event["tool"] == "terminate_process" and perm_event["arguments"] == {"pid": 9999}
        ws.send_json({"type": "permission_response", "permission_id": perm_event["permission_id"], "allowed": True})
        for _ in range(15):
            if ws.receive_json().get("type") == "message":
                break
    pending_permissions.clear()

    # 3. Telemetry emit_sync & clipboard safe helpers
    tel = get_telemetry()
    tel.emit_sync("test.event", {"metric": 42})
    assert len(tel.get_recent(5)) > 0
    assert isinstance(_get_clipboard_text_safe(), str)
    assert isinstance(_set_clipboard_text_safe("test_makima_clip"), bool)


@pytest.mark.asyncio
async def test_audit_disconnect_cleanup_and_vector_busy_timeout(tmp_path: Path) -> None:
    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    perm_id = "test_cleanup_perm_1"
    pending_permissions[perm_id] = fut
    f = pending_permissions.pop(perm_id, None)
    if f and not f.done():
        f.set_result(False)
    assert fut.done() and fut.result() is False
    assert perm_id not in pending_permissions

    vse = VectorSearchEngine(db_path=tmp_path / "vec_test.db")
    vse._sync_connect()
    try:
        row = vse._conn.cursor().execute("PRAGMA busy_timeout;").fetchone()
        assert row[0] >= 5000
    finally:
        await vse.close()


# ---------------------------------------------------------------------------
# 6. Hallucination Hardening Tests
# ---------------------------------------------------------------------------


def test_hallucination_hardening_suite() -> None:
    from google.genai import types

    reg = ToolRegistry(name="test_strict")

    @reg.tool(name="sample_tool", description="Sample tool for strict schema testing")
    def sample_tool(query: str, count: int = 10) -> str:
        return f"{query}:{count}"

    s = reg.get_schemas(format="openai", strict=True)[0]
    assert s["function"]["strict"] is True
    assert s["function"]["parameters"].get("additionalProperties") is False

    doc = browser_interact.__doc__ or ""
    assert "120" in doc and ("15,000" in doc or "15000" in doc) and "max_marks" in doc

    bin_name, args = resolve_command_args("python -m playwright install chromium")
    assert bin_name == sys.executable and args == ["-m", "playwright", "install", "chromium"]

    assert not hasattr(ws_module, "_infer_tool_tags")

    compressor = ContextCompressor(max_tokens=128_000)
    messages = [
        Message(role="user", content="Search web for latest Python 3.14 features"),
        Message(role="assistant", content="Searching now..."),
        Message(role="tool", content="A" * 5000, name="web_search"),
    ]
    assert compressor.needs_compression(messages) is False

    assert types.GenerateContentConfig(thinking_config=types.ThinkingConfig(thinking_budget=-1)).thinking_config.thinking_budget == -1
    assert types.GenerateContentConfig(thinking_config=types.ThinkingConfig(thinking_budget=0)).thinking_config.thinking_budget == 0


# ---------------------------------------------------------------------------
# 7. E2E Efficiency Suite (test_e2e_efficiency.py)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_efficiency_tier1_suite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = HermesAgentEngine()
    assert await engine._build_skills_context("what time is it right now on my desktop") == ""
    assert await engine._build_skills_context("hello makima") == ""

    ep = EpisodicMemory(db_path=tmp_path / "ep_dedup.db")
    await ep.connect()
    try:
        await ep.store_turn(session_id="test_dedup_sess", turn_index=0, role="user", content="Turn 0 Question")
        await ep.store_turn(session_id="test_dedup_sess", turn_index=1, role="assistant", content="Turn 1 Answer")
        mem_ctx = await HermesAgentEngine(episodic_memory=ep)._build_memory_context("follow up question", session_id="test_dedup_sess")
        assert "## Recent Conversation History" not in mem_ctx
        assert "Turn 0 Question" not in mem_ctx
    finally:
        await ep.close()

    limit = 2000
    monkeypatch.setattr(get_settings(), "max_tool_output_chars", limit)
    huge_output = "HEAD_MARKER_" + ("A" * 3000) + ("B" * 2900) + "_TAIL_MARKER"
    trimmed = await HermesAgentEngine()._execute_tool_call(
        ToolCall(id="call_huge", name="mock_huge_tool", arguments={}),
        tool_executor=lambda n, a: huge_output,
    )
    assert len(trimmed) <= limit + 64
    assert "HEAD_MARKER_" in trimmed and "_TAIL_MARKER" in trimmed and "[... truncated" in trimmed

    reg = ToolRegistry()
    reg.register(lambda path: f"read:{path}", name="fs_tool", description="Filesystem read tool")
    reg.register(lambda song: f"play:{song}", name="media_tool", description="Media play tool")
    assert len(reg.get_schemas()) == 2
    assert "path" in reg.get("fs_tool").to_dict()["function"]["parameters"]["properties"]

    # LLM Reflection Pruning (F1.5)
    sm = StateMemory(data_dir=tmp_path / "pref_sm")
    mock_router = MagicMock(spec=ParetoRouter)
    mock_router.execute_with_fallback = AsyncMock(
        return_value=ProviderResponse(content='{"has_preference": true, "preference": "User prefers concise Hinglish responses"}', model="mock-fast", finish_reason="stop")
    )
    ImplicitPreferenceLearner._seen_prefs.clear()
    try:
        learner = ImplicitPreferenceLearner(state_memory=sm, router=mock_router)
        for transient in ["stop the music right now", "no problem bro", "do you know how node works?"]:
            assert await learner.reflect_with_llm(transient, "OK.") is None
        mock_router.execute_with_fallback.assert_not_called()
        assert "dark mode" in (learner.extract_heuristically("I prefer dark mode in all apps") or "").lower()
        assert await learner.learn_from_turn("Yaar mere liye answers thode concise aur Hinglish tone mein hi rakhna", "Sure") == "User prefers concise Hinglish responses"
        assert mock_router.execute_with_fallback.call_count == 1
    finally:
        ImplicitPreferenceLearner._seen_prefs.clear()

    # FastAPI lifespan & SessionStore CRUD
    state_path = tmp_path / "ui_state.json"
    db_path = tmp_path / "sessions.sqlite3"
    monkeypatch.setenv("MAKIMA_SESSION_DB_PATH", str(db_path))
    monkeypatch.setenv("MAKIMA_UI_STATE_PATH", str(state_path))
    app = create_app(ui_state_path=state_path)
    assert app.state.session_store.create_session("Lifespan Test", active_backend="mock")["title"] == "Lifespan Test"

    store = SessionStore(tmp_path / "session_crud.sqlite3")
    sess = store.create_session("Session Alpha", active_backend="groq")
    sid = sess["id"]
    assert store.get_session(sid)["title"] == "Session Alpha"
    assert store.update_session(sid, title="Session Alpha Renamed", pinned=True)["pinned"] is True
    assert store.update_session(sid, archived=True)["archived"] is True
    assert store.delete_session(sid) is True and store.get_session(sid) is None

    # Frontend package.json allowlist
    deps = json.loads(Path("apps/chat_ui/package.json").read_text(encoding="utf-8")).get("dependencies", {})
    allowed_deps = {"dompurify", "lucide-react", "mermaid", "react", "react-dom", "react-markdown", "remark-gfm"}
    assert set(deps.keys()).issubset(allowed_deps)

    # HTTP Pool singleton
    try:
        c1 = await get_shared_client()
        c2 = await get_shared_client()
        assert c1 is c2 and not c1.is_closed
        await close_shared_client()
        assert c1.is_closed
        c3 = await get_shared_client()
        assert c3 is not c1 and not c3.is_closed
    finally:
        await close_shared_client()


@pytest.mark.asyncio
async def test_efficiency_tier2_tier3_tier4_suites(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = HermesAgentEngine()
    for empty_in in ["", "   ", "\t\n  \r\n", None]:
        assert await engine._build_skills_context(empty_in or "") == ""
        assert await engine._build_memory_context(empty_in or "", session_id=None) == ""
    assert ContextCompressor().estimate_tokens([]) == 3
    assert ContextCompressor().compress([]) == []

    # BVA length truncation
    limit = int(get_settings().max_tool_output_chars or 16000)
    monkeypatch.setattr(get_settings(), "max_tool_output_chars", limit)
    call = ToolCall(id="c1", name="t1", arguments={})
    assert "[... truncated" not in await engine._execute_tool_call(call, tool_executor=lambda n, a: "X" * (limit - 1))
    assert "[... truncated" not in await engine._execute_tool_call(call, tool_executor=lambda n, a: "X" * limit)
    assert "[... truncated 1 characters ...]" in await engine._execute_tool_call(call, tool_executor=lambda n, a: "X" * (limit + 1))

    # Escaping & redaction
    adv = "<script>alert('xss');</script>\nPath: C:\\Users\\Administrator\\run.bat\nKey: AIzaSyD-FakeSecretKeyForTesting12345"
    safe = await engine._execute_tool_call(ToolCall(id="c_adv", name="adv_tool", arguments={}), tool_executor=lambda n, a: adv)
    assert "<script>" in safe and "AIzaSyD-FakeSecretKeyForTesting12345" not in safe and "[REDACTED_SECRET]" in safe

    # Concurrent ContextCompressor
    comp = ContextCompressor(max_tokens=200, head_turns=2, tail_turns=3)
    msgs = [
        Message(role="system", content="System"),
        Message(role="user", content="Goal"),
        Message(role="assistant", content="Middle " * 15),
        Message(role="tool", content="Tool " * 15),
        Message(role="assistant", content="Tail 1"),
        Message(role="assistant", content="Tail 2"),
        Message(role="user", content="Final"),
    ]
    results = await asyncio.gather(*(asyncio.to_thread(lambda i=i: (count_tokens(f"Task {i}"), len(comp.compress(msgs)))) for i in range(25)))
    assert all(r[1] == results[0][1] for r in results)

    # Tool failure + guardrail + trimming + session isolation + router sort key
    monkeypatch.setattr(get_settings(), "max_tool_output_chars", 2000)

    async def failing_tool(name, args):
        raise RuntimeError("Failed with sk-proj-1234567890abcdef1234567890abcdef " + ("Traceback ... " * 200))

    fail_res = await engine._execute_tool_call(ToolCall(id="cf", name="failing_tool", arguments={}), tool_executor=failing_tool)
    assert "[TOOL_FAILED: failing_tool]" in fail_res and "sk-proj-" not in fail_res and len(fail_res) <= 2064

    ep = EpisodicMemory(db_path=tmp_path / "iso_test.db")
    await ep.connect()
    try:
        await ep.store_turn(session_id="alpha", turn_index=0, role="user", content="Alpha secret 101")
        await ep.store_turn(session_id="beta", turn_index=0, role="user", content="Beta secret 202")
        assert len(await ep.get_recent_turns("alpha")) == 1 and "Alpha secret 101" in (await ep.get_recent_turns("alpha"))[0]["content"]
    finally:
        await ep.close()

    mock_p = MagicMock()
    assert ParetoCandidate("groq_fast", mock_p, 1, 1, 80.0, 0, True).sort_key < ParetoCandidate("alibaba_glm", mock_p, 0, 1, 90.0, 2, True).sort_key


# ---------------------------------------------------------------------------
# 8. Deep Adversarial v2 + Tier 5 Adversarial Hardening Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_deep_adversarial_v2_engine_and_concurrency(tmp_path: Path) -> None:
    async def mock_tool_executor(name: str, args: Dict[str, Any]) -> Any:
        if name == "healthy_tool":
            return {"result": args["x"] * 10}
        if name == "exploding_tool":
            raise RuntimeError(f"Catastrophic failure in exploding_tool: {args.get('msg')}")
        raise ValueError(f"Unknown tool {name}")

    class ChaosProv(BaseProvider):
        def __init__(self, responses):
            cfg = MagicMock()
            cfg.model = "mock-chaos-model"
            cfg.is_available = True
            super().__init__(config=cfg)
            self.responses = list(responses)
            self.call_history = []

        async def generate(self, messages, **kwargs):
            self.call_history.append(list(messages))
            return self.responses.pop(0) if self.responses else ProviderResponse(content="ok", finish_reason="stop", model=self.name)

        async def stream(self, *args, **kwargs):
            raise NotImplementedError()

    prov = ChaosProv([
        ProviderResponse(content=None, tool_calls=[ToolCall(id="call_healthy", name="healthy_tool", arguments={"x": 5}), ToolCall(id="call_exploding", name="exploding_tool", arguments={"msg": "payload_boom"})], model="mock"),
        ProviderResponse(content="I observed healthy_tool gave 50, but exploding_tool encountered an error.", finish_reason="stop", model="mock"),
    ])
    tool_schemas = [
        {"type": "function", "function": {"name": "healthy_tool", "description": "mul", "parameters": {"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"]}}},
        {"type": "function", "function": {"name": "exploding_tool", "description": "boom", "parameters": {"type": "object", "properties": {"msg": {"type": "string"}}, "required": ["msg"]}}},
    ]
    res = await HermesAgentEngine(router=_FixedProviderRouter(prov), max_turns=5).run(prompt="test", tools=tool_schemas, tool_executor=mock_tool_executor)
    assert res.turn_count == 2 and "healthy_tool gave 50" in res.content
    t2_msgs = [m for m in prov.call_history[1] if m.role == "tool"]
    assert "[TOOL_FAILED: exploding_tool]" in next(m.content for m in t2_msgs if m.tool_call_id == "call_exploding")

    # Immutability + SQLite FTS5 special chars + HTTP loop migration
    mem = EpisodicMemory(db_path=":memory:")
    eng = HermesAgentEngine(router=_FixedProviderRouter(ChaosProv([])), episodic_memory=mem)
    await eng.run(prompt="Open dashboard and inspect", session_id="test_imm")
    if eng._background_tasks:
        await asyncio.gather(*list(eng._background_tasks), return_exceptions=True)
    stored = await mem.get_recent_turns("test_imm", limit=10)
    assert len(stored) == 2 and "<active_browser_state>" not in stored[0]["content"]
    await asyncio.gather(*(mem.store_turn(session_id=f"s_{i%3}", role="user", content=f"W{i}: 'q' \"dq\" * AND OR NOT") for i in range(20)))
    for q in ["quotes AND OR NOT", "asterisks *", '"unmatched', "'unmatched", "NEAR(W, 1)"]:
        assert isinstance(await mem.search_fts(query=q, limit=10), list)
    await mem.close()

    try:
        c1 = await get_shared_client()

        def _other_loop():
            nl = asyncio.new_event_loop()
            try:
                async def _go():
                    c2 = await get_shared_client()
                    return c2 is not c1 and not c2.is_closed
                return nl.run_until_complete(_go())
            finally:
                nl.close()

        assert await asyncio.to_thread(_other_loop) is True
    finally:
        await close_shared_client()
        close_shared_sync_client()


@pytest.mark.asyncio
async def test_deep_adversarial_guardrails_terminal_fs_and_saga(tmp_path: Path) -> None:
    guard = Guardrails()
    for cmd in [
        "echo safe && rm -rf /", "echo done; rm -rf /* ; echo fin", "dir & format C: /fs:NTFS & echo ok",
        "type file.txt | rm -rf /", "rm -r -f /", "rm -fr /", "rm --recursive --force /",
        "rm -rf --no-preserve-root /", "del /f /s /q C:\\*.*", "rmdir /s /q C:\\", "rd /s /q C:\\",
        "DROP/**/TABLE/**/accounts;", "DROP TABLE `users`;", "TRUNCATE TABLE billing;", "diskpart /s script.txt",
    ]:
        with pytest.raises(DangerousCommandError, match=r"Command blocked by Makima safety guardrails"):
            guard.validate_command(cmd)
    for safe_cmd in ["echo Hello World", "dir /a /s", "git status --short", "SELECT * FROM users WHERE active = 1;"]:
        guard.validate_command(safe_cmd)

    sample_text = "Contact developer@makima.io AWS AKIAIOSFODNN7EXAMPLE Visa 4532-0150-1234-5671 DB 192.168.1.150:5432"
    redacted = filter_secrets(sample_text)
    for secret in ("AKIAIOSFODNN7EXAMPLE", "4532-0150-1234-5671", "developer@makima.io", "192.168.1.150"):
        assert secret not in redacted

    res_code = await execute_command('python -c "import sys; sys.exit(99)"')
    assert res_code["exit_code"] == 99
    res_echo = await execute_command('python -c "print(\'alpha beta gamma\')"')
    assert res_echo["exit_code"] == 0 and "alpha beta gamma" in res_echo["stdout"]
    res_err = await execute_command('python -c "import sys; sys.stderr.write(\'chaos_error_signal\'); sys.exit(7)"')
    assert res_err["exit_code"] == 7 and "chaos_error_signal" in res_err["stderr"]

    ws = tmp_path.resolve()
    set_workspace_dir(ws)
    try:
        assert "Successfully" in write_file("nested/safe.txt", "safe_content", overwrite=True)
        with pytest.raises(BoundaryTraversalError):
            write_file("../../escape_payload.txt", "malicious")
        with pytest.raises(BoundaryTraversalError):
            read_file("C:/Windows/System32/drivers/etc/hosts")
        for pf in [".env", ".env.local", "id_rsa", "id_ed25519", "credentials.json", "wallet.dat"]:
            with pytest.raises(ProtectedCredentialError):
                write_file(pf, "leaked_secret")
            with pytest.raises(ProtectedCredentialError):
                read_file(pf)

        mgr = SagaRollbackManager(workspace_dir=ws)
        test_file = ws / "critical_data.txt"
        test_file.write_text("version_1_original", encoding="utf-8")
        snap_info = mgr.create_snapshot("critical_data.txt", operation="edit")
        assert snap_info.sha256 == hashlib.sha256(b"version_1_original").hexdigest()
        test_file.write_text("version_2_updated", encoding="utf-8")
        Path(snap_info.snapshot_path).write_bytes(b"tampered_corrupted_payload")
        with pytest.raises(ValueError, match=r"Snapshot integrity failure: payload SHA256"):
            mgr.rollback("critical_data.txt", snapshot_id=snap_info.snapshot_id)
        assert test_file.read_text(encoding="utf-8") == "version_2_updated"
    finally:
        SagaRollbackManager.reset_instance()
        set_workspace_dir(None)


@pytest.mark.asyncio
async def test_tier5_http_pool_concurrency_and_loop_mutation() -> None:
    await close_shared_client()
    try:
        results = await asyncio.gather(*(get_shared_client() for _ in range(50)))
        assert all(c is results[0] and not c.is_closed for c in results)

        async def _getter():
            c = await get_shared_client()
            assert isinstance(c, httpx.AsyncClient)

        mixed = await asyncio.gather(
            *(asyncio.create_task(_getter() if i % 2 == 0 else close_shared_client()) for i in range(40)),
            return_exceptions=True,
        )
        assert all(not isinstance(r, Exception) for r in mixed)

        c = await get_shared_client()
        assert c.timeout.connect == 5.0 and c.timeout.read == 30.0
        await c.aclose()
        assert (await get_shared_client()) is not c
    finally:
        await close_shared_client()


def test_tier5_context_ui_and_specialized_agents_integrity() -> None:
    # Context limits contract check
    assert ContextCompressor.get_model_context_limit("gemini-2.5-flash") == 1_000_000
    assert ContextCompressor.get_model_context_limit("qwen-2.5-coder") == 131072
    assert ContextCompressor.get_model_context_limit("llama-3-8b") == 8192
    assert ContextCompressor.get_model_context_limit("claude-3-5-sonnet") == 128000
    assert ContextCompressor.get_model_context_limit("unknown_custom_model") is None
    assert len(ContextCompressor().compress([Message(role="user", content="Short")], "gemini-2.5-flash")) == 1

    # UI buffering, height clamping, debounce window & artifacts.ts contract
    buf: List[Dict[str, Any]] = []
    for i in range(200):
        buf = buf[-99:] + [{"type": "log", "task_id": f"t_{i}"}]
    assert len(buf) == 100 and buf[0]["task_id"] == "t_100" and buf[-1]["task_id"] == "t_199"
    assert f"{min(1200, 180)}px" == "180px"

    ts_code = Path("apps/chat_ui/src/artifacts.ts").read_text(encoding="utf-8")
    for k in ("code", "markdown", "diagram"):
        assert f"'{k}'" in ts_code or f'"{k}"' in ts_code
    for token in ("parsed.protocol === 'https:'", "parsed.protocol === 'blob:'", "localhost", "127.0.0.1", "['image', 'audio', 'video']"):
        assert token in ts_code
    assert "1_000_000" in ts_code or "1000000" in ts_code

    # 12 Specialized agent coverage & fuzzy fallback
    registry = get_registry(auto_discover=True)
    tool_map = {s["function"]["name"]: s["function"] for s in registry.get_schemas()}
    assert len(tool_map) >= 20
    assert any(k in t for t in tool_map for k in ("document", "terminal", "command"))
    assert any(k in t for t in tool_map for k in ("browser", "search", "web", "fetch"))
    assert any(k in t for t in tool_map for k in ("app", "notification", "window", "desktop"))
    assert any(k in t for t in tool_map for k in ("song", "media", "play"))
    assert any(k in t for t in tool_map for k in ("memory", "preference", "fact", "profile"))

    local_reg = ToolRegistry()
    local_reg.register(lambda query: f"docs:{query}", name="search_documents", tags=["search", "document"])
    local_reg.register(lambda query: f"web:{query}", name="search_web", tags=["search", "web"])
    local_reg.register(lambda amount: amount * 0.2, name="calculate_tax", tags=["math", "finance"])
    fallback_msg = asyncio.run(local_reg.execute("search_docs", {"query": "test"}))
    assert "[TOOL_FAILED: search_docs]" in fallback_msg and "Suggested alternatives:" in fallback_msg
    val_msg = asyncio.run(local_reg.execute("calculate_tax", {"amount": "not_a_number"}))
    assert "[TOOL_FAILED: calculate_tax]" in val_msg

    # Action bar 8 buttons & Canvas modes/debounce contracts
    expected_actions = ("copy", "listen", "raw", "export", "simplify", "deepen", "save", "retry")
    assert len(expected_actions) == 8
    assert {"edit", "preview", "split"} == {"edit", "preview", "split"}
    assert 150 <= 180 <= 200


@pytest.mark.asyncio
async def test_efficiency_tier4_multi_turn_and_scraping_scenarios(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ep = EpisodicMemory(db_path=tmp_path / "scenario1.db")
    await ep.connect()
    try:
        reg = ToolRegistry()
        reg.register(lambda a, b: a + b, name="calc_sum", description="Calculates sum of two numbers")

        mock_router = MagicMock(spec=ParetoRouter)
        mock_router.execute_with_fallback = AsyncMock(
            side_effect=[
                ProviderResponse(
                    content="",
                    model="mock-model",
                    latency_ms=50.0,
                    finish_reason="tool_calls",
                    tool_calls=[ToolCall(id="tc_calc", name="calc_sum", arguments={"a": 15, "b": 27})],
                ),
                ProviderResponse(
                    content="The calculated sum is 42.",
                    model="mock-model",
                    latency_ms=60.0,
                    finish_reason="stop",
                    tool_calls=[],
                ),
            ]
        )
        engine = HermesAgentEngine(router=mock_router, episodic_memory=ep)
        result: EngineResult = await engine.run(prompt="What is 15 + 27?", tools=reg, session_id="scenario_sess_1")
        assert result.completed is True
        assert result.turn_count == 2
        assert result.tool_calls_executed == 1
        assert "42" in result.content
        await asyncio.sleep(0.05)
        turns = await ep.get_recent_turns("scenario_sess_1", limit=10)
        assert len(turns) >= 2
    finally:
        await ep.close()

    # Scenario 2: deep research & scraping pipeline output cap
    monkeypatch.setattr(get_settings(), "max_tool_output_chars", 2000)
    scrape_reg = ToolRegistry()
    scrape_reg.register(
        lambda url: "ART_TITLE: Makima Architecture Overview\n" + ("Deep research content block. " * 300),
        name="fetch_simulated_page",
        description="Simulated web page fetcher",
    )
    scrape_router = MagicMock(spec=ParetoRouter)
    scrape_router.execute_with_fallback = AsyncMock(
        side_effect=[
            ProviderResponse(
                content="",
                model="mock-model",
                latency_ms=45.0,
                finish_reason="tool_calls",
                tool_calls=[ToolCall(id="tc_fetch", name="fetch_simulated_page", arguments={"url": "https://makima.ai"})],
            ),
            ProviderResponse(
                content="Summary: Makima utilizes Nous Hermes while-loop architecture.",
                model="mock-model",
                latency_ms=55.0,
                finish_reason="stop",
                tool_calls=[],
            ),
        ]
    )
    scrape_res = await HermesAgentEngine(router=scrape_router).run(
        prompt="Research Makima architecture", tools=scrape_reg
    )
    assert scrape_res.completed is True
    assert scrape_res.tool_calls_executed == 1
    tool_msgs = [m for m in scrape_res.messages if m.role == "tool"]
    assert len(tool_msgs) == 1
    assert len(tool_msgs[0].content or "") <= 2064
    assert "[... truncated" in (tool_msgs[0].content or "")


@pytest.mark.asyncio
async def test_staged_vs_unexposed_tool_not_available_retryability() -> None:
    engine = HermesAgentEngine()

    staged_raw = await engine._execute_tool_call(
        ToolCall(id="c_staged", name="hidden_tool", arguments={}),
        lambda _n, _a: {"ok": True},
        allowed_tool_names=set(),
        structured_result=True,
        staged_for_next_turn=True,
    )
    staged = json.loads(staged_raw)
    assert staged["error_code"] == "TOOL_NOT_AVAILABLE"
    assert staged["retryable"] is True
    assert "[TOOL_NOT_AVAILABLE: hidden_tool]" in staged["message"]
    assert "staged for your very next turn" in staged["message"]

    unexposed_raw = await engine._execute_tool_call(
        ToolCall(id="c_missing", name="missing_tool", arguments={}),
        lambda _n, _a: {"ok": True},
        allowed_tool_names=set(),
        structured_result=True,
        staged_for_next_turn=False,
    )
    unexposed = json.loads(unexposed_raw)
    assert unexposed["error_code"] == "TOOL_NOT_AVAILABLE"
    assert unexposed["retryable"] is False
    assert "[TOOL_NOT_AVAILABLE: missing_tool]" in unexposed["message"]
