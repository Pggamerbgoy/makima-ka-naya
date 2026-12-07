"""
Regression tests for Makima v2 conversation memory, 1M context budgeting,
semantic compaction, persistence ordering, CLI sessions, and voice continuity.
"""

from __future__ import annotations

import asyncio
import json
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from rich.console import Console

from makima.api.app import create_app
from makima.cli.main import build_parser, cli_main
from makima.core.context import ContextCompressor
from makima.core.engine import HermesAgentEngine
from makima.memory.core_store import CoreMemoryStore
from makima.memory.episodic import EpisodicMemory
from makima.memory.sleep_consolidator import SleepTimeConsolidator
from makima.memory.vector_search import VectorSearchEngine
from makima.provider.adapters.base import BackendConfig, Message, ProviderResponse
from makima.provider.adapters.gemini import GeminiProvider
from makima.provider.cache import partition_system_prompt
from makima.provider.router import ParetoCandidate, ParetoRouter
from makima.runtime import (
    POISON_RECOVERY_PLACEHOLDER,
    load_session_messages,
    merge_session_store_missing_turns,
    rehydrate_combined_session_history,
    rehydrate_session_store_messages,
)
from makima.tools.memory import register_runtime_memory_tools
from makima.tools.registry import ToolRegistry
from makima.voice.gemini_live import GeminiLiveSession


@pytest.mark.asyncio
async def test_episodic_repairs_missing_tool_ids_and_interrupted_turns(tmp_path: Path) -> None:
    ep = EpisodicMemory(db_path=tmp_path / "ep_repair.db")
    await ep.connect()
    try:
        sid = "repair_sess"
        # Turn 1: tool_call with empty id + tool response with empty tool_call_id
        await ep.store_turn(sid, None, "user", "Check alpha")
        await ep.store_turn(
            sid,
            None,
            "assistant",
            "",
            tool_calls=[{"id": "", "name": "echo", "arguments": {"v": "1"}}],
        )
        await ep.store_turn(sid, None, "tool", "alpha ok", metadata={"tool_call_id": ""})
        await ep.store_turn(sid, None, "assistant", "Alpha completed.")

        # Turn 2: interrupted mid-tool (dangling tool call without tool response, but has assistant prose)
        await ep.store_turn(sid, None, "user", "Check beta")
        await ep.store_turn(
            sid,
            None,
            "assistant",
            "Starting beta scan",
            tool_calls=[{"id": "dangling_1", "name": "scan", "arguments": {}}],
        )

        # Orphaned tool row with no matching assistant call
        await ep.store_turn(sid, None, "user", "Final ping")
        await ep.store_turn(sid, None, "tool", "stale result", metadata={"tool_call_id": "missing_parent"})
        await ep.store_turn(sid, None, "assistant", "Pong")

        msgs = await ep.get_recent_messages(sid, max_tokens=50000)
        contents = [m.content for m in msgs]
        assert "Check alpha" in contents
        assert "Alpha completed." in contents
        assert "Check beta" in contents
        assert "Starting beta scan" in contents
        assert "Final ping" in contents
        assert "Pong" in contents
        assert "stale result" not in contents

        # Verify repaired Turn 1 IDs match 1-to-1 and interrupted Turn 2 cleared dangling tool_calls
        repaired_tc = next(m.tool_calls for m in msgs if m.role == "assistant" and m.tool_calls)
        repaired_tool = next(m for m in msgs if m.role == "tool")
        assert repaired_tc[0].id
        assert repaired_tool.tool_call_id == repaired_tc[0].id
        beta_msg = next(m for m in msgs if m.content == "Starting beta scan")
        assert not beta_msg.tool_calls
    finally:
        await ep.close()


@pytest.mark.asyncio
async def test_engine_persists_thought_signatures_and_flushes_on_read(tmp_path: Path) -> None:
    ep = EpisodicMemory(db_path=tmp_path / "ep_thought.db")
    await ep.connect()
    try:
        orig_store = ep.store_turn

        async def slow_store_turn(*args: Any, **kwargs: Any) -> Any:
            await asyncio.sleep(0.05)
            return await orig_store(*args, **kwargs)

        ep.store_turn = slow_store_turn  # type: ignore[method-assign]

        router = MagicMock(spec=ParetoRouter)
        router.execute_with_fallback = AsyncMock(
            return_value=ProviderResponse(
                content="Final answer",
                model="gemini-2.5-flash",
                finish_reason="stop",
                reasoning_content="internal chain",
                thought_parts=[{"thought": True, "text": "hmm", "thought_signature": "sig_123"}],
            )
        )
        engine = HermesAgentEngine(router=router, episodic_memory=ep)
        res = await engine.run(prompt="Remember X=42", session_id="fast_followup_sess")
        assert res.content == "Final answer"

        # Immediately verify directly in EpisodicMemory (inline persist before engine.run returns) AND via load_session_messages
        direct = await ep.get_recent_messages("fast_followup_sess")
        assert len(direct) == 2
        reloaded = await load_session_messages(engine, "fast_followup_sess", current_prompt="What is X?")
        assert len(reloaded) == 2
        assert reloaded[0].content == "Remember X=42"
        assert reloaded[1].reasoning_content == "internal chain"
        assert reloaded[1].thought_parts == [{"thought": True, "text": "hmm", "thought_signature": "sig_123"}]
    finally:
        await ep.close()


@pytest.mark.asyncio
async def test_runtime_reconciliation_no_poison_bypass_and_duplicate_text(tmp_path: Path) -> None:
    ep = EpisodicMemory(db_path=tmp_path / "ep_sync.db")
    await ep.connect()
    try:
        # 1. Poisoned turns preserve user context with safe recovery placeholder (no cascading drop, no raw user merge)
        await ep.store_turn("poison_sess", None, "user", "Bad prompt")
        await ep.store_turn("poison_sess", None, "assistant", "[MAX_TURNS_EXCEEDED] stopped")

        router = MagicMock(spec=ParetoRouter)
        captured_messages: List[List[Message]] = []

        async def fake_execute(**kwargs: Any) -> ProviderResponse:
            captured_messages.append(list(kwargs["messages"]))
            return ProviderResponse(content="Fresh OK", model="mock", finish_reason="stop")

        router.execute_with_fallback = AsyncMock(side_effect=fake_execute)
        engine = HermesAgentEngine(router=router, episodic_memory=ep)

        combined = await rehydrate_combined_session_history(
            engine=engine,
            session_store=None,
            session_id="poison_sess",
            current_prompt="New prompt",
        )
        assert [(m.role, m.content) for m in combined] == [
            ("user", "Bad prompt"),
            ("assistant", POISON_RECOVERY_PLACEHOLDER),
        ]
        # history_preloaded=True with explicit empty [] must NOT fall back into raw unfiltered DB rows
        await engine.run(
            prompt="New prompt",
            messages=[],
            session_id="poison_sess",
            history_preloaded=True,
        )
        assert len(captured_messages[-1]) == 1
        assert captured_messages[-1][0].content.startswith("New prompt")
        await engine.wait_background_tasks()

        # 2. Split-brain merge & tool-only / cancelled SessionStore telemetry preservation under strip_empty=True
        ep_msgs = [Message(role="user", content="continue"), Message(role="assistant", content="Step 1 done")]
        raw_store = [
            {"id": "u1", "role": "user", "content": "continue", "metadata": {}},
            {"id": "a1", "role": "assistant", "content": "", "metadata": {"tool_trace": ["read_file -> ok"]}},
            {"id": "u2", "role": "user", "content": "next", "metadata": {}},
            {"id": "a2", "role": "assistant", "content": "Task cancelled.", "metadata": {"cancelled": True, "tool_trace": ["write_file -> ok"]}},
            {"id": "u3_current", "role": "user", "content": "continue", "metadata": {}},
        ]
        store_msgs = rehydrate_session_store_messages(
            raw_store,
            exclude_message_ids={"u3_current"},
            strip_empty=True,
        )
        assert all(m.role in ("user", "assistant") for m in store_msgs)
        assert "[System Telemetry: Prior turn executed read_file -> ok]" in store_msgs[1].content
        assert store_msgs[2].content == "next"
        assert "[System Telemetry: Prior turn executed write_file -> ok]" in store_msgs[3].content
        assert POISON_RECOVERY_PLACEHOLDER in store_msgs[3].content

        merged = merge_session_store_missing_turns(ep_msgs, store_msgs)
        assert merged[0].content == "continue"
        assert merged[1].content == "Step 1 done"
        assert merged[2].content == "next"
        assert "write_file -> ok" in merged[3].content
    finally:
        await ep.close()


@pytest.mark.asyncio
async def test_backend_budget_resolution_and_turn1_limit() -> None:
    router = ParetoRouter()
    groq_prov = SimpleNamespace(config=BackendConfig(name="groq", adapter="openai_compat", model="openai/gpt-oss-120b", context_limit=128000))
    gemini_prov = SimpleNamespace(config=BackendConfig(name="gemini", adapter="gemini", model="gemini-2.5-flash", context_limit=1000000))
    nim_prov = SimpleNamespace(config=BackendConfig(name="nvidia_nim", adapter="openai_compat", model="nvidia/nemotron-3-super-120b-a12b", context_limit=131072))
    or_prov = SimpleNamespace(config=BackendConfig(name="openrouter_free", adapter="openai_compat", model="openrouter/free", context_limit=64000))

    router._providers = {
        "groq": groq_prov,
        "gemini": gemini_prov,
        "nvidia_nim": nim_prov,
        "openrouter_free": or_prov,
    }
    router._candidates_by_task = {
        "fast_chat": [
            ParetoCandidate(name="groq", provider=groq_prov, cascade_rank=0, latency_tier_score=0, ewma_ms=50.0, failure_count=0, is_available=True),
            ParetoCandidate(name="gemini", provider=gemini_prov, cascade_rank=1, latency_tier_score=1, ewma_ms=100.0, failure_count=0, is_available=True),
        ]
    }
    router.get_ranked_candidates = lambda task: list(router._candidates_by_task.get(task, []))  # type: ignore[method-assign]

    engine = HermesAgentEngine(router=router)
    _, lim_gem = engine._resolve_model_and_context_limit("fast_chat", "gemini")
    _, lim_nim = engine._resolve_model_and_context_limit("fast_chat", "nvidia_nim")
    _, lim_or = engine._resolve_model_and_context_limit("fast_chat", "openrouter_free")
    assert lim_gem == 1_000_000
    assert lim_nim == 131_072
    assert lim_or == 64_000

    # Default active_task must resolve 1M for gemini rather than failing on nonexistent "general"
    budget_gem = engine._calculate_history_token_budget(preferred_backend="gemini")
    budget_or = engine._calculate_history_token_budget(preferred_backend="openrouter_free")
    assert budget_gem > 850_000
    assert budget_or < 56_000


@pytest.mark.asyncio
async def test_compressor_min_tail_user_turns_and_llm_summary() -> None:
    comp = ContextCompressor(max_tokens=300, threshold_ratio=0.5, head_turns=2, tail_turns=3, min_tail_user_turns=4)
    msgs = [
        Message(role="user", content="Goal 1 " + ("x" * 120)),
        Message(role="assistant", content="Plan 1"),
        Message(role="user", content="Turn 2 middle detail " + ("y" * 200)),
        Message(role="assistant", content="Answer 2 " + ("z" * 200)),
        Message(role="user", content="Recent U3"),
        Message(role="assistant", content="Recent A3"),
        Message(role="user", content="Recent U4"),
        Message(role="assistant", content="Recent A4"),
        Message(role="user", content="Recent U5"),
        Message(role="assistant", content="Recent A5"),
        Message(role="user", content="Recent U6"),
    ]
    mock_router = MagicMock()
    mock_router.execute_with_fallback = AsyncMock(
        return_value=ProviderResponse(content="- Preserved Turn 2 constraint and path /tmp/a.py", model="fast", finish_reason="stop")
    )
    out = await comp.compress_async(msgs, router=mock_router)
    user_contents = [m.content for m in out if m.role == "user"]
    # Head user + 4 trailing user turns preserved
    assert "Recent U3" in user_contents
    assert "Recent U4" in user_contents
    assert "Recent U5" in user_contents
    assert "Recent U6" in user_contents
    assert any("Preserved Turn 2 constraint" in (m.content or "") for m in out if m.role == "system")

    # Fallback when router raises
    failing_router = MagicMock()
    failing_router.execute_with_fallback = AsyncMock(side_effect=RuntimeError("offline"))
    fallback_out = await comp.compress_async(msgs, router=failing_router)
    assert any("Turn 2 middle detail" in (m.content or "") for m in fallback_out if m.role == "system")


@pytest.mark.asyncio
async def test_cache_partition_core_memory_gemini_recovery_and_live_compact() -> None:
    sp = "STATIC INSTRUCTIONS\n\n---\n\n<core_memory>\nName: Amit\n</core_memory>\n\n<memory>\nfact 1\n</memory>"
    prefix, suffix = partition_system_prompt(sp)
    assert prefix == "STATIC INSTRUCTIONS"
    assert "<core_memory>" in suffix and "<memory>" in suffix

    live_compact = GeminiProvider._compact_live_system_instruction("X" * 600 + "\n<core_memory>\nPrefers Hindi\n</core_memory>\n<recent_conversation>\nUSER: hi\n</recent_conversation>")
    assert "<core_memory>" in live_compact and "Prefers Hindi" in live_compact
    assert "<recent_conversation>" in live_compact

    adapter = GeminiProvider(BackendConfig(name="gemini", adapter="gemini", model="gemini-2.5-flash"))
    mock_caches = MagicMock()
    mock_caches.create = AsyncMock(side_effect=[
        RuntimeError("Model threshold not met: requires 32768 tokens"),
        SimpleNamespace(name="cachedContents/recovered_1"),
    ])
    mock_client = SimpleNamespace(aio=SimpleNamespace(caches=mock_caches))
    adapter._get_client = lambda: mock_client  # type: ignore[method-assign]

    assert await adapter._get_or_create_context_cache("Short", None) is None
    assert adapter._context_cache_supported is False
    # Repeated short prompt stays disabled (saves RPCs)
    assert await adapter._get_or_create_context_cache("Short", None) is None
    assert mock_caches.create.call_count == 1
    # Growing past threshold recovers automatically (supports both 1024 and 32768 token floors)
    recovered = await adapter._get_or_create_context_cache("L" * 132_000, None)
    assert recovered == "cachedContents/recovered_1"

    adapter_flash = GeminiProvider(BackendConfig(name="gemini", adapter="gemini", model="gemini-2.5-flash"))
    flash_caches = MagicMock()
    flash_caches.create = AsyncMock(side_effect=[
        RuntimeError("Cached content is too small. total_token_count=176, min_total_token_count=1024"),
        SimpleNamespace(name="cachedContents/recovered_flash"),
    ])
    adapter_flash._get_client = lambda: SimpleNamespace(aio=SimpleNamespace(caches=flash_caches))  # type: ignore[method-assign]
    assert await adapter_flash._get_or_create_context_cache("Tiny", None) is None
    assert await adapter_flash._get_or_create_context_cache("M" * 4500, None) == "cachedContents/recovered_flash"


@pytest.mark.asyncio
async def test_consolidator_fenced_json_pinned_search_and_vector_reindex(tmp_path: Path) -> None:
    from makima.memory.hybrid_retriever import HybridMemoryRetriever

    ep = EpisodicMemory(db_path=tmp_path / "ep_cons.db")
    core = CoreMemoryStore(db_path=tmp_path / "core_cons.db", markdown_dir=tmp_path)
    await ep.connect()
    try:
        router = MagicMock()
        fenced = 'Here is the plan:\n```json\n{"episode_digest": "Discussed voice mode", "block_updates": [], "fact_ops": [{"op": "ADD", "content": "Uses nvidia_nim for coding", "kind": "preference"}], "skill_hints": []}\n```'
        router.execute_with_fallback = AsyncMock(return_value=ProviderResponse(content=fenced, model="fast", finish_reason="stop"))
        cons = SleepTimeConsolidator(core_store=core, episodic=ep, vector_engine=None, router=router, min_new_turns=2)
        plan = await cons._plan({"session_id": "s1", "recent_turns": [], "active_facts": [], "existing_habits": [], "similar_memories": []})
        assert plan.episode_digest == "Discussed voice mode"
        assert plan.fact_ops[0].op == "ADD"

        # search_memory must be always_loaded=True
        reg = ToolRegistry()
        retriever = HybridMemoryRetriever(core, ep, None)
        register_runtime_memory_tools(reg, core, retriever, None)
        assert reg.get("search_memory").always_loaded is True
    finally:
        await core.close()
        await ep.close()

    # VectorSearchEngine re-indexing on embedding model switch
    vec_db = tmp_path / "vec_switch.db"
    v1 = VectorSearchEngine(db_path=vec_db, model_name="old/model-v1", vector_dim=4)
    v1._embed = lambda texts: [[1.0, 0.0, 0.0, 0.0] for _ in texts]  # type: ignore[method-assign]
    await v1.connect()
    await v1.add_document("doc1", "Makima remembers Python async details")
    await v1.close()

    reembed_calls = []
    v2 = VectorSearchEngine(db_path=vec_db, model_name="new/model-v2", vector_dim=4)

    def _new_embed(texts: List[str]) -> List[List[float]]:
        reembed_calls.extend(texts)
        return [[0.0, 1.0, 0.0, 0.0] for _ in texts]

    v2._embed = _new_embed  # type: ignore[method-assign]
    await v2.connect()
    try:
        assert "Makima remembers Python async details" in reembed_calls
        stored = v2._conn.execute("SELECT value FROM meta_kv WHERE key='embedding_model'").fetchone()
        assert stored["value"] == "new/model-v2"
    finally:
        await v2.close()


def test_cli_session_flags_and_voice_session_binding(tmp_path: Path) -> None:
    parser = build_parser()
    parsed = parser.parse_args(["chat", "--session", "my_work", "-m", "hello"])
    assert parsed.session == "my_work"
    parsed_cont = parser.parse_args(["chat", "-c"])
    assert parsed_cont.continue_session is True

    cli_db = tmp_path / "cli_sess.db"
    seen_prompts: List[List[str]] = []

    async def _fake_run(**kwargs: Any) -> ProviderResponse:
        seen_prompts.append([f"{m.role}:{m.content}" for m in kwargs["messages"]])
        return ProviderResponse(content="Noted X=99", model="mock", finish_reason="stop")

    for msg_text in ("Remember X=99", "What is X?"):
        ep = EpisodicMemory(db_path=cli_db)
        router = MagicMock(spec=ParetoRouter)
        router.execute_with_fallback = AsyncMock(side_effect=_fake_run)
        eng = HermesAgentEngine(router=router, episodic_memory=ep)
        reg = ToolRegistry()
        con = Console(file=StringIO(), force_terminal=False)
        rc = cli_main(
            ["chat", "--session", "cli_work_1", "-m", msg_text],
            console=con,
            engine=eng,
            registry=reg,
        )
        assert rc == 0
        asyncio.run(ep.close())

    assert "user:Remember X=99" in seen_prompts[1]
    assert "assistant:Noted X=99" in seen_prompts[1]

    # Voice session compression window & /ws/voice session binding
    live = GeminiLiveSession(model="gemini-2.5-flash-native-audio-preview-12-2025")
    cfg = live._build_live_config()
    if cfg.context_window_compression is not None:
        assert cfg.context_window_compression.trigger_tokens == 32768
        assert cfg.context_window_compression.sliding_window.target_tokens == 16384

    captured_live: List[Any] = []

    class DummyLiveSession:
        def __init__(self, **kwargs: Any) -> None:
            self.model = kwargs.get("model", "mock-live")
            self.voice_name = kwargs.get("voice_name", "Aoede")
            self.system_instruction = kwargs.get("system_instruction", "")
            self.is_active = True
            captured_live.append(self)

        async def connect(self) -> None:
            return None

        async def receive_events(self):
            if False:
                yield {}

        async def send_audio_chunk(self, _data: bytes) -> None:
            return None

        async def close(self) -> None:
            self.is_active = False

    ep_voice = EpisodicMemory(db_path=tmp_path / "voice_ep.db")
    asyncio.run(ep_voice.connect())
    asyncio.run(ep_voice.store_turn("shared_ui_1", None, "user", "Recall my project codename Atlas"))
    asyncio.run(ep_voice.store_turn("shared_ui_1", None, "assistant", "Got it, codename Atlas."))
    app = create_app(
        engine=HermesAgentEngine(episodic_memory=ep_voice),
        registry=ToolRegistry(),
        ui_state_path=tmp_path / "ui_state.json",
    )
    try:
        with patch("makima.api.voice_ws.GeminiLiveSession", DummyLiveSession):
            with TestClient(app) as client:
                with client.websocket_connect("/ws/voice") as ws:
                    ws.send_text(json.dumps({"type": "start", "session_id": "shared_ui_1"}))
                    ready = json.loads(ws.receive_text())
                    assert ready["type"] == "voice_ready"
                    assert ready["session_id"] == "shared_ui_1"
                    assert "Atlas" in captured_live[0].system_instruction
                    ws.send_text(json.dumps({"type": "stop"}))
    finally:
        asyncio.run(ep_voice.close())


def test_ws_and_rest_empty_rehydration_fallback_to_episodic(tmp_path: Path) -> None:
    ep = EpisodicMemory(db_path=tmp_path / "ws_fallback_ep.db")
    asyncio.run(ep.connect())
    asyncio.run(ep.store_turn("ws_fb_sess", None, "user", "My favorite framework is FastAPI"))
    asyncio.run(ep.store_turn("ws_fb_sess", None, "assistant", "Noted FastAPI."))
    asyncio.run(ep.store_turn("ws_fb_sess", None, "user", "Run long scan"))
    asyncio.run(ep.store_turn("ws_fb_sess", None, "assistant", "[MAX_TURNS_EXCEEDED] stopped"))
    asyncio.run(ep.store_turn("orphan_poison_sess", None, "assistant", "Task cancelled."))

    captured_calls: List[List[Message]] = []

    class _CaptureRouter(ParetoRouter):
        async def execute_with_fallback(self, **kwargs: Any) -> ProviderResponse:
            captured_calls.append(list(kwargs["messages"]))
            return ProviderResponse(content="Recovered via fallback", model="mock", finish_reason="stop")

    engine = HermesAgentEngine(router=_CaptureRouter(), episodic_memory=ep)
    app = create_app(
        engine=engine,
        registry=ToolRegistry(),
        ui_state_path=tmp_path / "ui_state.json",
        session_db_path=tmp_path / "sessions.sqlite3",
    )
    try:
        with patch(
            "makima.api.ws.rehydrate_combined_session_history",
            new=AsyncMock(return_value=[]),
        ), patch(
            "makima.api.app.rehydrate_combined_session_history",
            new=AsyncMock(side_effect=RuntimeError("transient store error")),
        ):
            with TestClient(app) as client:
                with client.websocket_connect("/ws") as ws:
                    ws.send_json({
                        "type": "user_message",
                        "task_id": "fb-ws-1",
                        "session_id": "ws_fb_sess",
                        "content": "What framework did I mention?",
                    })
                    for _ in range(15):
                        ev = ws.receive_json()
                        if ev.get("type") == "status" and ev.get("stage") == "completed":
                            break

                res = client.post(
                    "/api/chat",
                    json={"prompt": "Follow-up via REST", "session_id": "ws_fb_sess"},
                )
                assert res.status_code == 200

                orphan_res = client.post(
                    "/api/chat",
                    json={"prompt": "Fresh query after orphan", "session_id": "orphan_poison_sess"},
                )
                assert orphan_res.status_code == 200

        # Both WS and REST fell back to EpisodicMemory AND filtered poisoned turns safely
        for idx in (0, 1):
            contents = [m.content or "" for m in captured_calls[idx]]
            assert any("FastAPI" in c for c in contents)
            assert any(POISON_RECOVERY_PLACEHOLDER in c for c in contents)
            assert not any("[MAX_TURNS_EXCEEDED]" in c for c in contents)
        # Orphan poisoned assistant row is stripped cleanly even via EpisodicMemory fallback
        orphan_contents = [m.content or "" for m in captured_calls[2]]
        assert len(orphan_contents) == 1
        assert "Fresh query after orphan" in orphan_contents[0]
        assert not any("Task cancelled." in c for c in orphan_contents)
    finally:
        asyncio.run(ep.close())


@pytest.mark.asyncio
async def test_engine_default_thinking_mode_is_auto_across_direct_and_gateway_callers() -> None:
    from makima.gateway.adapters.base import BaseAdapter

    thinking_flags: List[Any] = []

    class _ThinkingCaptureRouter(ParetoRouter):
        async def execute_with_fallback(self, **kwargs: Any) -> ProviderResponse:
            thinking_flags.append(kwargs.get("enable_thinking"))
            return ProviderResponse(content="OK", model="mock", finish_reason="stop")

    engine = HermesAgentEngine(router=_ThinkingCaptureRouter())
    await engine.run(prompt="Hello, what is 2 + 2?")
    await engine.run(prompt="Debug step by step why this lock stalls")
    await engine.run(prompt="Plan system architecture", task="deep_reasoning")
    assert thinking_flags == [False, True, True]

    class _DummyAdapter(BaseAdapter):
        @property
        def name(self) -> str:
            return "dummy"

        @property
        def platform_name(self) -> str:
            return "Dummy"

        async def start(self) -> None:
            return None

        async def stop(self) -> None:
            return None

        async def send_message(self, recipient_id: Any, text: str) -> Any:
            return None

        async def send_file(self, recipient_id: Any, file_path: Any, caption: Any = None) -> Any:
            return None

    adapter = _DummyAdapter(engine=engine)
    adapter._tool_gateway = ToolRegistry()
    reply = await adapter.process_user_query("user1", "Hi there")
    assert reply == "OK"
    assert thinking_flags[-1] is False


@pytest.mark.asyncio
async def test_custom_system_prompt_appends_without_wiping_core_prompt_and_respects_ui_settings(
    tmp_path: Path,
) -> None:
    from makima.core.prompts import DEFAULT_HERMES_SYSTEM_PROMPT

    captured_prompts: List[str] = []

    class _PromptCaptureRouter(ParetoRouter):
        async def execute_with_fallback(self, **kwargs: Any) -> ProviderResponse:
            captured_prompts.append(str(kwargs.get("system_prompt") or ""))
            return ProviderResponse(content="Aye aye", model="mock", finish_reason="stop")

    core = CoreMemoryStore(db_path=tmp_path / "core_sp.db", markdown_dir=tmp_path)
    await core.set_block("preferences", "Prefers concise Hinglish replies")
    engine = HermesAgentEngine(router=_PromptCaptureRouter(), core_store=core)
    try:
        # 1. Custom system prompt appends <user_custom_instructions> after DEFAULT_SYSTEM_PROMPT
        await engine.run(prompt="Say hello", system_prompt="Always call me Captain.")
        p1 = captured_prompts[-1]
        assert p1.startswith(DEFAULT_HERMES_SYSTEM_PROMPT)
        assert "<operating_authority_and_boundaries>" in p1
        assert "<user_custom_instructions>\nAlways call me Captain.\n</user_custom_instructions>" in p1
        prefix, suffix = partition_system_prompt(p1)
        assert "<user_custom_instructions>" in prefix
        assert "<core_memory>" in suffix

        # 2. Whitespace-only system_prompt leaves DEFAULT_SYSTEM_PROMPT clean
        await engine.run(prompt="Say hello", system_prompt="   \n  ")
        assert "<user_custom_instructions>" not in captured_prompts[-1]

        # 3. replace_system_prompt=True replaces completely
        await engine.run(
            prompt="Say hello",
            system_prompt="Isolated eval prompt",
            replace_system_prompt=True,
        )
        assert captured_prompts[-1].startswith("Isolated eval prompt")
        assert "<operating_authority_and_boundaries>" not in captured_prompts[-1]
    finally:
        await core.close()

    # 4. UI Settings system_prompt propagates on both WS and REST without wiping core prompt
    ui_engine = HermesAgentEngine(router=_PromptCaptureRouter())
    app = create_app(
        engine=ui_engine,
        registry=ToolRegistry(),
        ui_state_path=tmp_path / "ui_state_sp.json",
        session_db_path=tmp_path / "sessions_sp.sqlite3",
    )
    with TestClient(app) as client:
        saved = client.post("/api/settings", json={"system_prompt": "Keep answers ultra crisp."})
        assert saved.status_code == 200

        rest_res = client.post("/api/chat", json={"prompt": "Ping"})
        assert rest_res.status_code == 200
        rest_prompt = captured_prompts[-1]
        assert rest_prompt.startswith(DEFAULT_HERMES_SYSTEM_PROMPT)
        assert "<user_custom_instructions>\nKeep answers ultra crisp.\n</user_custom_instructions>" in rest_prompt

        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "user_message", "task_id": "sp-ws-1", "content": "Ping WS"})
            for _ in range(10):
                ev = ws.receive_json()
                if ev.get("type") == "status" and ev.get("stage") == "completed":
                    break
        ws_prompt = captured_prompts[-1]
        assert ws_prompt.startswith(DEFAULT_HERMES_SYSTEM_PROMPT)
        assert "<user_custom_instructions>\nKeep answers ultra crisp.\n</user_custom_instructions>" in ws_prompt
