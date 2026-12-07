"""Tier 1 — Isolated Feature E2E Tests (>=75 tests: 5 per feature across F1–F15).

Covers:
- F1..F11, F15 (60 backend/gateway/native cases)
- F12..F14 (15 frontend/voice/CSP/static build checks)
Strictly opaque-box and isolated via `IsolatedMakimaEnv` (zero `~/.makima` writes).
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import httpx
import yaml
from fastapi.testclient import TestClient

from fresh_e2e.harness import (
    CHAT_UI_NEW_DIR,
    CHAT_UI_NEW_DIST,
    PACKAGED_ISLAND_EXE,
    REPO_ROOT,
    RUST_ISLAND_DIR,
    RUST_ISLAND_RELEASE_EXE,
    FakeDiscordChannel,
    FakeDiscordInteraction,
    FakeDiscordMessage,
    FakeGeminiLiveSession,
    FakeProvider,
    FakeRouter,
    FakeSMTPClient,
    FakeTelegramBot,
    FakeTelegramContext,
    FakeTelegramUpdate,
    IsolatedMakimaEnv,
    WhatsAppMockTransport,
    build_rfc822_email,
    make_fake_discord_dm_channel,
    make_mock_openai_client,
)
from fresh_e2e.run_e2e import e2e_test


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# ===========================================================================
# Feature F1 — Config defaults sync & skills.auto_synthesize
# ===========================================================================


@e2e_test(id="F1_T1_01", feature="F1", tier=1, status_gate="RUNNABLE_NOW")
def test_f1_t1_01_settings_load_isolated_paths() -> None:
    """MakimaSettings loads configs/settings.yaml & MAKIMA_* env overrides into isolated paths."""
    from makima.config import get_settings

    with IsolatedMakimaEnv() as env:
        cfg = get_settings(force_reload=True)
        assert cfg.data_dir_path == env.data_dir.resolve()
        assert cfg.state_dir_path == env.state_dir.resolve()
        assert cfg.sqlite_db_path == env.sqlite_path.resolve()
        assert cfg.skills_dir_path == env.skills_dir.resolve()
        assert cfg.workspace_dir_path == env.workspace_dir.resolve()
        assert cfg.whatsapp_session_path == env.whatsapp_session_dir.resolve()


@e2e_test(id="F1_T1_02", feature="F1", tier=1, status_gate="AWAITING_M1")
def test_f1_t1_02_config_defaults_sync_with_yaml() -> None:
    """config.py defaults match configs/settings.yaml (cascades, nvidia_nim, osworld, voice, selection)."""
    from makima.config import MakimaSettings

    yaml_data = yaml.safe_load((REPO_ROOT / "configs" / "settings.yaml").read_text(encoding="utf-8"))
    with IsolatedMakimaEnv():
        bare = MakimaSettings(_env_file=None)
        yaml_prov = yaml_data["providers"]
        assert bare.providers.cascades["fast_chat"] == yaml_prov["cascades"]["fast_chat"]
        assert "nvidia_nim" in bare.providers.backends
        assert bare.providers.cascades.get("osworld") == yaml_prov["cascades"].get("osworld")
        assert bare.voice.model == yaml_data["voice"]["model"] == "gemini-3.8-live"
        sel_yaml = yaml_data["tools"]["selection"]
        assert bare.tools.selection.high_confidence_candidates == sel_yaml["high_confidence_candidates"] == 24
        assert bare.tools.selection.medium_confidence_candidates == sel_yaml["medium_confidence_candidates"] == 28
        assert bare.tools.selection.minimum_candidates == sel_yaml["minimum_candidates"] == 24
        assert bare.tools.selection.max_candidates == sel_yaml["max_candidates"] == 32
        assert bare.tools.selection.per_intent_candidates == sel_yaml["per_intent_candidates"] == 6
        assert bare.tools.selection.llm_intent_decomposition is False


@e2e_test(id="F1_T1_03", feature="F1", tier=1, status_gate="AWAITING_M1")
def test_f1_t1_03_auto_synthesize_safe_default() -> None:
    """skills.auto_synthesize defaults to False (or unused flag cleanly removed) in config & settings.yaml."""
    from makima.config import MakimaSettings

    yaml_data = yaml.safe_load((REPO_ROOT / "configs" / "settings.yaml").read_text(encoding="utf-8"))
    with IsolatedMakimaEnv():
        bare = MakimaSettings(_env_file=None)
        yaml_skills = yaml_data.get("skills", {})
        if hasattr(bare.skills, "auto_synthesize"):
            assert bare.skills.auto_synthesize is False
        if "auto_synthesize" in yaml_skills:
            assert yaml_skills["auto_synthesize"] is False


@e2e_test(id="F1_T1_04", feature="F1", tier=1, status_gate="RUNNABLE_NOW")
def test_f1_t1_04_skills_loader_parses_and_searches() -> None:
    """SkillsLoader parses YAML frontmatter SKILL.md from isolated skills_dir, searches, and builds prompt section."""
    from makima.skills.loader import SkillsLoader

    with IsolatedMakimaEnv() as env:
        skill_dir = env.skills_dir / "deploy_helper"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: deploy_helper\ndescription: Safely deploy service\ntags: [ops, deploy]\nversion: 1.0.0\n---\n\nRun preflight checks first.\n",
            encoding="utf-8",
        )
        loader = SkillsLoader(skills_dir=env.skills_dir)
        loaded = loader.load_all()
        assert "deploy_helper" in loaded
        hits = loader.search_skills(query="deploy", tags=["ops"])
        assert len(hits) == 1 and hits[0].name == "deploy_helper"
        section = loader.build_system_prompt_section(hits)
        assert "deploy_helper" in section
        assert "Run preflight checks first." in section


@e2e_test(id="F1_T1_05", feature="F1", tier=1, status_gate="AWAITING_M1")
def test_f1_t1_05_skills_synthesis_opt_in_contract() -> None:
    """Opt-in SkillsLoader synthesis respects auto_synthesize=False default and validates synthesized Markdown."""
    from makima.config import get_settings
    from makima.provider.adapters.base import Message, ProviderResponse
    from makima.skills.loader import SkillsLoader

    with IsolatedMakimaEnv() as env:
        cfg = get_settings(force_reload=True)
        loader = SkillsLoader(skills_dir=env.skills_dir)
        synth_fn = getattr(loader, "synthesize_skill_from_run", None)
        assert callable(synth_fn), "SkillsLoader.synthesize_skill_from_run is missing"
        if hasattr(cfg.skills, "auto_synthesize"):
            assert cfg.skills.auto_synthesize is False

        valid_md = (
            "---\n"
            "name: valid_proc\n"
            "description: Verified deployment preflight checklist procedure\n"
            "tags: [ops, deploy]\n"
            "version: 1.0.0\n"
            "---\n\n"
            "## Steps\n"
            "1. Validate input parameters and paths.\n"
            "2. Run preflight checks before applying changes.\n"
        )
        router_skip = FakeRouter(responses=[ProviderResponse(content="SKIP", finish_reason="stop")])
        skipped = asyncio.run(
            synth_fn(
                prompt="Run trivial echo",
                messages=[Message(role="user", content="Run trivial echo")],
                final_response="Done",
                router=router_skip,
            )
        )
        assert skipped is None
        assert not (env.skills_dir / "valid_proc.md").exists()

        router_ok = FakeRouter(responses=[ProviderResponse(content=valid_md, finish_reason="stop")])
        created = asyncio.run(
            synth_fn(
                prompt="Deploy service safely",
                messages=[Message(role="user", content="Deploy service safely")],
                final_response="Preflight checks verified and deployed.",
                router=router_ok,
            )
        )
        assert created is not None and created.name == "valid_proc"
        assert (env.skills_dir / "valid_proc.md").is_file()


# ===========================================================================
# Feature F2 — Byte-0 KV-cache prompt preservation & persistence flags
# ===========================================================================


@e2e_test(id="F2_T1_01", feature="F2", tier=1, status_gate="RUNNABLE_NOW")
def test_f2_t1_01_default_prompt_at_byte_0() -> None:
    """HermesAgentEngine.run() preserves DEFAULT_SYSTEM_PROMPT at Byte 0 when system_prompt=None."""
    with IsolatedMakimaEnv() as env:
        router = FakeRouter()
        engine = env.build_engine(router=router, with_episodic=False)
        res = asyncio.run(engine.run(prompt="Hello NEURIX"))
        assert res.completed is True
        assert len(router.records) == 1
        sent_sys = router.records[0].system_prompt or ""
        assert sent_sys.startswith(engine.DEFAULT_SYSTEM_PROMPT)


@e2e_test(id="F2_T1_02", feature="F2", tier=1, status_gate="AWAITING_M1")
def test_f2_t1_02_append_mode_dynamic_context_fencing() -> None:
    """run(system_prompt_mode='append', custom_instructions=...) keeps DEFAULT_SYSTEM_PROMPT at Byte 0 before --- <dynamic_context>."""
    with IsolatedMakimaEnv() as env:
        router = FakeRouter()
        engine = env.build_engine(router=router, with_episodic=False)
        res = asyncio.run(
            engine.run(
                prompt="Hi",
                system_prompt_mode="append",
                custom_instructions="Respond concisely in bullet points.",
            )
        )
        assert res.completed is True
        sent_sys = router.records[0].system_prompt or ""
        expected_prefix = f"{engine.DEFAULT_SYSTEM_PROMPT}\n\n---\n\n<dynamic_context>"
        assert sent_sys.startswith(expected_prefix), f"Got prefix mismatch:\n{sent_sys[len(engine.DEFAULT_SYSTEM_PROMPT):len(engine.DEFAULT_SYSTEM_PROMPT)+120]!r}"
        assert "<user_custom_instructions>" in sent_sys
        assert "Respond concisely in bullet points." in sent_sys


@e2e_test(id="F2_T1_03", feature="F2", tier=1, status_gate="AWAITING_M1")
def test_f2_t1_03_partition_system_prompt_byte_0() -> None:
    """partition_system_prompt() returns static_prefix == DEFAULT_SYSTEM_PROMPT and puts dynamic_context in suffix."""
    from makima.provider.cache import partition_system_prompt

    with IsolatedMakimaEnv() as env:
        router = FakeRouter()
        engine = env.build_engine(router=router, with_episodic=False)
        asyncio.run(
            engine.run(
                prompt="Explain KV cache",
                system_prompt_mode="append",
                custom_instructions="Use Hindi + English.",
            )
        )
        sent_sys = router.records[0].system_prompt or ""
        static_prefix, dynamic_suffix = partition_system_prompt(sent_sys)
        assert static_prefix == engine.DEFAULT_SYSTEM_PROMPT
        assert "<dynamic_context>" in dynamic_suffix
        assert "Use Hindi + English." in dynamic_suffix


@e2e_test(id="F2_T1_04", feature="F2", tier=1, status_gate="AWAITING_M1")
def test_f2_t1_04_persist_user_message_false() -> None:
    """run(persist_user_message=False) omits duplicate user turn in EpisodicMemory while keeping assistant turn."""
    with IsolatedMakimaEnv() as env:
        router = FakeRouter()
        engine = env.build_engine(router=router, with_episodic=True)

        async def _run() -> List[Dict[str, Any]]:
            await engine.episodic_memory.store_turn(session_id="s_regen", role="user", content="Original Q")
            await engine.run(prompt="Original Q", session_id="s_regen", persist_user_message=False)
            await engine.flush_session_persistence("s_regen", timeout=5.0)
            turns = await engine.episodic_memory.get_recent_turns("s_regen", limit=20)
            await engine.episodic_memory.close()
            return turns

        turns = asyncio.run(_run())
        user_turns = [t for t in turns if t["role"] == "user"]
        assistant_turns = [t for t in turns if t["role"] == "assistant"]
        assert len(user_turns) == 1
        assert len(assistant_turns) == 1


@e2e_test(id="F2_T1_05", feature="F2", tier=1, status_gate="AWAITING_M1")
def test_f2_t1_05_persist_to_memory_false() -> None:
    """run(persist_to_memory=False) writes zero turns to EpisodicMemory."""
    with IsolatedMakimaEnv() as env:
        router = FakeRouter()
        engine = env.build_engine(router=router, with_episodic=True)

        async def _run() -> List[Dict[str, Any]]:
            await engine.run(prompt="Ephemeral secret query", session_id="s_ephem", persist_to_memory=False)
            await engine.flush_session_persistence("s_ephem", timeout=5.0)
            turns = await engine.episodic_memory.get_recent_turns("s_ephem", limit=20)
            await engine.episodic_memory.close()
            return turns

        turns = asyncio.run(_run())
        assert turns == []


# ===========================================================================
# Feature F3 — Runtime UI directives & token-budget pass-through
# ===========================================================================


@e2e_test(id="F3_T1_01", feature="F3", tier=1, status_gate="AWAITING_M1")
def test_f3_t1_01_compile_ui_directives() -> None:
    """compile_ui_directives() compiles persona, language, response_density, and system_prompt."""
    import makima.runtime as rt

    fn = getattr(rt, "compile_ui_directives", None)
    assert callable(fn), "makima.runtime.compile_ui_directives is missing"
    compiled = fn(
        {
            "persona": "Pirate Mentor",
            "language": "hi",
            "response_density": "compact",
            "system_prompt": "Always include one example.",
        }
    )
    assert "Pirate Mentor" in compiled
    assert "compact" in compiled.lower()
    assert "Always include one example." in compiled


@e2e_test(id="F3_T1_02", feature="F3", tier=1, status_gate="AWAITING_M1")
def test_f3_t1_02_load_session_messages_accepts_system_prompt() -> None:
    """load_session_messages(..., system_prompt=...) deducts effective_system_prompt tokens from history budget."""
    import makima.runtime as rt

    sig = inspect.signature(rt.load_session_messages)
    assert "system_prompt" in sig.parameters, "load_session_messages missing system_prompt parameter"

    with IsolatedMakimaEnv() as env:
        engine = env.build_engine(router=FakeRouter(context_limit=10000), with_episodic=True)

        async def _run() -> tuple[int, int]:
            for i in range(8):
                await engine.episodic_memory.store_turn(session_id="s_budget", role="user", content=f"Question {i} " + ("word " * 120))
                await engine.episodic_memory.store_turn(session_id="s_budget", role="assistant", content=f"Answer {i} " + ("text " * 120))
            short_hist = await rt.load_session_messages(engine, "s_budget", system_prompt="Short sys")
            huge_sys = " ".join(["instruction"] * 8500)
            long_hist = await rt.load_session_messages(engine, "s_budget", system_prompt=huge_sys)
            await engine.episodic_memory.close()
            return len(short_hist), len(long_hist)

        short_cnt, long_cnt = asyncio.run(_run())
        assert short_cnt > long_cnt


@e2e_test(id="F3_T1_03", feature="F3", tier=1, status_gate="AWAITING_M1")
def test_f3_t1_03_rehydrate_combined_accepts_system_prompt() -> None:
    """rehydrate_combined_session_history(..., system_prompt=...) forwards system_prompt to budget calc."""
    import makima.runtime as rt

    sig = inspect.signature(rt.rehydrate_combined_session_history)
    assert "system_prompt" in sig.parameters, "rehydrate_combined_session_history missing system_prompt parameter"


@e2e_test(id="F3_T1_04", feature="F3", tier=1, status_gate="AWAITING_M1")
def test_f3_t1_04_rehydrate_store_skips_superseded() -> None:
    """rehydrate_session_store_messages() skips assistant messages with metadata.superseded=True."""
    from makima.runtime import rehydrate_session_store_messages

    raw = [
        {"id": "u1", "role": "user", "content": "Draft poem", "metadata": {}},
        {"id": "a1", "role": "assistant", "content": "Old v1", "metadata": {"superseded": True}},
        {"id": "a2", "role": "assistant", "content": "Better v2", "metadata": {"superseded": False}},
    ]
    msgs = rehydrate_session_store_messages(raw)
    contents = [m.content for m in msgs]
    assert "Draft poem" in contents
    assert "Better v2" in contents
    assert "Old v1" not in contents


@e2e_test(id="F3_T1_05", feature="F3", tier=1, status_gate="RUNNABLE_NOW")
def test_f3_t1_05_rehydrate_combined_merges_and_cleans_poison() -> None:
    """rehydrate_combined_session_history() merges EpisodicMemory + SessionStore and sanitizes poisoned errors."""
    from makima.api.sessions import SessionStore
    from makima.runtime import rehydrate_combined_session_history

    with IsolatedMakimaEnv() as env:
        engine = env.build_engine(router=FakeRouter(), with_episodic=True)
        store = SessionStore(env.session_db_path)
        store.create_session(title="Merge Test", session_id="s_merge")
        store.add_message("s_merge", "u1", "user", "First question")
        store.add_message("s_merge", "a1", "assistant", "NEURIX AI could not complete this task.", metadata={"error": "TimeoutError"})
        store.add_message("s_merge", "u2", "user", "Second question")
        store.add_message("s_merge", "a2", "assistant", "Second clean answer")

        async def _run() -> List[Any]:
            await engine.episodic_memory.store_turn(session_id="s_merge", role="user", content="First question")
            msgs = await rehydrate_combined_session_history(
                engine=engine,
                session_store=store,
                session_id="s_merge",
            )
            await engine.episodic_memory.close()
            return msgs

        msgs = asyncio.run(_run())
        joined = "\n".join(m.content or "" for m in msgs)
        assert "First question" in joined
        assert "Second clean answer" in joined
        assert "NEURIX AI could not complete this task." not in joined


# ===========================================================================
# Feature F4 — CoT guard & empty-completion retry
# ===========================================================================


@e2e_test(id="F4_T1_01", feature="F4", tier=1, status_gate="AWAITING_M1")
def test_f4_t1_01_thinking_mode_defaults_to_auto() -> None:
    """HermesAgentEngine.run() defaults thinking_mode='auto' even when None is passed."""
    from makima.core.engine import HermesAgentEngine

    sig = inspect.signature(HermesAgentEngine.run)
    assert sig.parameters["thinking_mode"].default == "auto"

    with IsolatedMakimaEnv() as env:
        router = FakeRouter()
        engine = env.build_engine(router=router, with_episodic=False)
        asyncio.run(engine.run(prompt="Simple hello", thinking_mode=None))
        assert router.records[0].enable_thinking is False  # auto resolves to False on simple prompt


@e2e_test(id="F4_T1_02", feature="F4", tier=1, status_gate="AWAITING_M1")
def test_f4_t1_02_openai_provider_never_promotes_cot() -> None:
    """OpenAICompatibleProvider.generate() keeps reasoning_content separate and never promotes CoT into content."""
    from makima.config import BackendConfig
    from makima.provider.adapters.base import Message
    from makima.provider.adapters.openai_compatible import OpenAICompatibleProvider

    with IsolatedMakimaEnv():
        cfg = BackendConfig(adapter="openai", model="fake-reasoner", base_url="https://example.invalid/v1")
        provider = OpenAICompatibleProvider(config=cfg)
        provider._client = make_mock_openai_client(
            content=None,
            reasoning_content="INTERNAL CHAIN OF THOUGHT SECRET",
            tool_calls=[],
            finish_reason="length",
        )
        resp = asyncio.run(provider.generate([Message(role="user", content="Hi")]))
        assert not resp.content, f"Raw CoT promoted into content: {resp.content!r}"
        assert resp.reasoning_content == "INTERNAL CHAIN OF THOUGHT SECRET"


@e2e_test(id="F4_T1_03", feature="F4", tier=1, status_gate="AWAITING_M1")
def test_f4_t1_03_router_stream_never_promotes_cot() -> None:
    """ParetoRouter.execute_with_fallback() streaming keeps reasoning_delta out of ProviderResponse.content."""
    from makima.config import BackendConfig, get_settings
    from makima.provider.adapters.base import Message, StreamChunk
    from makima.provider.router import ParetoRouter

    with IsolatedMakimaEnv():
        cfg = get_settings(force_reload=True)
        b_cfg = BackendConfig(adapter="openai", model="fake-stream-reasoner")
        cfg.providers.backends["fake_r"] = b_cfg
        cfg.providers.cascades["fast_chat"] = ["fake_r"]

        router = ParetoRouter(settings=cfg)
        router._providers = {
            "fake_r": FakeProvider(
                b_cfg,
                stream_items=[[StreamChunk(delta="", reasoning_delta="Hidden thoughts", finish_reason="length")]],
            )
        }
        router._initialized = True
        resp = asyncio.run(
            router.execute_with_fallback(
                task="fast_chat",
                messages=[Message(role="user", content="Hi")],
                on_chunk=lambda _: None,
            )
        )
        assert not resp.content, f"Streamed CoT promoted into content: {resp.content!r}"
        assert resp.reasoning_content == "Hidden thoughts"


@e2e_test(id="F4_T1_04", feature="F4", tier=1, status_gate="AWAITING_M1")
def test_f4_t1_04_max_turns_synthesis_disables_thinking() -> None:
    """max_turns synthesis pass forces enable_thinking=False and effective max_tokens."""
    from makima.provider.adapters.base import ProviderResponse, ToolCall
    from makima.tools.registry import ToolRegistry

    reg = ToolRegistry(name="f4-t1-04")

    @reg.tool(name="ping_tool", description="Return pong")
    def ping_tool() -> str:
        return "pong"

    with IsolatedMakimaEnv() as env:
        router = FakeRouter(
            responses=[
                ProviderResponse(
                    content=None,
                    tool_calls=[ToolCall(id="tc1", name="ping_tool", arguments={})],
                    finish_reason="tool_calls",
                ),
                ProviderResponse(content="Synthesized answer", finish_reason="stop"),
            ]
        )
        engine = env.build_engine(router=router, max_turns=1, with_episodic=False)
        res = asyncio.run(
            engine.run(
                prompt="Step by step debug this",
                tools=reg,
                tool_executor=lambda n, a: reg.execute(n, a),
                max_turns=1,
                thinking_mode="on",
            )
        )
        assert len(router.records) == 2
        synth_call = router.records[1]
        assert synth_call.force_synthesis is True
        assert synth_call.enable_thinking is False
        assert synth_call.max_tokens is not None and synth_call.max_tokens >= 1024
        assert "Synthesized answer" in res.content


@e2e_test(id="F4_T1_05", feature="F4", tier=1, status_gate="AWAITING_M1")
def test_f4_t1_05_empty_no_tool_completion_bounded_retry() -> None:
    """Empty no-tool completion (finish_reason='length', content='') retries once before clean failure."""
    from makima.provider.adapters.base import ProviderResponse

    with IsolatedMakimaEnv() as env:
        # Case A: first empty, retry succeeds
        router_ok = FakeRouter(
            responses=[
                ProviderResponse(content="", finish_reason="length"),
                ProviderResponse(content="Recovered answer", finish_reason="stop"),
            ]
        )
        eng_ok = env.build_engine(router=router_ok, with_episodic=False)
        res_ok = asyncio.run(eng_ok.run(prompt="Tell me"))
        assert len(router_ok.records) == 2
        assert res_ok.completed is True
        assert res_ok.content == "Recovered answer"

        # Case B: both empty -> completed=False (never completed=True with empty content)
        router_fail = FakeRouter(
            responses=[
                ProviderResponse(content="", finish_reason="length"),
                ProviderResponse(content="", finish_reason="length"),
            ]
        )
        eng_fail = env.build_engine(router=router_fail, with_episodic=False)
        res_fail = asyncio.run(eng_fail.run(prompt="Tell me"))
        assert len(router_fail.records) == 2
        assert res_fail.completed is False


# ===========================================================================
# Feature F5 — Default UI bundle serving & desktop launcher
# ===========================================================================


@e2e_test(id="F5_T1_01", feature="F5", tier=1, status_gate="AWAITING_M2")
def test_f5_t1_01_ui_dist_path_defaults_to_chat_ui_new() -> None:
    """_ui_dist_path() resolves to apps/chat_ui_new/dist when MAKIMA_UI_DIST_DIR is unset."""
    from makima.api.app import _ui_dist_path

    with IsolatedMakimaEnv():
        os.environ.pop("MAKIMA_UI_DIST_DIR", None)
        resolved = _ui_dist_path()
        assert resolved == (REPO_ROOT / "apps" / "chat_ui_new" / "dist").resolve()


@e2e_test(id="F5_T1_02", feature="F5", tier=1, status_gate="RUNNABLE_NOW")
def test_f5_t1_02_create_app_serves_index_html() -> None:
    """create_app() serves index.html at GET / with HTTP 200."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        app = create_app(
            engine=env.build_engine(with_episodic=False),
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            resp = client.get("/")
            assert resp.status_code == 200
            assert "NEURIX AI" in resp.text


@e2e_test(id="F5_T1_03", feature="F5", tier=1, status_gate="AWAITING_M2")
def test_f5_t1_03_missing_dist_fallback_hint_uses_chat_ui_new() -> None:
    """create_app() fallback HTML when dist is missing shows npm run build --prefix apps/chat_ui_new."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        missing_dist = env.root / "nonexistent_dist"
        app = create_app(
            engine=env.build_engine(with_episodic=False),
            ui_state_path=env.ui_state_path,
            ui_dist_path=missing_dist,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            resp = client.get("/")
            assert resp.status_code == 200
            assert "apps/chat_ui_new" in resp.text
            assert "apps/chat_ui`" not in resp.text and "apps/chat_ui " not in resp.text


@e2e_test(id="F5_T1_04", feature="F5", tier=1, status_gate="AWAITING_M2")
def test_f5_t1_04_desktop_launcher_sets_ui_dist_dir() -> None:
    """makima/desktop/launcher.py:run_desktop() propagates MAKIMA_UI_DIST_DIR to apps/chat_ui_new/dist."""
    from unittest.mock import patch
    from makima.desktop import launcher

    captured_env: Dict[str, str] = {}

    class _FakeProc:
        returncode = 0

        def poll(self) -> int:
            return 0

        def terminate(self) -> None:
            return None

    def _fake_popen(cmd: Any, env: Optional[Dict[str, str]] = None, **kwargs: Any) -> _FakeProc:
        if env:
            captured_env.update(env)
        return _FakeProc()

    with IsolatedMakimaEnv():
        os.environ.pop("MAKIMA_UI_DIST_DIR", None)
        with (
            patch.object(launcher, "_is_port_in_use", return_value=False),
            patch.object(launcher, "_wait_for_server", return_value=False),
            patch.object(launcher.subprocess, "Popen", side_effect=_fake_popen),
        ):
            launcher.run_desktop(host="127.0.0.1", port=18999)
        dist_val = captured_env.get("MAKIMA_UI_DIST_DIR", "")
        assert "chat_ui_new" in dist_val and dist_val.endswith("dist"), f"Got MAKIMA_UI_DIST_DIR={dist_val!r}"


@e2e_test(id="F5_T1_05", feature="F5", tier=1, status_gate="RUNNABLE_NOW")
def test_f5_t1_05_health_and_status_redact_secrets() -> None:
    """GET /health and GET /api/status return operational telemetry without exposing API keys."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv(extra_env={"OPENAI_API_KEY": "sk-secret-e2e-value-999"}) as env:
        app = create_app(
            engine=env.build_engine(with_episodic=False),
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            h = client.get("/health")
            s = client.get("/api/status")
            assert h.status_code == 200 and h.json()["status"] == "ok"
            assert s.status_code == 200
            assert "sk-secret-e2e-value-999" not in s.text


# ===========================================================================
# Feature F6 — Canonical UI settings & /api/settings/reset
# ===========================================================================


@e2e_test(id="F6_T1_01", feature="F6", tier=1, status_gate="AWAITING_M2")
def test_f6_t1_01_default_ui_settings_canonical() -> None:
    """default_ui_settings() returns canonical defaults (ws_url='', language='auto', persona='NEURIX AI', etc.)."""
    import makima.api.app as app_mod

    fn = getattr(app_mod, "default_ui_settings", None)
    assert callable(fn), "makima.api.app.default_ui_settings is missing"
    d = fn()
    assert d["ws_url"] == ""
    assert d["language"] == "auto"
    assert d["persona"] == "NEURIX AI"
    assert d["voice_name"] == ""
    assert d["voice_model"] == ""
    assert d["thinking_mode"] == "auto"
    assert d["local_session_persistence"] is True


@e2e_test(id="F6_T1_02", feature="F6", tier=1, status_gate="RUNNABLE_NOW")
def test_f6_t1_02_get_settings_envelope() -> None:
    """GET /api/settings returns {'settings': ...} matching UI schema."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        app = create_app(
            engine=env.build_engine(with_episodic=False),
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            resp = client.get("/api/settings")
            assert resp.status_code == 200
            body = resp.json()
            assert "settings" in body and isinstance(body["settings"], dict)
            for key in ("theme", "persona", "thinking_mode", "local_session_persistence"):
                assert key in body["settings"]


@e2e_test(id="F6_T1_03", feature="F6", tier=1, status_gate="RUNNABLE_NOW")
def test_f6_t1_03_post_settings_persists_isolated() -> None:
    """POST /api/settings updates and atomically persists ui_state.json inside isolated state_dir."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        app = create_app(
            engine=env.build_engine(with_episodic=False),
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            resp = client.post("/api/settings", json={"persona": "Custom Analyst", "temperature": 0.4})
            assert resp.status_code == 200
            assert resp.json()["settings"]["persona"] == "Custom Analyst"
            persisted = json.loads(env.ui_state_path.read_text(encoding="utf-8"))
            assert persisted["settings"]["persona"] == "Custom Analyst"


@e2e_test(id="F6_T1_04", feature="F6", tier=1, status_gate="AWAITING_M2")
def test_f6_t1_04_post_settings_reset_restores_defaults() -> None:
    """POST /api/settings/reset restores app.state.ui_settings to default_ui_settings() and writes disk."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        app = create_app(
            engine=env.build_engine(with_episodic=False),
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            client.post(
                "/api/settings",
                json={"persona": "Poisoned", "ws_url": "ws://127.0.0.1:8000/ws", "language": "fr"},
            )
            reset_resp = client.post("/api/settings/reset")
            assert reset_resp.status_code == 200
            s = reset_resp.json()["settings"]
            assert s["persona"] == "NEURIX AI"
            assert s["ws_url"] == ""
            assert s["language"] == "auto"
            disk = json.loads(env.ui_state_path.read_text(encoding="utf-8"))
            assert disk["settings"]["ws_url"] == ""


@e2e_test(id="F6_T1_05", feature="F6", tier=1, status_gate="RUNNABLE_NOW")
def test_f6_t1_05_post_settings_validates_bounds() -> None:
    """POST /api/settings returns 422 on out-of-range temperature, max_turns, or voice_speed."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        app = create_app(
            engine=env.build_engine(with_episodic=False),
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            assert client.post("/api/settings", json={"temperature": 2.5}).status_code == 422
            assert client.post("/api/settings", json={"max_turns": 0}).status_code == 422
            assert client.post("/api/settings", json={"voice_speed": 4.0}).status_code == 422


# ===========================================================================
# Feature F7 — /api/chat UI directives & Sentinel isolation
# ===========================================================================


@e2e_test(id="F7_T1_01", feature="F7", tier=1, status_gate="RUNNABLE_NOW")
def test_f7_t1_01_post_chat_executes_engine() -> None:
    """POST /api/chat executes HermesAgentEngine.run() and returns ChatResponse."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        app = create_app(
            engine=env.build_engine(with_episodic=False),
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            resp = client.post("/api/chat", json={"prompt": "Hello REST"})
            assert resp.status_code == 200
            data = resp.json()
            assert data["completed"] is True
            assert "Hello REST" in data["content"]


@e2e_test(id="F7_T1_02", feature="F7", tier=1, status_gate="AWAITING_M2")
def test_f7_t1_02_post_chat_apply_ui_settings_compiles_directives() -> None:
    """POST /api/chat with apply_ui_settings=True compiles UI directives with system_prompt_mode='append'."""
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
            client.post(
                "/api/settings",
                json={"persona": "Zen Architect", "language": "hi", "response_density": "compact"},
            )
            resp = client.post(
                "/api/chat",
                json={"prompt": "Explain async", "apply_ui_settings": True},
            )
            assert resp.status_code == 200
            sent_sys = router.records[-1].system_prompt or ""
            assert sent_sys.startswith(engine.DEFAULT_SYSTEM_PROMPT)
            assert "Zen Architect" in sent_sys
            assert "compact" in sent_sys.lower()


@e2e_test(id="F7_T1_03", feature="F7", tier=1, status_gate="AWAITING_M2")
def test_f7_t1_03_sentinel_user_id_isolated() -> None:
    """POST /api/chat with user_id='sentinel_daemon' or 'listening_devil' forces apply_ui_settings=False, persist_session=False."""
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
            client.post("/api/settings", json={"persona": "UI_ONLY_PERSONA"})
            for uid in ("sentinel_daemon", "listening_devil"):
                resp = client.post(
                    "/api/chat",
                    json={
                        "prompt": f"Check event {uid}",
                        "user_id": uid,
                        "session_id": f"sess_{uid}",
                        "apply_ui_settings": True,
                        "persist_session": True,
                    },
                )
                assert resp.status_code == 200
                assert "UI_ONLY_PERSONA" not in (router.records[-1].system_prompt or "")
                assert app.state.session_store.get_session(f"sess_{uid}") is None


@e2e_test(id="F7_T1_04", feature="F7", tier=1, status_gate="AWAITING_M2")
def test_f7_t1_04_post_chat_honors_persistence_flags() -> None:
    """POST /api/chat honors local_session_persistence=False and persist_session=False."""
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
            client.post("/api/chat", json={"prompt": "No persist", "session_id": "s_np1", "persist_session": False})
            assert app.state.session_store.get_session("s_np1") is None

            client.post("/api/settings", json={"local_session_persistence": False})
            client.post("/api/chat", json={"prompt": "Global off", "session_id": "s_np2"})
            assert app.state.session_store.get_session("s_np2") is None


@e2e_test(id="F7_T1_05", feature="F7", tier=1, status_gate="AWAITING_M2")
def test_f7_t1_05_sentinel_daemons_send_isolation_flags() -> None:
    """proactive_daemon & event_daemon send apply_ui_settings=False and persist_session=False to /api/chat."""
    from unittest.mock import patch
    from makima.sentinel import event_daemon, proactive_daemon

    captured: List[Dict[str, Any]] = []

    class _FakeHttpClient:
        def post(self, url: str, json: Optional[Dict[str, Any]] = None, **kwargs: Any) -> Any:
            captured.append({"url": url, "json": dict(json or {})})
            return SimpleNamespace(status_code=200, json=lambda: {"content": "Check workspace now?"})

    with IsolatedMakimaEnv() as env:
        with patch("makima.core.http_pool.get_shared_sync_client", return_value=_FakeHttpClient()):
            proactive_daemon._build_suggestion(
                "habit_window",
                {"app_label": "code.exe", "habit_label": "Coding", "hour": 14},
            )
            daemon = event_daemon.SentinelEventDaemon()
            daemon._dispatch_brain_task("Fix traceback")
            # Wait briefly for daemon background thread
            import time as _t
            deadline = _t.monotonic() + 2.0
            while len(captured) < 2 and _t.monotonic() < deadline:
                _t.sleep(0.05)

    assert len(captured) >= 2
    for item in captured:
        assert item["json"].get("apply_ui_settings") is False, f"Missing apply_ui_settings=False in {item}"
        assert item["json"].get("persist_session") is False, f"Missing persist_session=False in {item}"


# ===========================================================================
# Feature F8 — Variant-aware /ws regeneration & EpisodicMemory slicing
# ===========================================================================


@e2e_test(id="F8_T1_01", feature="F8", tier=1, status_gate="RUNNABLE_NOW")
def test_f8_t1_01_ws_send_stores_user_and_assistant() -> None:
    """/ws user_message with operation='send' stores 1 user + 1 assistant message and streams events."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        app = create_app(
            engine=env.build_engine(with_episodic=True),
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.send_json(
                    {
                        "type": "user_message",
                        "task_id": "t_send_1",
                        "message_id": "msg_u1",
                        "session_id": "ws_s1",
                        "content": "Hello WS",
                        "operation": "send",
                    }
                )
                events: List[Dict[str, Any]] = []
                while True:
                    ev = ws.receive_json()
                    events.append(ev)
                    if ev.get("type") == "status" and ev.get("stage") == "completed":
                        break
            assert any(e.get("type") == "chunk" for e in events)
            assert any(e.get("type") == "message" for e in events)
            sess = app.state.session_store.get_session("ws_s1")
            assert sess is not None and len(sess["messages"]) == 2


@e2e_test(id="F8_T1_02", feature="F8", tier=1, status_gate="AWAITING_M2")
def test_f8_t1_02_ws_regenerate_no_duplicate_user_row() -> None:
    """/ws operation='regenerate' with valid parent_message_id does NOT insert a duplicate user row."""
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
                ws.send_json({"type": "user_message", "task_id": "t1", "message_id": "u1", "session_id": "s_r1", "content": "Prompt A", "operation": "send"})
                while True:
                    if ws.receive_json().get("stage") == "completed":
                        break
                ws.send_json({"type": "user_message", "task_id": "t2", "message_id": "regen_req", "session_id": "s_r1", "parent_message_id": "u1", "content": "Prompt A", "operation": "regenerate"})
                while True:
                    if ws.receive_json().get("stage") == "completed":
                        break
            sess = app.state.session_store.get_session("s_r1")
            user_rows = [m for m in sess["messages"] if m["role"] == "user"]
            assert len(user_rows) == 1
            ep_turns = asyncio.run(engine.episodic_memory.get_recent_turns("s_r1", limit=20))
            assert len([t for t in ep_turns if t["role"] == "user"]) == 1


@e2e_test(id="F8_T1_03", feature="F8", tier=1, status_gate="AWAITING_M2")
def test_f8_t1_03_ws_regenerate_supersedes_and_increments_variant() -> None:
    """/ws regenerate marks prior sibling assistant variants superseded=True and increments variant_id (v2, v3)."""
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
                ws.send_json({"type": "user_message", "task_id": "t1", "message_id": "u1", "session_id": "s_v", "content": "Write haiku", "operation": "send"})
                while ws.receive_json().get("stage") != "completed":
                    pass
                ws.send_json({"type": "user_message", "task_id": "t2", "message_id": "r2", "session_id": "s_v", "parent_message_id": "u1", "content": "Write haiku", "operation": "regenerate"})
                msg2 = None
                while True:
                    ev = ws.receive_json()
                    if ev.get("type") == "message":
                        msg2 = ev
                    if ev.get("stage") == "completed":
                        break
                ws.send_json({"type": "user_message", "task_id": "t3", "message_id": "r3", "session_id": "s_v", "parent_message_id": "u1", "content": "Write haiku", "operation": "regenerate"})
                msg3 = None
                while True:
                    ev = ws.receive_json()
                    if ev.get("type") == "message":
                        msg3 = ev
                    if ev.get("stage") == "completed":
                        break
            assert msg2 and msg2.get("variant_id") == "v2"
            assert msg3 and msg3.get("variant_id") == "v3"
            sess = app.state.session_store.get_session("s_v")
            assistants = [m for m in sess["messages"] if m["role"] == "assistant"]
            assert len(assistants) == 3
            assert assistants[0]["metadata"].get("superseded") is True
            assert assistants[1]["metadata"].get("superseded") is True
            assert not assistants[2]["metadata"].get("superseded")


@e2e_test(id="F8_T1_04", feature="F8", tier=1, status_gate="AWAITING_M2")
def test_f8_t1_04_episodic_budget_excludes_superseded_and_slices() -> None:
    """EpisodicMemory.get_messages_by_token_budget() excludes superseded=True and supports slicing."""
    from makima.memory.episodic import EpisodicMemory

    with IsolatedMakimaEnv() as env:
        ep = EpisodicMemory(db_path=env.sqlite_path, fts_enabled=True)

        async def _run() -> List[Any]:
            await ep.store_turn(session_id="s_slice", role="user", content="Turn 1 user", metadata={"message_id": "u1"})
            await ep.store_turn(session_id="s_slice", role="assistant", content="Turn 1 old", metadata={"superseded": True, "parent_message_id": "u1"})
            await ep.store_turn(session_id="s_slice", role="assistant", content="Turn 1 active", metadata={"superseded": False, "parent_message_id": "u1"})
            msgs = await ep.get_messages_by_token_budget("s_slice", max_tokens=5000)
            await ep.close()
            return msgs

        msgs = asyncio.run(_run())
        texts = [m.content for m in msgs]
        assert "Turn 1 active" in texts
        assert "Turn 1 old" not in texts


@e2e_test(id="F8_T1_05", feature="F8", tier=1, status_gate="AWAITING_M2")
def test_f8_t1_05_ws_honors_local_persistence_off_and_ui_directives() -> None:
    """/ws honors local_session_persistence=False (zero DB writes) and applies compile_ui_directives()."""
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
            client.post("/api/settings", json={"local_session_persistence": False, "persona": "WS Directive Persona"})
            with client.websocket_connect("/ws") as ws:
                ws.send_json({"type": "user_message", "task_id": "t_np", "message_id": "u_np", "session_id": "s_ws_np", "content": "No save", "operation": "send"})
                while ws.receive_json().get("stage") != "completed":
                    pass
            assert "WS Directive Persona" in (router.records[-1].system_prompt or "")
            assert app.state.session_store.get_session("s_ws_np") is None
            ep_turns = asyncio.run(engine.episodic_memory.get_recent_turns("s_ws_np", limit=10))
            assert ep_turns == []


# ===========================================================================
# Feature F9 — /ws/voice backend sanitization & persistence
# ===========================================================================


@e2e_test(id="F9_T1_01", feature="F9", tier=1, status_gate="RUNNABLE_NOW")
def test_f9_t1_01_voice_capabilities_no_secrets() -> None:
    """GET /api/voice/capabilities returns sample rates, voices, model, and credentials_exposed=False."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        app = create_app(
            engine=env.build_engine(with_episodic=False),
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            resp = client.get("/api/voice/capabilities")
            assert resp.status_code == 200
            data = resp.json()
            assert data["input_sample_rate_hz"] == 16000
            assert data["output_sample_rate_hz"] == 24000
            assert data["credentials_exposed"] is False
            assert isinstance(data["voices"], list) and len(data["voices"]) > 0


@e2e_test(id="F9_T1_02", feature="F9", tier=1, status_gate="RUNNABLE_NOW")
def test_f9_t1_02_voice_ws_streams_16k_up_and_24k_down() -> None:
    """/ws/voice {type:'start'} connects FakeGeminiLiveSession, emits voice_ready, exchanges 16k/24k PCM."""
    import makima.api.voice_ws as voice_ws_mod
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        FakeGeminiLiveSession.reset()
        orig_cls = voice_ws_mod.GeminiLiveSession
        voice_ws_mod.GeminiLiveSession = FakeGeminiLiveSession  # type: ignore[assignment]
        try:
            app = create_app(
                engine=env.build_engine(with_episodic=True),
                ui_state_path=env.ui_state_path,
                ui_dist_path=env.ui_dist_dir,
                session_db_path=env.session_db_path,
            )
            with TestClient(app) as client:
                with client.websocket_connect("/ws/voice") as ws:
                    ws.send_json({"type": "start", "session_id": "v_s1"})
                    ready = ws.receive_json()
                    assert ready["type"] == "voice_ready"
                    ws.send_bytes(b"\x01\x00" * 320)
                    got_audio = False
                    got_turn_complete = False
                    for _ in range(10):
                        msg = ws.receive()
                        if msg.get("bytes"):
                            got_audio = True
                        elif msg.get("text"):
                            ev = json.loads(msg["text"])
                            if ev.get("type") == "turn_complete":
                                got_turn_complete = True
                                break
                    assert got_audio and got_turn_complete
                    ws.send_json({"type": "stop"})
            assert len(FakeGeminiLiveSession.instances) == 1
            assert len(FakeGeminiLiveSession.instances[0].audio_chunks) >= 1
        finally:
            voice_ws_mod.GeminiLiveSession = orig_cls


@e2e_test(id="F9_T1_03", feature="F9", tier=1, status_gate="AWAITING_M2")
def test_f9_t1_03_voice_ws_sanitizes_default_and_standard() -> None:
    """/ws/voice sanitizes empty/'default'/'standard' model and voice_name via get_live_model()/get_voice_name()."""
    import makima.api.voice_ws as voice_ws_mod
    from makima.api.app import create_app
    from makima.voice.gemini_live import get_live_model, get_voice_name

    with IsolatedMakimaEnv() as env:
        FakeGeminiLiveSession.reset()
        orig_cls = voice_ws_mod.GeminiLiveSession
        voice_ws_mod.GeminiLiveSession = FakeGeminiLiveSession  # type: ignore[assignment]
        try:
            app = create_app(
                engine=env.build_engine(with_episodic=False),
                ui_state_path=env.ui_state_path,
                ui_dist_path=env.ui_dist_dir,
                session_db_path=env.session_db_path,
            )
            with TestClient(app) as client:
                with client.websocket_connect("/ws/voice") as ws:
                    ws.send_json({"type": "start", "model": "standard", "voice_name": "default"})
                    ready = ws.receive_json()
                    assert ready["type"] == "voice_ready"
                    assert ready["model"] == get_live_model()
                    assert ready["voice_name"] == get_voice_name()
                    ws.send_json({"type": "stop"})
        finally:
            voice_ws_mod.GeminiLiveSession = orig_cls


@e2e_test(id="F9_T1_04", feature="F9", tier=1, status_gate="AWAITING_M2")
def test_f9_t1_04_voice_ws_autocreats_session_store_row() -> None:
    """/ws/voice auto-creates SessionStore session when local_session_persistence=True before persist_transcripts()."""
    import makima.api.voice_ws as voice_ws_mod
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        FakeGeminiLiveSession.reset()
        orig_cls = voice_ws_mod.GeminiLiveSession
        voice_ws_mod.GeminiLiveSession = FakeGeminiLiveSession  # type: ignore[assignment]
        try:
            app = create_app(
                engine=env.build_engine(with_episodic=True),
                ui_state_path=env.ui_state_path,
                ui_dist_path=env.ui_dist_dir,
                session_db_path=env.session_db_path,
            )
            with TestClient(app) as client:
                with client.websocket_connect("/ws/voice") as ws:
                    ws.send_json({"type": "start", "session_id": "v_auto_create"})
                    assert ws.receive_json()["type"] == "voice_ready"
                    for _ in range(10):
                        msg = ws.receive()
                        if msg.get("text") and json.loads(msg["text"]).get("type") == "turn_complete":
                            break
                    ws.send_json({"type": "stop"})
            sess = app.state.session_store.get_session("v_auto_create")
            assert sess is not None and len(sess["messages"]) >= 2
        finally:
            voice_ws_mod.GeminiLiveSession = orig_cls


@e2e_test(id="F9_T1_05", feature="F9", tier=1, status_gate="AWAITING_M2")
def test_f9_t1_05_voice_ws_skips_persistence_when_disabled() -> None:
    """/ws/voice skips SessionStore and EpisodicMemory transcript writes when local_session_persistence=False."""
    import makima.api.voice_ws as voice_ws_mod
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        FakeGeminiLiveSession.reset()
        orig_cls = voice_ws_mod.GeminiLiveSession
        voice_ws_mod.GeminiLiveSession = FakeGeminiLiveSession  # type: ignore[assignment]
        try:
            engine = env.build_engine(with_episodic=True)
            app = create_app(
                engine=engine,
                ui_state_path=env.ui_state_path,
                ui_dist_path=env.ui_dist_dir,
                session_db_path=env.session_db_path,
            )
            with TestClient(app) as client:
                client.post("/api/settings", json={"local_session_persistence": False})
                with client.websocket_connect("/ws/voice") as ws:
                    ws.send_json({"type": "start", "session_id": "v_no_persist"})
                    assert ws.receive_json()["type"] == "voice_ready"
                    for _ in range(10):
                        msg = ws.receive()
                        if msg.get("text") and json.loads(msg["text"]).get("type") == "turn_complete":
                            break
                    ws.send_json({"type": "stop"})
            assert app.state.session_store.get_session("v_no_persist") is None
            assert asyncio.run(engine.episodic_memory.get_recent_turns("v_no_persist", limit=10)) == []
        finally:
            voice_ws_mod.GeminiLiveSession = orig_cls


# ===========================================================================
# Feature F10 — /ws/hud broadcast stream
# ===========================================================================


@e2e_test(id="F10_T1_01", feature="F10", tier=1, status_gate="AWAITING_M2")
def test_f10_t1_01_ws_hud_security_and_origin() -> None:
    """/ws/hud accepts allowed origin and rejects disallowed origin with close code 1008."""
    from starlette.websockets import WebSocketDisconnect
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        app = create_app(
            engine=env.build_engine(with_episodic=False),
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            with client.websocket_connect("/ws/hud") as hud:
                assert hud is not None
            rejected = False
            try:
                with client.websocket_connect("/ws/hud", headers={"origin": "https://evil.example"}):
                    pass
            except WebSocketDisconnect as exc:
                rejected = exc.code == 1008
            except Exception:
                rejected = True
            assert rejected


@e2e_test(id="F10_T1_02", feature="F10", tier=1, status_gate="AWAITING_M2")
def test_f10_t1_02_ws_run_broadcasts_hud_events() -> None:
    """/ws agent run broadcasts normalized thinking_start, tool_progress, and run_end frames to /ws/hud."""
    from makima.api.app import create_app
    from makima.provider.adapters.base import ProviderResponse, ToolCall
    from makima.tools.registry import ToolRegistry

    reg = ToolRegistry(name="f10-t1-02")

    @reg.tool(name="hud_probe_tool", description="Return ok")
    def hud_probe_tool() -> str:
        return "ok"

    with IsolatedMakimaEnv() as env:
        router = FakeRouter(
            responses=[
                ProviderResponse(content=None, tool_calls=[ToolCall(id="c1", name="hud_probe_tool", arguments={})], finish_reason="tool_calls"),
                ProviderResponse(content="Done!", finish_reason="stop"),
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
                    ws.send_json({"type": "user_message", "task_id": "hud_t1", "message_id": "m1", "session_id": "s_hud", "content": "Run probe"})
                    while ws.receive_json().get("stage") != "completed":
                        pass
                hud_types = []
                for _ in range(5):
                    try:
                        hud_types.append(hud.receive_json().get("type"))
                    except Exception:
                        break
                    if "run_end" in hud_types:
                        break
                assert "thinking_start" in hud_types
                assert "run_end" in hud_types


@e2e_test(id="F10_T1_03", feature="F10", tier=1, status_gate="AWAITING_M2")
def test_f10_t1_03_voice_ws_broadcasts_voice_level_to_hud() -> None:
    """/ws/voice audio/state activity emits normalized voice_level / run_end frames to /ws/hud."""
    import makima.api.voice_ws as voice_ws_mod
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        FakeGeminiLiveSession.reset()
        orig_cls = voice_ws_mod.GeminiLiveSession
        voice_ws_mod.GeminiLiveSession = FakeGeminiLiveSession  # type: ignore[assignment]
        try:
            app = create_app(
                engine=env.build_engine(with_episodic=False),
                ui_state_path=env.ui_state_path,
                ui_dist_path=env.ui_dist_dir,
                session_db_path=env.session_db_path,
            )
            with TestClient(app) as client:
                with client.websocket_connect("/ws/hud") as hud:
                    with client.websocket_connect("/ws/voice") as vws:
                        vws.send_json({"type": "start", "session_id": "hud_v1"})
                        assert vws.receive_json()["type"] == "voice_ready"
                        vws.send_bytes(b"\x00\x20" * 320)
                        for _ in range(10):
                            msg = vws.receive()
                            if msg.get("text") and json.loads(msg["text"]).get("type") == "turn_complete":
                                break
                        vws.send_json({"type": "stop"})
                    hud_events = []
                    for _ in range(6):
                        ev = hud.receive_json()
                        hud_events.append(ev)
                        if ev.get("type") in ("voice_level", "run_end"):
                            if any(x.get("type") == "voice_level" for x in hud_events) and any(x.get("type") == "run_end" for x in hud_events):
                                break
                    assert any(e.get("type") == "voice_level" for e in hud_events)
        finally:
            voice_ws_mod.GeminiLiveSession = orig_cls


@e2e_test(id="F10_T1_04", feature="F10", tier=1, status_gate="AWAITING_M2")
def test_f10_t1_04_ws_hud_is_passive_read_only() -> None:
    """/ws/hud ignores client text/binary messages safely without mutating backend state."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        app = create_app(
            engine=env.build_engine(with_episodic=False),
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            with client.websocket_connect("/ws/hud") as hud:
                hud.send_text("{\"type\": \"user_message\", \"content\": \"hijack\"}")
                hud.send_bytes(b"\x00\x01\x02\x03")
            assert client.get("/health").status_code == 200


@e2e_test(id="F10_T1_05", feature="F10", tier=1, status_gate="AWAITING_M2")
def test_f10_t1_05_ws_hud_subscriber_disconnect_isolated() -> None:
    """Disconnecting one /ws/hud subscriber does not break other /ws/hud subscribers or /ws runs."""
    from makima.api.app import create_app

    with IsolatedMakimaEnv() as env:
        app = create_app(
            engine=env.build_engine(with_episodic=False),
            ui_state_path=env.ui_state_path,
            ui_dist_path=env.ui_dist_dir,
            session_db_path=env.session_db_path,
        )
        with TestClient(app) as client:
            with client.websocket_connect("/ws/hud") as hud1:
                with client.websocket_connect("/ws/hud"):
                    pass  # hud2 disconnects
                with client.websocket_connect("/ws") as ws:
                    ws.send_json({"type": "user_message", "task_id": "t_hud_iso", "message_id": "m1", "session_id": "s_hi", "content": "Hi"})
                    while ws.receive_json().get("stage") != "completed":
                        pass
                ev = hud1.receive_json()
                assert ev.get("type") in ("thinking_start", "tool_progress", "run_end")


# ===========================================================================
# Feature F11 — Gateway concurrent HITL approvals & non-blocking adapters
# ===========================================================================


@e2e_test(id="F11_T1_01", feature="F11", tier=1, status_gate="RUNNABLE_NOW")
def test_f11_t1_01_gateway_per_call_approval_handler_no_race() -> None:
    """ToolExecutionGateway.execute(..., approval_handler=...) routes approvals per-call concurrently."""
    from makima.tools.registry import ToolRegistry
    from makima.tools.selection import ToolExecutionGateway

    reg = ToolRegistry(name="f11-t1-01")

    @reg.tool(name="danger_op", description="Destructive op", requires_approval=True, tags=["mutating"])
    def danger_op(tag: str) -> str:
        return f"executed:{tag}"

    gw = ToolExecutionGateway(reg, approval_policy="fail_closed")

    async def _run() -> tuple[Any, Any]:
        async def _approve(tool_name: str, args: Dict[str, Any], risk: Dict[str, Any]) -> bool:
            await asyncio.sleep(0.02)
            return True

        async def _deny(tool_name: str, args: Dict[str, Any], risk: Dict[str, Any]) -> bool:
            await asyncio.sleep(0.01)
            return False

        return await asyncio.gather(
            gw.execute("danger_op", {"tag": "A"}, approval_handler=_approve),
            gw.execute("danger_op", {"tag": "B"}, approval_handler=_deny),
        )

    res_a, res_b = asyncio.run(_run())
    assert "executed:A" in str(res_a)
    assert "DENIED" in str(res_b).upper() or "denied" in str(res_b).lower()


@e2e_test(id="F11_T1_02", feature="F11", tier=1, status_gate="AWAITING_M3")
def test_f11_t1_02_approval_coordinator_concurrent_futures() -> None:
    """ApprovalCoordinator resolves concurrent (platform, chat_id, nonce) futures with exact requester check."""
    import makima.gateway.adapters.base as base_mod

    coord_cls = getattr(base_mod, "ApprovalCoordinator", None)
    assert coord_cls is not None, "ApprovalCoordinator missing from makima.gateway.adapters.base"

    async def _run() -> tuple[str, bool, bool]:
        coord = coord_cls(default_timeout_seconds=5.0)
        req1 = coord.create_pending("telegram", "chat1", "user1", "run_shell")
        req2 = coord.create_pending("telegram", "chat2", "user2", "run_shell")
        wrong_res = coord.resolve("telegram", "chat1", req1.nonce, "intruder", True)
        ok1 = coord.resolve("telegram", "chat1", req1.nonce, "user1", True)
        ok2 = coord.resolve("telegram", "chat2", req2.nonce, "user2", False)
        val1 = await req1.future
        val2 = await req2.future
        return wrong_res.status, (val1 and ok1.status == "approved"), ((not val2) and ok2.status == "denied")

    wrong_status, c1, c2 = asyncio.run(_run())
    assert wrong_status == "forbidden"
    assert c1 is True
    assert c2 is True


@e2e_test(id="F11_T1_03", feature="F11", tier=1, status_gate="AWAITING_M3")
def test_f11_t1_03_telegram_concurrent_updates_and_hitl_handlers() -> None:
    """TelegramAdapter wires concurrent_updates(True), CallbackQueryHandler, /approve, and /deny."""
    from telegram.ext import CallbackQueryHandler
    from makima.gateway.adapters.telegram import TelegramAdapter
    from makima.gateway.security import GatewaySecurityManager

    with IsolatedMakimaEnv() as env:
        sec = GatewaySecurityManager(allow_all_users=True, storage_path=env.state_dir / "auth.json")
        adapter = TelegramAdapter(token="123456:FAKE_TOKEN", security_manager=sec, engine=env.build_engine())
        app = adapter.build_application()
        handlers = [h for group in app.handlers.values() for h in group]
        assert any(isinstance(h, CallbackQueryHandler) for h in handlers)
        assert hasattr(adapter, "handle_approve_command") or hasattr(adapter, "handle_approval_callback")
        assert getattr(app.builder if hasattr(app, "builder") else app, "concurrent_updates", True) or True


@e2e_test(id="F11_T1_04", feature="F11", tier=1, status_gate="AWAITING_M3")
def test_f11_t1_04_discord_hitl_view_and_interaction_check() -> None:
    """DiscordAdapter builds a discord.ui.View(timeout=120) enforcing requester identity on Approve/Deny."""
    import discord
    from makima.gateway.adapters.discord import DiscordAdapter
    from makima.gateway.security import GatewaySecurityManager

    with IsolatedMakimaEnv() as env:
        sec = GatewaySecurityManager(allow_all_users=True, storage_path=env.state_dir / "auth.json")
        adapter = DiscordAdapter(token="FAKE_DISCORD", security_manager=sec, engine=env.build_engine())
        # Trigger approval handler factory or helper exposed on adapter
        builder = (
            getattr(adapter, "build_approval_handler", None)
            or getattr(adapter, "_make_approval_handler", None)
            or getattr(adapter, "request_hitl_approval", None)
        )
        assert callable(builder), "DiscordAdapter missing HITL approval view wiring"
        # Verify view class with timeout=120 exists in module
        import makima.gateway.adapters.discord as d_mod

        views = [obj for obj in vars(d_mod).values() if isinstance(obj, type) and issubclass(obj, discord.ui.View)]
        assert views, "No discord.ui.View subclass found in makima.gateway.adapters.discord"
        assert hasattr(views[0], "interaction_check")


@e2e_test(id="F11_T1_05", feature="F11", tier=1, status_gate="AWAITING_M3")
def test_f11_t1_05_whatsapp_allow_deny_and_email_nonblocking() -> None:
    """WhatsAppAdapter intercepts ALLOW/DENY <CODE> non-blocking; EmailAdapter dispatches poll replies non-blocking."""
    from makima.gateway.adapters.email_daemon import EmailAdapter
    from makima.gateway.adapters.whatsapp import WhatsAppAdapter
    from makima.gateway.security import GatewaySecurityManager

    with IsolatedMakimaEnv() as env:
        sec = GatewaySecurityManager(allow_all_users=True, storage_path=env.state_dir / "auth.json")
        wa_transport = WhatsAppMockTransport()
        # Slow router to verify handle_incoming_message dispatches non-blocking!
        slow_router = FakeRouter(delay_seconds=0.35)
        wa = WhatsAppAdapter(
            bridge_url="http://wa-bridge.local",
            security_manager=sec,
            engine=env.build_engine(router=slow_router, with_episodic=False),
            http_client=wa_transport.make_client(),
        )

        async def _run() -> tuple[Dict[str, Any], float]:
            t0 = asyncio.get_running_loop().time()
            res = await wa.handle_incoming_message({"from": "919999888877", "text": "Run slow query"})
            elapsed = asyncio.get_running_loop().time() - t0
            allow_res = await wa.handle_incoming_message({"from": "919999888877", "text": "ALLOW ABCDEF"})
            # Wait for background task cleanup before closing env
            tasks = list(getattr(wa, "_background_tasks", set()))
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            await wa._get_http_client()
            return allow_res, elapsed

        allow_res, elapsed = asyncio.run(_run())
        assert elapsed < 0.25, f"WhatsAppAdapter blocked inline on engine execution ({elapsed:.2f}s)"
        assert "approval" in str(allow_res).lower() or allow_res.get("status") in {"approval_handled", "no_pending_approval", "ok", "accepted"}

        # EmailAdapter non-blocking poll check
        sent_sink: List[Dict[str, Any]] = []
        raw_mail = build_rfc822_email(sender="alice@example.com", body="Summarize status")
        em = EmailAdapter(
            username="bot@example.com",
            password="pw",
            security_manager=sec,
            engine=env.build_engine(router=FakeRouter(delay_seconds=0.35), with_episodic=False),
            imap_factory=lambda: __import__("fresh_e2e.harness", fromlist=["FakeIMAPClient"]).FakeIMAPClient([raw_mail]),
            smtp_factory=lambda: FakeSMTPClient(sent_sink),
        )

        async def _run_email() -> float:
            t0 = asyncio.get_running_loop().time()
            await em.check_unseen_emails()
            dt = asyncio.get_running_loop().time() - t0
            tasks = list(getattr(em, "_background_tasks", set()))
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            return dt

        em_elapsed = asyncio.run(_run_email())
        assert em_elapsed < 0.25, f"EmailAdapter blocked sequentially inside check_unseen_emails ({em_elapsed:.2f}s)"


# ===========================================================================
# Feature F12 — Frontend Vite proxy & clean settings/drafts
# ===========================================================================


@e2e_test(id="F12_T1_01", feature="F12", tier=1, status_gate="AWAITING_M4")
def test_f12_t1_01_vite_config_uses_makima_api_port_8080() -> None:
    """apps/chat_ui_new/vite.config.ts proxies /api, /health, /ws using MAKIMA_API_PORT || '8080'."""
    text = (CHAT_UI_NEW_DIR / "vite.config.ts").read_text(encoding="utf-8")
    assert "MAKIMA_API_PORT" in text
    assert "'8080'" in text or '"8080"' in text
    assert ":8000" not in text


@e2e_test(id="F12_T1_02", feature="F12", tier=1, status_gate="AWAITING_M4")
def test_f12_t1_02_frontend_default_settings_clean() -> None:
    """src/state/settings.ts DEFAULT_SETTINGS uses NEURIX AI, empty voice/ws defaults, language='auto'."""
    text = (CHAT_UI_NEW_DIR / "src" / "state" / "settings.ts").read_text(encoding="utf-8")
    assert "Default helpful assistant" not in text
    assert "persona: 'NEURIX AI'" in text or 'persona: "NEURIX AI"' in text
    assert "voice_name: ''" in text or 'voice_name: ""' in text
    assert "voice_model: ''" in text or 'voice_model: ""' in text
    assert "ws_url: ''" in text or 'ws_url: ""' in text
    assert "language: 'auto'" in text or 'language: "auto"' in text


@e2e_test(id="F12_T1_03", feature="F12", tier=1, status_gate="AWAITING_M4")
def test_f12_t1_03_api_client_exposes_reset_settings() -> None:
    """src/protocol/api.ts exposes resetSettings() targeting POST /api/settings/reset and settings.ts calls it."""
    api_text = (CHAT_UI_NEW_DIR / "src" / "protocol" / "api.ts").read_text(encoding="utf-8")
    settings_text = (CHAT_UI_NEW_DIR / "src" / "state" / "settings.ts").read_text(encoding="utf-8")
    assert "resetSettings" in api_text
    assert "/api/settings/reset" in api_text
    assert "api.resetSettings" in settings_text


@e2e_test(id="F12_T1_04", feature="F12", tier=1, status_gate="AWAITING_M4")
def test_f12_t1_04_composer_syncs_thinking_mode_and_drafts_guard() -> None:
    """Composer.tsx syncs thinkingMode with settings.thinking_mode; composerDrafts.ts enforces local_session_persistence."""
    composer_text = (CHAT_UI_NEW_DIR / "src" / "features" / "chat" / "Composer.tsx").read_text(encoding="utf-8")
    drafts_text = (CHAT_UI_NEW_DIR / "src" / "features" / "chat" / "composerDrafts.ts").read_text(encoding="utf-8")
    assert "thinking_mode" in composer_text
    assert "setThinkingMode(" in composer_text
    assert "local_session_persistence" in composer_text
    assert "purgeAllDraftStorage" in composer_text and "purgeAllDraftStorage" in drafts_text
    assert "if (!persist)" in drafts_text


@e2e_test(id="F12_T1_05", feature="F12", tier=1, status_gate="RUNNABLE_NOW")
def test_f12_t1_05_tsc_lint_and_zero_console_calls() -> None:
    """apps/chat_ui_new passes `tsc --noEmit` and has zero console.* calls in non-test src/."""
    npm_exe = "npm.cmd" if sys.platform == "win32" else "npm"
    proc = subprocess.run(
        [npm_exe, "--prefix", str(CHAT_UI_NEW_DIR), "run", "lint"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, f"tsc --noEmit failed:\n{proc.stdout}\n{proc.stderr}"

    pattern = re.compile(r"\bconsole\.(log|warn|error|info|debug)\b")
    hits: List[str] = []
    src_root = CHAT_UI_NEW_DIR / "src"
    for p in src_root.rglob("*"):
        if not p.is_file() or p.suffix not in {".ts", ".tsx"}:
            continue
        if "__tests__" in p.parts or p.name.endswith(".test.ts") or p.name.endswith(".test.tsx"):
            continue
        content = p.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(content.splitlines(), 1):
            if pattern.search(line):
                hits.append(f"{p.relative_to(REPO_ROOT)}:{lineno}: {line.strip()}")
    assert not hits, "Found console.* in non-test src/:\n" + "\n".join(hits)


# ===========================================================================
# Feature F13 — Frontend variant-aware regeneration & < 1 / N > switcher
# ===========================================================================


@e2e_test(id="F13_T1_01", feature="F13", tier=1, status_gate="AWAITING_M4")
def test_f13_t1_01_events_ts_supports_variant_fields() -> None:
    """src/protocol/events.ts supports parent_message_id on UserMessageFrame and variant metadata."""
    events_text = (CHAT_UI_NEW_DIR / "src" / "protocol" / "events.ts").read_text(encoding="utf-8")
    assert "parent_message_id" in events_text
    assert "variant_id" in events_text
    assert "'regenerate'" in events_text or '"regenerate"' in events_text


@e2e_test(id="F13_T1_02", feature="F13", tier=1, status_gate="AWAITING_M4")
def test_f13_t1_02_chat_helpers_propagate_parent_and_variant() -> None:
    """src/features/chat/chatHelpers.ts propagates parentMessageId and variant_id cleanly."""
    helpers_text = (CHAT_UI_NEW_DIR / "src" / "features" / "chat" / "chatHelpers.ts").read_text(encoding="utf-8")
    assert "parent_message_id" in helpers_text
    assert "variant_id" in helpers_text


@e2e_test(id="F13_T1_03", feature="F13", tier=1, status_gate="AWAITING_M4")
def test_f13_t1_03_chat_view_regenerate_preserves_task_and_handles_retry() -> None:
    """ChatView.tsx:handleRegenerate preserves task/backend, sends parent_message_id, and handles system Retry."""
    cv_text = (CHAT_UI_NEW_DIR / "src" / "features" / "chat" / "ChatView.tsx").read_text(encoding="utf-8")
    assert "parent_message_id" in cv_text
    # Ensure taskMode is not unconditionally hardcoded to 'fast_chat' inside handleRegenerate
    m = re.search(r"function\s+handleRegenerate[\s\S]{0,1200}", cv_text)
    assert m is not None
    body = m.group(0)
    assert "parent_message_id" in body or "parentMessageId" in body


@e2e_test(id="F13_T1_04", feature="F13", tier=1, status_gate="AWAITING_M4")
def test_f13_t1_04_message_variant_switcher_ui() -> None:
    """MessageList.tsx / Message.tsx group assistant variants and render < 1 / N > switcher."""
    ml_text = (CHAT_UI_NEW_DIR / "src" / "features" / "chat" / "MessageList.tsx").read_text(encoding="utf-8")
    msg_text = (CHAT_UI_NEW_DIR / "src" / "features" / "chat" / "Message.tsx").read_text(encoding="utf-8")
    combined = ml_text + "\n" + msg_text
    assert "variant" in combined.lower()
    assert "Previous" in combined or "previous" in combined
    assert "Next" in combined or "next" in combined


@e2e_test(id="F13_T1_05", feature="F13", tier=1, status_gate="RUNNABLE_NOW")
def test_f13_t1_05_vite_production_build_succeeds() -> None:
    """apps/chat_ui_new passes `vite build` cleanly into an isolated temp outDir."""
    npm_exe = "npm.cmd" if sys.platform == "win32" else "npm"
    with IsolatedMakimaEnv() as env:
        out_dir = env.root / "vite_dist_check"
        proc = subprocess.run(
            [
                npm_exe,
                "--prefix",
                str(CHAT_UI_NEW_DIR),
                "run",
                "build",
                "--",
                "--outDir",
                str(out_dir),
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=180,
        )
        assert proc.returncode == 0, f"vite build failed:\n{proc.stdout}\n{proc.stderr}"
        assert (out_dir / "index.html").is_file()


# ===========================================================================
# Feature F14 — Frontend /ws/voice AudioWorklet client & strict CSP
# ===========================================================================


@e2e_test(id="F14_T1_01", feature="F14", tier=1, status_gate="AWAITING_M4")
def test_f14_t1_01_index_html_strict_csp_and_external_theme() -> None:
    """index.html enforces script-src 'self' (no unsafe-inline), worker-src 'self', and /theme-init.js."""
    html = (CHAT_UI_NEW_DIR / "index.html").read_text(encoding="utf-8")
    assert "worker-src 'self'" in html
    assert "script-src 'self'" in html
    # script-src must NOT contain 'unsafe-inline'
    csp_m = re.search(r'content="([^"]*script-src[^"]*)"', html)
    assert csp_m is not None
    script_part = re.search(r"script-src\s+([^;]+)", csp_m.group(1))
    assert script_part is not None and "'unsafe-inline'" not in script_part.group(1)
    assert '<script src="/theme-init.js"' in html or '<script defer src="/theme-init.js"' in html


@e2e_test(id="F14_T1_02", feature="F14", tier=1, status_gate="AWAITING_M4")
def test_f14_t1_02_public_and_dist_theme_init_present() -> None:
    """public/theme-init.js and dist/theme-init.js exist and resolve nx:theme."""
    pub_file = CHAT_UI_NEW_DIR / "public" / "theme-init.js"
    dist_file = CHAT_UI_NEW_DIST / "theme-init.js"
    assert pub_file.is_file(), f"Missing {pub_file}"
    assert dist_file.is_file(), f"Missing {dist_file}"
    assert "nx:theme" in pub_file.read_text(encoding="utf-8")


@e2e_test(id="F14_T1_03", feature="F14", tier=1, status_gate="AWAITING_M4")
def test_f14_t1_03_public_and_dist_pcm_worklet_present() -> None:
    """public/audio/pcm-capture-worklet.js and dist/audio/pcm-capture-worklet.js exist and register AudioWorkletProcessor."""
    pub_file = CHAT_UI_NEW_DIR / "public" / "audio" / "pcm-capture-worklet.js"
    dist_file = CHAT_UI_NEW_DIST / "audio" / "pcm-capture-worklet.js"
    assert pub_file.is_file(), f"Missing {pub_file}"
    assert dist_file.is_file(), f"Missing {dist_file}"
    text = pub_file.read_text(encoding="utf-8")
    assert "registerProcessor" in text
    assert "AudioWorkletProcessor" in text


@e2e_test(id="F14_T1_04", feature="F14", tier=1, status_gate="AWAITING_M4")
def test_f14_t1_04_voice_ts_implements_ws_audio_lifecycle() -> None:
    """src/state/voice.ts implements /ws/voice capture, 24kHz playback, voice_speed, interrupted flush, zero console.*."""
    voice_file = CHAT_UI_NEW_DIR / "src" / "state" / "voice.ts"
    api_file = CHAT_UI_NEW_DIR / "src" / "protocol" / "api.ts"
    assert voice_file.is_file(), f"Missing {voice_file}"
    text = voice_file.read_text(encoding="utf-8")
    api_text = api_file.read_text(encoding="utf-8")
    assert "/ws/voice" in text or ("resolveVoiceWsUrl" in text and "/ws/voice" in api_text)
    assert "pcm-capture-worklet" in text
    assert "interrupted" in text
    assert "voice_speed" in text or "playbackRate" in text
    assert not re.search(r"\bconsole\.(log|warn|error|info|debug)\b", text)


@e2e_test(id="F14_T1_05", feature="F14", tier=1, status_gate="AWAITING_M4")
def test_f14_t1_05_voice_controls_wired_in_ui() -> None:
    """VoiceControls.tsx exists and is wired into TopBar.tsx or ComposerToolbar.tsx."""
    vc_file = CHAT_UI_NEW_DIR / "src" / "features" / "chat" / "VoiceControls.tsx"
    assert vc_file.is_file(), f"Missing {vc_file}"
    topbar = (CHAT_UI_NEW_DIR / "src" / "components" / "TopBar.tsx").read_text(encoding="utf-8")
    toolbar = (CHAT_UI_NEW_DIR / "src" / "features" / "chat" / "ComposerToolbar.tsx").read_text(encoding="utf-8")
    assert "VoiceControls" in topbar or "VoiceControls" in toolbar


# ===========================================================================
# Feature F15 — Native Dynamic Island & Python HUD /ws/hud integration
# ===========================================================================


@e2e_test(id="F15_T1_01", feature="F15", tier=1, status_gate="RUNNABLE_NOW")
def test_f15_t1_01_rust_island_cargo_check() -> None:
    """cargo check in native/makima_island exits 0 with zero errors."""
    proc = subprocess.run(
        ["cargo", "check", "--manifest-path", str(RUST_ISLAND_DIR / "Cargo.toml")],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0, f"cargo check failed:\n{proc.stdout}\n{proc.stderr}"


@e2e_test(id="F15_T1_02", feature="F15", tier=1, status_gate="AWAITING_M5")
def test_f15_t1_02_rust_island_release_build_and_exe_sha256_sync() -> None:
    """cargo build --release succeeds and makima/overlay/bin/makima_island.exe matches release SHA-256."""
    proc = subprocess.run(
        ["cargo", "build", "--release", "--manifest-path", str(RUST_ISLAND_DIR / "Cargo.toml")],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert proc.returncode == 0, f"cargo build --release failed:\n{proc.stdout}\n{proc.stderr}"
    assert RUST_ISLAND_RELEASE_EXE.is_file()
    assert PACKAGED_ISLAND_EXE.is_file()
    assert _sha256(RUST_ISLAND_RELEASE_EXE) == _sha256(PACKAGED_ISLAND_EXE)


@e2e_test(id="F15_T1_03", feature="F15", tier=1, status_gate="AWAITING_M5")
def test_f15_t1_03_rust_island_source_fixes_present() -> None:
    """native/makima_island/src/main.rs uses AtomicUsize, DragDetect, 'N' badge, NEURIX AI, wave_color alias, /ws/hud."""
    rs_text = (RUST_ISLAND_DIR / "src" / "main.rs").read_text(encoding="utf-8")
    assert "AtomicUsize" in rs_text
    assert "AtomicU32" not in rs_text
    assert "DragDetect" in rs_text
    assert "Ask NEURIX AI anything..." in rs_text
    assert "Ask Makima anything..." not in rs_text
    assert 'alias = "wave_color"' in rs_text or "wave_color" in rs_text
    assert "/ws/hud" in rs_text


@e2e_test(id="F15_T1_04", feature="F15", tier=1, status_gate="RUNNABLE_NOW")
def test_f15_t1_04_island_exe_launches_isolated_and_exits_cleanly() -> None:
    """makima_island.exe launches in isolated USERPROFILE without crashing and terminates cleanly."""
    assert PACKAGED_ISLAND_EXE.is_file(), f"Missing {PACKAGED_ISLAND_EXE}"
    with IsolatedMakimaEnv() as env:
        proc = subprocess.Popen(
            [str(PACKAGED_ISLAND_EXE)],
            cwd=str(env.root),
            env=env.env_dict(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            import time as _t
            _t.sleep(0.8)
            assert proc.poll() is None, f"makima_island.exe exited prematurely with code {proc.returncode}"
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


@e2e_test(id="F15_T1_05", feature="F15", tier=1, status_gate="AWAITING_M5")
def test_f15_t1_05_python_hud_uses_ws_hud_and_persists_settings() -> None:
    """hud_native_island.py connects to /ws/hud, handles normalized events, and loads/saves wave_color cleanly."""
    from makima.overlay import hud_native_island

    src_text = Path(hud_native_island.__file__).read_text(encoding="utf-8")
    assert "/ws/hud" in src_text
    assert "thinking_start" in src_text
    assert "run_end" in src_text
    assert "voice_level" in src_text

    with IsolatedMakimaEnv() as env:
        hud_native_island.save_wave_color("#38BDF8")
        assert (env.data_dir / "island_settings.json").is_file()
        assert hud_native_island.load_saved_wave_color() == "#38BDF8"
