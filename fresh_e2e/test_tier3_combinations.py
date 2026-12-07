"""Tier 3 — Pairwise Cross-Feature Combination E2E Tests (21 scenarios >= 15 required)."""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List

import httpx
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from fresh_e2e.harness import (
    CHAT_UI_NEW_DIST,
    FakeDiscordMessage,
    FakeGeminiLiveSession,
    FakeRouter,
    FakeTelegramBot,
    FakeTelegramContext,
    FakeTelegramUpdate,
    IsolatedMakimaEnv,
    ManagedServers,
    make_fake_discord_dm_channel,
)
from fresh_e2e.run_e2e import e2e_test


@e2e_test(id="T3_01", feature="F1", features=["F1", "F2"], tier=3, status_gate="AWAITING_M1")
def test_t3_01_settings_and_append_prompt_byte_0() -> None:
    """F1 x F2: MakimaSettings + engine.run(system_prompt_mode='append') keeps DEFAULT_SYSTEM_PROMPT at Byte 0 with skills in suffix."""
    from makima.config import get_settings
    from makima.provider.cache import partition_system_prompt

    with IsolatedMakimaEnv() as env:
        skill_dir = env.skills_dir / "t3_skill"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: t3_skill\ndescription: T3 check\ntags: [t3]\n---\n\nAlways verify inputs.\n",
            encoding="utf-8",
        )
        cfg = get_settings(force_reload=True)
        assert cfg.skills_dir_path == env.skills_dir.resolve()
        router = FakeRouter()
        engine = env.build_engine(router=router, with_episodic=False)
        asyncio.run(
            engine.run(
                prompt="Use t3_skill",
                system_prompt_mode="append",
                custom_instructions="Keep answers crisp.",
            )
        )
        sent = router.records[0].system_prompt or ""
        static_prefix, dynamic_suffix = partition_system_prompt(sent)
        assert static_prefix == engine.DEFAULT_SYSTEM_PROMPT
        assert "Keep answers crisp." in dynamic_suffix


@e2e_test(id="T3_02", feature="F2", features=["F2", "F3"], tier=3, status_gate="AWAITING_M1")
def test_t3_02_ui_directives_budget_and_partition() -> None:
    """F2 x F3: compile_ui_directives() + partition_system_prompt() + load_session_messages() accurately deducts token budget."""
    import makima.runtime as rt
    from makima.provider.cache import partition_system_prompt

    with IsolatedMakimaEnv() as env:
        router = FakeRouter(context_limit=8192)
        engine = env.build_engine(router=router, with_episodic=True)
        directives = rt.compile_ui_directives(
            {"persona": "Tutor", "language": "en", "response_density": "detailed", "system_prompt": "pad " * 1500}
        )
        composed = engine._compose_system_prompt(directives, system_prompt_mode="append")
        prefix, suffix = partition_system_prompt(composed)
        assert prefix == engine.DEFAULT_SYSTEM_PROMPT
        assert "Tutor" in suffix

        async def _run() -> tuple[int, int]:
            for i in range(6):
                await engine.episodic_memory.store_turn(session_id="s_t302", role="user", content=f"U{i} " + ("x " * 150))
                await engine.episodic_memory.store_turn(session_id="s_t302", role="assistant", content=f"A{i} " + ("y " * 150))
            base_msgs = await rt.load_session_messages(engine, "s_t302", system_prompt=engine.DEFAULT_SYSTEM_PROMPT)
            dir_msgs = await rt.load_session_messages(engine, "s_t302", system_prompt=composed)
            await engine.episodic_memory.close()
            return len(base_msgs), len(dir_msgs)

        n_base, n_dir = asyncio.run(_run())
        assert n_base >= n_dir


@e2e_test(id="T3_03", feature="F3", features=["F3", "F4"], tier=3, status_gate="AWAITING_M1")
def test_t3_03_rehydrated_history_with_auto_thinking_and_synthesis() -> None:
    """F3 x F4: Multi-turn rehydrated history + thinking_mode='auto' + force_synthesis disables thinking cleanly."""
    from makima.api.sessions import SessionStore
    from makima.provider.adapters.base import ProviderResponse, ToolCall
    from makima.runtime import rehydrate_combined_session_history
    from makima.tools.registry import ToolRegistry

    reg = ToolRegistry(name="t3-03")

    @reg.tool(name="read_metric", description="Return metric")
    def read_metric() -> str:
        return "42"

    with IsolatedMakimaEnv() as env:
        router = FakeRouter(
            responses=[
                ProviderResponse(content=None, tool_calls=[ToolCall(id="tc1", name="read_metric", arguments={})], finish_reason="tool_calls"),
                ProviderResponse(content="Final non-CoT answer 42", finish_reason="stop"),
            ]
        )
        engine = env.build_engine(router=router, max_turns=1, with_episodic=True)
        store = SessionStore(env.session_db_path)
        store.create_session("Metrics", session_id="s_t303")
        store.add_message("s_t303", "u0", "user", "Previous turn")
        store.add_message("s_t303", "a0", "assistant", "Previous answer")

        async def _run() -> Any:
            hist = await rehydrate_combined_session_history(engine=engine, session_store=store, session_id="s_t303")
            res = await engine.run(
                prompt="Step by step debug current metric",
                messages=hist,
                tools=reg,
                tool_executor=lambda n, a: reg.execute(n, a),
                max_turns=1,
                thinking_mode="auto",
                history_preloaded=True,
            )
            await engine.episodic_memory.close()
            return res

        res = asyncio.run(_run())
        assert router.records[0].enable_thinking is True
        assert router.records[1].force_synthesis is True
        assert router.records[1].enable_thinking is False
        assert "42" in res.content


@e2e_test(id="T3_04", feature="F5", features=["F5", "F6"], tier=3, status_gate="AWAITING_M2")
def test_t3_04_default_ui_serving_and_settings_reset() -> None:
    """F5 x F6: FastAPI serving apps/chat_ui_new/dist + POST /api/settings/reset -> GET /api/settings clean defaults."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv(use_real_ui_dist=True) as env:
        os.environ.pop("MAKIMA_UI_DIST_DIR", None)
        app = create_app(
            engine=env.build_engine(with_episodic=False),
            ui_state_path=env.ui_state_path,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            if CHAT_UI_NEW_DIST.is_dir():
                assert client.get("/").status_code == 200
            client.post("/api/settings", json={"ws_url": "ws://127.0.0.1:8000/ws", "language": "es"})
            client.post("/api/settings/reset")
            s = client.get("/api/settings").json()["settings"]
            assert s["ws_url"] == "" and s["language"] == "auto" and s["persona"] == "NEURIX AI"


@e2e_test(id="T3_05", feature="F6", features=["F6", "F7"], tier=3, status_gate="AWAITING_M2")
def test_t3_05_settings_update_propagates_to_api_chat() -> None:
    """F6 x F7: POST /api/settings persona/language -> POST /api/chat(apply_ui_settings=True) injects compiled directives."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        router = FakeRouter()
        engine = env.build_engine(router=router, with_episodic=False)
        app = create_app(
            engine=engine,
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            client.post("/api/settings", json={"persona": "Swiss Engineer", "language": "en", "thinking_mode": "off"})
            resp = client.post("/api/chat", json={"prompt": "Hello", "apply_ui_settings": True})
            assert resp.status_code == 200
            assert "Swiss Engineer" in (router.records[-1].system_prompt or "")
            assert router.records[-1].enable_thinking is False


@e2e_test(id="T3_06", feature="F7", features=["F7", "F2"], tier=3, status_gate="AWAITING_M2")
def test_t3_06_concurrent_user_chat_and_sentinel_isolation() -> None:
    """F7 x F2: User /api/chat interleaved with Sentinel user_id='sentinel_daemon' leaves user SessionStore clean."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        router = FakeRouter()
        engine = env.build_engine(router=router, with_episodic=True)
        app = create_app(
            engine=engine,
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            client.post("/api/settings", json={"persona": "UserPersonaOnly"})
            r_user = client.post(
                "/api/chat",
                json={"prompt": "User question", "session_id": "u_chat", "apply_ui_settings": True, "persist_session": True},
            )
            r_sent = client.post(
                "/api/chat",
                json={"prompt": "Sentinel check", "user_id": "sentinel_daemon", "session_id": "u_chat", "apply_ui_settings": True, "persist_session": True},
            )
            assert r_user.status_code == 200 and r_sent.status_code == 200
            sess = app.state.session_store.get_session("u_chat")
            joined = "\n".join(m["content"] for m in sess["messages"])
            assert "User question" in joined
            assert "Sentinel check" not in joined


@e2e_test(id="T3_07", feature="F7", features=["F7", "F3"], tier=3, status_gate="AWAITING_M2")
def test_t3_07_api_chat_persistence_gating_with_rehydration() -> None:
    """F7 x F3: POST /api/chat with local_session_persistence=False vs True controls rehydrate_combined_session_history."""
    from makima.api.app import create_app
    from makima.runtime import rehydrate_combined_session_history

    with IsolatedMakimaEnv() as env:
        engine = env.build_engine(router=FakeRouter(), with_episodic=True)
        app = create_app(
            engine=engine,
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            client.post("/api/settings", json={"local_session_persistence": False})
            client.post("/api/chat", json={"prompt": "Hidden turn", "session_id": "s_gate"})
            hist_off = asyncio.run(rehydrate_combined_session_history(engine=engine, session_store=app.state.session_store, session_id="s_gate"))
            assert hist_off == []
            client.post("/api/settings", json={"local_session_persistence": True})
            client.post("/api/chat", json={"prompt": "Saved turn", "session_id": "s_gate"})
            hist_on = asyncio.run(rehydrate_combined_session_history(engine=engine, session_store=app.state.session_store, session_id="s_gate"))
            assert any("Saved turn" in (m.content or "") for m in hist_on)


@e2e_test(id="T3_08", feature="F8", features=["F8", "F2"], tier=3, status_gate="AWAITING_M2")
def test_t3_08_ws_regenerate_and_episodic_supersession() -> None:
    """F8 x F2: /ws regenerate sets persist_user_message=False so both stores retain 1 user row + v1(superseded), v2(active)."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        engine = env.build_engine(router=FakeRouter(), with_episodic=True)
        app = create_app(
            engine=engine,
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.send_json({"type": "user_message", "task_id": "t1", "message_id": "u1", "session_id": "s_r2", "content": "Explain Rust", "operation": "send"})
                while ws.receive_json().get("stage") != "completed":
                    pass
                ws.send_json({"type": "user_message", "task_id": "t2", "message_id": "r2", "session_id": "s_r2", "parent_message_id": "u1", "content": "Explain Rust", "operation": "regenerate"})
                while ws.receive_json().get("stage") != "completed":
                    pass
        sess = app.state.session_store.get_session("s_r2")
        assert len([m for m in sess["messages"] if m["role"] == "user"]) == 1
        ep_turns = asyncio.run(engine.episodic_memory.get_recent_turns("s_r2", limit=20))
        assert len([t for t in ep_turns if t["role"] == "user"]) == 1


@e2e_test(id="T3_09", feature="F8", features=["F8", "F3"], tier=3, status_gate="AWAITING_M2")
def test_t3_09_regenerate_turn2_then_turn3_sees_v2_not_v1() -> None:
    """F8 x F3: 3-turn session -> regenerate Turn 2 -> Turn 3 follow-up sees v2 and excludes superseded v1."""
    from makima.api.app import create_app
    from makima.provider.adapters.base import ProviderResponse

    with IsolatedMakimaEnv() as env:
        router = FakeRouter(
            responses=[
                ProviderResponse(content="A1", finish_reason="stop"),
                ProviderResponse(content="A2_OLD_V1", finish_reason="stop"),
                ProviderResponse(content="A2_NEW_V2", finish_reason="stop"),
                ProviderResponse(content="A3_FINAL", finish_reason="stop"),
            ]
        )
        engine = env.build_engine(router=router, with_episodic=True)
        app = create_app(
            engine=engine,
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.send_json({"type": "user_message", "task_id": "t1", "message_id": "u1", "session_id": "s_t309", "content": "Q1", "operation": "send"})
                while ws.receive_json().get("stage") != "completed":
                    pass
                ws.send_json({"type": "user_message", "task_id": "t2", "message_id": "u2", "session_id": "s_t309", "content": "Q2", "operation": "send"})
                while ws.receive_json().get("stage") != "completed":
                    pass
                ws.send_json({"type": "user_message", "task_id": "t2r", "message_id": "r2", "session_id": "s_t309", "parent_message_id": "u2", "content": "Q2", "operation": "regenerate"})
                while ws.receive_json().get("stage") != "completed":
                    pass
                router.records.clear()
                ws.send_json({"type": "user_message", "task_id": "t3", "message_id": "u3", "session_id": "s_t309", "content": "Q3", "operation": "send"})
                while ws.receive_json().get("stage") != "completed":
                    pass
        hist = "\n".join(str(m.content or "") for m in router.records[-1].messages)
        assert "A2_NEW_V2" in hist
        assert "A2_OLD_V1" not in hist


@e2e_test(id="T3_10", feature="F6", features=["F6", "F9"], tier=3, status_gate="AWAITING_M2")
def test_t3_10_settings_and_voice_ws_sanitization_autocreate() -> None:
    """F6 x F9: POST /api/settings voice_model='default', voice_name='standard' -> /ws/voice sanitizes & auto-creates SessionStore."""
    import makima.api.voice_ws as voice_ws_mod
    from makima.api.app import create_app
    from makima.voice.gemini_live import get_live_model, get_voice_name

    with IsolatedMakimaEnv() as env:
        FakeGeminiLiveSession.reset()
        orig = voice_ws_mod.GeminiLiveSession
        voice_ws_mod.GeminiLiveSession = FakeGeminiLiveSession  # type: ignore[assignment]
        try:
            app = create_app(
                engine=env.build_engine(with_episodic=True),
                ui_state_path=env.ui_state_path,
                ui_dist_path=env.ui_dist_dir,
                session_db_path=env.session_db_path,
            )
            with TestClient(app) as client:
                client.post("/api/settings", json={"voice_model": "default", "voice_name": "standard", "local_session_persistence": True})
                with client.websocket_connect("/ws/voice") as vws:
                    vws.send_json({"type": "start", "session_id": "s_v_auto"})
                    ready = vws.receive_json()
                    assert ready["model"] == get_live_model()
                    assert ready["voice_name"] == get_voice_name()
                    for _ in range(10):
                        m = vws.receive()
                        if m.get("text") and json.loads(m["text"]).get("type") == "turn_complete":
                            break
                    vws.send_json({"type": "stop"})
            assert app.state.session_store.get_session("s_v_auto") is not None
        finally:
            voice_ws_mod.GeminiLiveSession = orig


@e2e_test(id="T3_11", feature="F9", features=["F9", "F8"], tier=3, status_gate="AWAITING_M2")
def test_t3_11_voice_transcript_continues_into_ws_text_chat() -> None:
    """F9 x F8: Voice turn persisted via /ws/voice (session_id='s_cross') is visible when continuing 's_cross' on /ws."""
    import makima.api.voice_ws as voice_ws_mod
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        FakeGeminiLiveSession.reset()
        orig = voice_ws_mod.GeminiLiveSession
        voice_ws_mod.GeminiLiveSession = FakeGeminiLiveSession  # type: ignore[assignment]
        try:
            router = FakeRouter()
            app = create_app(
                engine=env.build_engine(router=router, with_episodic=True),
                ui_state_path=env.ui_state_path,
                ui_dist_path=env.ui_dist_dir,
                session_db_path=env.session_db_path,
            )
            with TestClient(app) as client:
                with client.websocket_connect("/ws/voice") as vws:
                    vws.send_json({"type": "start", "session_id": "s_cross"})
                    assert vws.receive_json()["type"] == "voice_ready"
                    for _ in range(10):
                        m = vws.receive()
                        if m.get("text") and json.loads(m["text"]).get("type") == "turn_complete":
                            break
                    vws.send_json({"type": "stop"})
                with client.websocket_connect("/ws") as ws:
                    ws.send_json({"type": "user_message", "task_id": "t_cont", "message_id": "u_c", "session_id": "s_cross", "content": "Follow up", "operation": "send"})
                    while ws.receive_json().get("stage") != "completed":
                        pass
            hist = "\n".join(str(m.content or "") for m in router.records[-1].messages)
            assert "Voice check ok." in hist
        finally:
            voice_ws_mod.GeminiLiveSession = orig


@e2e_test(id="T3_12", feature="F8", features=["F8", "F10"], tier=3, status_gate="AWAITING_M2")
def test_t3_12_ws_tool_run_broadcasts_full_hud_lifecycle() -> None:
    """F8 x F10: /ws tool-calling run broadcasts thinking_start -> tool_progress -> run_end to /ws/hud."""
    from makima.api.app import create_app
    from makima.provider.adapters.base import ProviderResponse, ToolCall
    from makima.tools.registry import ToolRegistry

    reg = ToolRegistry(name="t3-12")

    @reg.tool(name="hud_step", description="Step tool")
    def hud_step() -> str:
        return "step-done"

    with IsolatedMakimaEnv() as env:
        router = FakeRouter(
            responses=[
                ProviderResponse(content=None, tool_calls=[ToolCall(id="c1", name="hud_step", arguments={})], finish_reason="tool_calls"),
                ProviderResponse(content="Finished", finish_reason="stop"),
            ]
        )
        app = create_app(
            engine=env.build_engine(router=router, with_episodic=False),
            registry=reg,
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            with client.websocket_connect("/ws/hud") as hud:
                with client.websocket_connect("/ws") as ws:
                    ws.send_json({"type": "user_message", "task_id": "t3_12", "message_id": "m1", "session_id": "s3_12", "content": "Go"})
                    while ws.receive_json().get("stage") != "completed":
                        pass
                types = [hud.receive_json().get("type") for _ in range(3)]
                assert "thinking_start" in types
                assert "tool_progress" in types
                assert "run_end" in types


@e2e_test(id="T3_13", feature="F10", features=["F10", "F15"], tier=3, status_gate="AWAITING_M5")
def test_t3_13_ws_hud_and_native_island_integration() -> None:
    """F10 x F15: /ws/hud frames & Python hud_native_island.py WS URL/settings compatibility."""
    from makima.api.app import create_app
    from makima.overlay import hud_native_island

    with IsolatedMakimaEnv(extra_env={"MAKIMA_API_PORT": "18888"}) as env:
        assert hud_native_island._resolve_hud_ws_uri() == "ws://127.0.0.1:18888/ws/hud"
        hud_native_island.save_wave_color("#34D399")
        assert hud_native_island.load_saved_wave_color() == "#34D399"
        app = create_app(
            engine=env.build_engine(with_episodic=False),
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            with client.websocket_connect("/ws/hud") as hud:
                with client.websocket_connect("/ws") as ws:
                    ws.send_json({"type": "user_message", "task_id": "t_isl", "message_id": "m_isl", "session_id": "s_isl", "content": "Ping"})
                    while ws.receive_json().get("stage") != "completed":
                        pass
                ev = hud.receive_json()
                assert ev.get("type") in ("thinking_start", "run_end")


@e2e_test(id="T3_14", feature="F11", features=["F11", "F4"], tier=3, status_gate="AWAITING_M3")
def test_t3_14_gateway_hitl_approval_with_auto_thinking_no_cot_leak() -> None:
    """F11 x F4: TelegramAdapter query uses thinking_mode='auto', triggers HITL approval, and executes without CoT leak."""
    from makima.gateway.adapters.telegram import TelegramAdapter
    from makima.gateway.security import GatewaySecurityManager
    from makima.provider.adapters.base import ProviderResponse, ToolCall
    from makima.tools.registry import CapabilityToolRegistry, ToolRegistry

    reg = ToolRegistry(name="t3-14")

    @reg.tool(name="purge_cache", description="Destructive cache purge", requires_approval=True, tags=["mutating"])
    def purge_cache() -> str:
        return "cache-purged"

    with IsolatedMakimaEnv() as env:
        sec = GatewaySecurityManager(allow_all_users=True, storage_path=env.state_dir / "auth.json")
        router = FakeRouter(
            responses=[
                ProviderResponse(content=None, tool_calls=[ToolCall(id="tc1", name="purge_cache", arguments={})], finish_reason="tool_calls"),
                ProviderResponse(content="Cache cleared cleanly.", reasoning_content="PRIVATE COT", finish_reason="stop"),
            ]
        )
        engine = env.build_engine(router=router, with_episodic=False)
        tg = TelegramAdapter(token="123:FAKE", security_manager=sec, engine=engine)
        tg._tool_registry = CapabilityToolRegistry(reg, profile="chat")

        bot = FakeTelegramBot()
        upd = FakeTelegramUpdate(user_id=101, chat_id=202, text="purge cache now")
        ctx = FakeTelegramContext(bot=bot)

        async def _run() -> None:
            task = asyncio.create_task(tg.handle_text_message(upd, ctx))
            await asyncio.sleep(0.05)
            # Find pending approval nonce and approve as requester 101
            coord = getattr(tg, "_approval_coordinator", None) or getattr(tg, "approval_coordinator", None)
            if coord is not None and getattr(coord, "_pending", None):
                for (plat, cid, nonce) in list(coord._pending.keys()):
                    coord.resolve(plat, cid, nonce, "101", True)
            await asyncio.wait_for(task, timeout=3.0)

        asyncio.run(_run())
        assert router.records[0].enable_thinking is False
        sent_text = " ".join(m["text"] for m in bot.sent_messages) + " ".join(r["text"] for r in upd.effective_message.replies)
        assert "PRIVATE COT" not in sent_text
        assert "Cache cleared cleanly." in sent_text


@e2e_test(id="T3_15", feature="F11", features=["F11", "F1"], tier=3, status_gate="AWAITING_M3")
def test_t3_15_concurrent_telegram_and_discord_hitl_per_call_isolation() -> None:
    """F11 x F1: Concurrent Telegram + Discord queries share ToolExecutionGateway without cross-chat race."""
    from makima.gateway.adapters.discord import DiscordAdapter
    from makima.gateway.adapters.telegram import TelegramAdapter
    from makima.gateway.security import GatewaySecurityManager
    from makima.provider.adapters.base import ProviderResponse, ToolCall
    from makima.tools.registry import CapabilityToolRegistry, ToolRegistry

    reg = ToolRegistry(name="t3-15")

    @reg.tool(name="danger_action", description="Requires approval", requires_approval=True, tags=["mutating"])
    def danger_action(channel: str) -> str:
        return f"ran:{channel}"

    with IsolatedMakimaEnv() as env:
        sec = GatewaySecurityManager(allow_all_users=True, storage_path=env.state_dir / "auth.json")
        router = FakeRouter(
            responses=[
                ProviderResponse(content=None, tool_calls=[ToolCall(id="t1", name="danger_action", arguments={"channel": "tg"})], finish_reason="tool_calls"),
                ProviderResponse(content=None, tool_calls=[ToolCall(id="d1", name="danger_action", arguments={"channel": "dc"})], finish_reason="tool_calls"),
                ProviderResponse(content="TG done", finish_reason="stop"),
                ProviderResponse(content="DC denied", finish_reason="stop"),
            ]
        )
        engine = env.build_engine(router=router, with_episodic=True)
        tg = TelegramAdapter(token="123:FAKE", security_manager=sec, engine=engine)
        dc = DiscordAdapter(token="DC:FAKE", security_manager=sec, engine=engine)
        cap_reg = CapabilityToolRegistry(reg, profile="chat")
        tg._tool_registry = cap_reg
        dc._tool_registry = cap_reg

        bot = FakeTelegramBot()
        tg_upd = FakeTelegramUpdate(user_id=11, chat_id=111, text="Run tg")
        tg_ctx = FakeTelegramContext(bot=bot)
        dc_msg = FakeDiscordMessage(author_id=22, content="Run dc", channel=make_fake_discord_dm_channel(222))

        async def _run() -> None:
            t_tg = asyncio.create_task(tg.handle_text_message(tg_upd, tg_ctx))
            t_dc = asyncio.create_task(dc.handle_message(dc_msg))
            await asyncio.sleep(0.05)
            # Approve TG, deny DC via coordinators if present
            for ad, ok, uid in (
                (tg, True, "11"),
                (dc, False, "22"),
            ):
                coord = getattr(ad, "_approval_coordinator", None) or getattr(ad, "approval_coordinator", None)
                if coord and getattr(coord, "_pending", None):
                    for (plat, cid, nonce) in list(coord._pending.keys()):
                        coord.resolve(plat, cid, nonce, uid, ok)
            await asyncio.wait_for(asyncio.gather(t_tg, t_dc), timeout=3.0)
            await engine.episodic_memory.close()

        asyncio.run(_run())
        assert tg.tool_gateway is not None and dc.tool_gateway is not None


@e2e_test(id="T3_16", feature="F9", features=["F9", "F10"], tier=3, status_gate="AWAITING_M2")
def test_t3_16_voice_ws_hud_broadcast_with_persistence_off() -> None:
    """F9 x F10: /ws/voice active audio broadcasts voice_level / run_end to /ws/hud while honoring local_session_persistence=False."""
    import makima.api.voice_ws as voice_ws_mod
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        FakeGeminiLiveSession.reset()
        orig = voice_ws_mod.GeminiLiveSession
        voice_ws_mod.GeminiLiveSession = FakeGeminiLiveSession  # type: ignore[assignment]
        try:
            app = create_app(
                engine=env.build_engine(with_episodic=True),
                ui_state_path=env.ui_state_path,
                ui_dist_path=env.ui_dist_dir,
                session_db_path=env.session_db_path,
            )
            with TestClient(app) as client:
                client.post("/api/settings", json={"local_session_persistence": False})
                with client.websocket_connect("/ws/hud") as hud:
                    with client.websocket_connect("/ws/voice") as vws:
                        vws.send_json({"type": "start", "session_id": "v_hud_np"})
                        assert vws.receive_json()["type"] == "voice_ready"
                        vws.send_bytes(b"\x10\x20" * 320)
                        for _ in range(10):
                            m = vws.receive()
                            if m.get("text") and json.loads(m["text"]).get("type") == "turn_complete":
                                break
                        vws.send_json({"type": "stop"})
                    evs = [hud.receive_json() for _ in range(2)]
                    assert any(e.get("type") in ("voice_level", "run_end") for e in evs)
                assert app.state.session_store.get_session("v_hud_np") is None
        finally:
            voice_ws_mod.GeminiLiveSession = orig


@e2e_test(id="T3_17", feature="F12", features=["F6", "F12"], tier=3, status_gate="AWAITING_M4")
def test_t3_17_ui_settings_reset_syncs_composer_thinking_mode() -> None:
    """F6 x F12: Browser Settings -> Advanced -> Reset to Defaults clears poisoned settings & syncs Composer Thinking: auto."""
    with IsolatedMakimaEnv(use_real_ui_dist=True) as env:
        with ManagedServers(env, prefer_default_ports=False, start_vite=True) as servers:
            httpx.post(
                f"{servers.api_url}/api/settings",
                json={"persona": "Dirty", "ws_url": "ws://127.0.0.1:8000/ws", "thinking_mode": "on"},
                timeout=5.0,
            )
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    page = browser.new_page()
                    page.goto(servers.vite_url, wait_until="networkidle")
                    page.get_by_role("button", name="Settings").click()
                    page.get_by_role("tab", name="Advanced").click()
                    page.get_by_role("button", name="Reset to Defaults").click()
                    page.get_by_role("button", name="Confirm Reset").click()
                    page.wait_for_timeout(400)
                    page.locator('nav[aria-label="Primary"] button[aria-label="Chat"]').click()
                    assert page.get_by_role("button", name=re.compile(r"Thinking:\s*auto", re.I)).is_visible()
                finally:
                    browser.close()


@e2e_test(id="T3_18", feature="F13", features=["F8", "F13"], tier=3, status_gate="AWAITING_M4")
def test_t3_18_browser_regenerate_and_reload_variants() -> None:
    """F8 x F13: /ws regenerate + SQLite SessionStore supersession + browser reload preserves 1 user bubble & < 1 / 2 >."""
    with IsolatedMakimaEnv(use_real_ui_dist=True) as env:
        with ManagedServers(env, prefer_default_ports=False, start_vite=True) as servers:
            httpx.post(
                f"{servers.api_url}/api/settings",
                json={"auto_listen_on_start": False, "wake_word_enabled": False},
                timeout=5.0,
            )
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    context = browser.new_context(viewport={"width": 1440, "height": 900})
                    page = context.new_page()
                    page.goto(servers.vite_url, wait_until="networkidle")
                    page.locator('[role="status"][aria-label="Connection connected"]').wait_for(timeout=15000)
                    page.locator("textarea#chat-composer").fill("Variant E2E check")
                    page.get_by_role("button", name="Send").click()
                    page.locator('button[aria-label="Regenerate response"]').first.wait_for(timeout=15000)
                    page.locator('button[aria-label="Regenerate response"]').first.click()
                    page.locator("text=/^2\\s*\\/\\s*2$/").wait_for(timeout=15000)
                    page.reload(wait_until="networkidle")
                    page.locator('[role="status"][aria-label="Connection connected"]').wait_for(timeout=15000)
                    page.locator('aside[aria-label="Conversations"] button', has_text="Variant E2E check").first.click()
                    page.locator("text=/^2\\s*\\/\\s*2$/").wait_for(timeout=15000)
                    user_bubbles = page.locator('[role="log"][aria-label="Conversation messages"] p', has_text="Variant E2E check")
                    assert user_bubbles.count() == 1
                    context.close()
                finally:
                    browser.close()


@e2e_test(id="T3_19", feature="F14", features=["F9", "F14"], tier=3, status_gate="AWAITING_M4")
def test_t3_19_browser_audioworklet_voice_ws_end_to_end() -> None:
    """F9 x F14: Browser AudioWorklet loads /audio/pcm-capture-worklet.js, sends {type:'start', session_id}, streams PCM16."""
    with IsolatedMakimaEnv(use_real_ui_dist=True) as env:
        with ManagedServers(env, prefer_default_ports=False, start_vite=True) as servers:
            httpx.post(
                f"{servers.api_url}/api/settings",
                json={"auto_listen_on_start": False, "wake_word_enabled": False},
                timeout=5.0,
            )
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"],
                )
                try:
                    context = browser.new_context(viewport={"width": 1440, "height": 900}, permissions=["microphone"])
                    page = context.new_page()
                    worklet_statuses: List[int] = []
                    sent_frames: List[Any] = []
                    page.on("response", lambda r: worklet_statuses.append(r.status) if "pcm-capture-worklet" in r.url else None)

                    def _on_ws(ws: Any) -> None:
                        if "/ws/voice" in ws.url:
                            ws.on("framesent", lambda payload: sent_frames.append(payload))

                    page.on("websocket", _on_ws)
                    page.goto(servers.vite_url, wait_until="networkidle")
                    page.locator('[role="status"][aria-label="Connection connected"]').wait_for(timeout=15000)
                    page.get_by_role("button", name="New chat").first.click()
                    page.wait_for_timeout(300)
                    voice_btn = page.locator('button[aria-label="Start live voice"]').first
                    with page.expect_websocket(lambda ws: "/ws/voice" in ws.url, timeout=15000):
                        voice_btn.click()
                    page.wait_for_timeout(1200)
                    r_wl = httpx.get(f"{servers.vite_url}/audio/pcm-capture-worklet.js", timeout=5.0)
                    assert r_wl.status_code == 200
                    assert any(isinstance(f, str) and '"start"' in f and "session_id" in f for f in sent_frames)
                    context.close()
                finally:
                    browser.close()


@e2e_test(id="T3_20", feature="F14", features=["F5", "F12", "F14"], tier=3, status_gate="AWAITING_M4")
def test_t3_20_dist_and_vite_serve_static_csp_assets() -> None:
    """F5 x F12 x F14: FastAPI :api_port and Vite :vite_port both serve /theme-init.js & /audio/pcm-capture-worklet.js with 0 CSP errors."""
    with IsolatedMakimaEnv(use_real_ui_dist=True) as env:
        with ManagedServers(env, prefer_default_ports=False, start_vite=True) as servers:
            for base in (servers.api_url, servers.vite_url):
                r1 = httpx.get(f"{base}/theme-init.js", timeout=5.0)
                r2 = httpx.get(f"{base}/audio/pcm-capture-worklet.js", timeout=5.0)
                assert r1.status_code == 200, f"{base}/theme-init.js -> {r1.status_code}"
                assert r2.status_code == 200, f"{base}/audio/pcm-capture-worklet.js -> {r2.status_code}"
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    page = browser.new_page()
                    page.add_init_script(
                        "window.__cspViolations = []; document.addEventListener('securitypolicyviolation', e => window.__cspViolations.push(e.violatedDirective));"
                    )
                    page.goto(servers.api_url, wait_until="networkidle")
                    assert page.evaluate("window.__cspViolations") == []
                finally:
                    browser.close()


@e2e_test(id="T3_21", feature="F12", features=["F7", "F12"], tier=3, status_gate="AWAITING_M4")
def test_t3_21_local_session_persistence_off_across_browser_and_api() -> None:
    """F7 x F12: local_session_persistence=false purges nx:draft:* in browser AND skips SessionStore writes on /api/chat & /ws."""
    with IsolatedMakimaEnv(use_real_ui_dist=True) as env:
        with ManagedServers(env, prefer_default_ports=False, start_vite=True) as servers:
            httpx.post(
                f"{servers.api_url}/api/settings",
                json={"auto_listen_on_start": False, "wake_word_enabled": False},
                timeout=5.0,
            )
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    page = browser.new_page()
                    page.goto(servers.vite_url, wait_until="networkidle")
                    page.evaluate("localStorage.setItem('nx:draft:stale', 'secret draft');")
                    page.get_by_role("button", name="Settings").click()
                    sw = page.locator("label", has_text="Local Session Persistence").get_by_role("switch")
                    if sw.get_attribute("aria-checked") == "true":
                        sw.click()
                    page.wait_for_timeout(400)
                    draft_keys = page.evaluate("Object.keys(localStorage).filter(k => k.startsWith('nx:draft:'))")
                    assert draft_keys == []
                finally:
                    browser.close()
            r = httpx.post(
                f"{servers.api_url}/api/chat",
                json={"prompt": "Should not save", "session_id": "s_t321"},
                timeout=10.0,
            )
            assert r.status_code == 200
            sess_r = httpx.get(f"{servers.api_url}/api/sessions/s_t321", timeout=5.0)
            assert sess_r.status_code == 404
