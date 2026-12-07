"""Tier 4 — Real-World Workload & Live Playwright Chromium E2E Scenarios (>=8 scenarios)."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List

import httpx
import websockets
from playwright.sync_api import sync_playwright

from fresh_e2e.harness import (
    PACKAGED_ISLAND_EXE,
    RUST_ISLAND_DIR,
    RUST_ISLAND_RELEASE_EXE,
    FakeDiscordMessage,
    FakeGeminiLiveSession,
    FakeRouter,
    FakeTelegramBot,
    FakeTelegramContext,
    FakeTelegramUpdate,
    IsolatedMakimaEnv,
    ManagedServers,
    WhatsAppMockTransport,
    make_fake_discord_dm_channel,
)
from fresh_e2e.run_e2e import e2e_test


def _attach_page_diagnostics(page: Any) -> Dict[str, List[Any]]:
    diag: Dict[str, List[Any]] = {
        "console_errors": [],
        "page_errors": [],
        "csp_violations": [],
        "theme_init_statuses": [],
        "worklet_statuses": [],
    }
    page.add_init_script(
        "window.__cspViolations = [];"
        "document.addEventListener('securitypolicyviolation', (e) => {"
        "  window.__cspViolations.push({directive: e.violatedDirective, blockedURI: e.blockedURI});"
        "});"
    )
    page.on(
        "console",
        lambda msg: diag["console_errors"].append(msg.text) if msg.type == "error" else None,
    )
    page.on("pageerror", lambda err: diag["page_errors"].append(str(err)))

    def _on_resp(resp: Any) -> None:
        if "theme-init.js" in resp.url:
            diag["theme_init_statuses"].append(resp.status)
        if "pcm-capture-worklet.js" in resp.url:
            diag["worklet_statuses"].append(resp.status)

    page.on("response", _on_resp)
    return diag


@e2e_test(
    id="T4_01",
    feature="F5",
    features=["F5", "F12", "F14"],
    tier=4,
    status_gate="AWAITING_M4",
    description="Live FastAPI (:8080) + Vite (:5173) Playwright Chromium boot with 0 console/page/CSP errors",
)
def test_t4_01_live_fastapi_and_vite_chromium_boot() -> None:
    """Scenario 1: Live FastAPI + Vite Playwright Chromium boot across both origins."""
    with IsolatedMakimaEnv(use_real_ui_dist=True) as env:
        with ManagedServers(env, prefer_default_ports=True, start_vite=True) as servers:
            r = httpx.post(
                f"{servers.api_url}/api/settings",
                json={"auto_listen_on_start": False, "wake_word_enabled": False},
                timeout=5.0,
            )
            assert r.status_code == 200
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"],
                )
                try:
                    for target_url in (servers.api_url, servers.vite_url):
                        context = browser.new_context(viewport={"width": 1440, "height": 900})
                        page = context.new_page()
                        diag = _attach_page_diagnostics(page)
                        page.goto(target_url, wait_until="networkidle")
                        page.locator('[role="status"][aria-label="Connection connected"]').wait_for(
                            timeout=15000
                        )
                        assert page.get_by_text("NEURIX AI").first.is_visible()
                        csp = page.evaluate("window.__cspViolations || []")
                        assert csp == [], f"CSP violations on {target_url}: {csp}"
                        assert diag["console_errors"] == [], (
                            f"Console errors on {target_url}: {diag['console_errors']}"
                        )
                        assert diag["page_errors"] == [], (
                            f"Page errors on {target_url}: {diag['page_errors']}"
                        )
                        assert 200 in diag["theme_init_statuses"], (
                            f"/theme-init.js did not return 200 on {target_url}: {diag['theme_init_statuses']}"
                        )
                        context.close()
                finally:
                    browser.close()


@e2e_test(
    id="T4_02",
    feature="F6",
    features=["F6", "F12"],
    tier=4,
    status_gate="AWAITING_M4",
    description="Settings -> Advanced -> Reset to Defaults -> empty ws_url/voice_*, WS test, Thinking sync & draft purge",
)
def test_t4_02_settings_reset_ws_test_thinking_sync_and_persistence() -> None:
    """Scenario 2: Full Settings reset, WS test, Thinking: auto sync, and persistence draft purge."""
    with IsolatedMakimaEnv(use_real_ui_dist=True) as env:
        with ManagedServers(env, prefer_default_ports=True, start_vite=True) as servers:
            # Seed dirty settings on backend
            r = httpx.post(
                f"{servers.api_url}/api/settings",
                json={
                    "persona": "DirtyPersona",
                    "ws_url": "ws://127.0.0.1:8000/ws",
                    "voice_name": "default",
                    "voice_model": "standard",
                    "thinking_mode": "on",
                    "language": "hi",
                },
                timeout=10.0,
            )
            assert r.status_code == 200

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    context = browser.new_context(viewport={"width": 1440, "height": 900})
                    page = context.new_page()
                    diag = _attach_page_diagnostics(page)
                    page.goto(servers.vite_url, wait_until="networkidle")
                    page.evaluate("localStorage.setItem('nx:draft:t4_stale', 'stale draft text');")

                    # Settings -> Advanced -> Reset to Defaults -> Confirm Reset
                    page.get_by_role("button", name="Settings").click()
                    page.get_by_role("tab", name="Advanced").click()
                    page.get_by_role("button", name="Reset to Defaults").click()
                    page.get_by_role("button", name="Confirm Reset").click()
                    page.wait_for_timeout(400)

                    # Verify Advanced ws_url cleared and WS Test reports empty/default safely
                    ws_input = page.get_by_label("Custom WebSocket URL (max 512 chars)")
                    assert ws_input.input_value() == ""
                    page.get_by_role("button", name="Test").click()
                    assert page.locator('[role="status"]').filter(
                        has_text=re.compile(r"empty|origin", re.I)
                    ).first.is_visible()

                    # Verify Voice tab cleared voice_name and voice_model
                    page.get_by_role("tab", name="Voice").click()
                    assert page.get_by_label("Voice Name (max 64 chars)").input_value() == ""
                    assert page.get_by_label("Voice Model (max 128 chars)").input_value() == ""

                    # Verify General tab restored persona == NEURIX AI & toggle Local Session Persistence off
                    page.get_by_role("tab", name="General").click()
                    assert page.get_by_label("Assistant Persona").input_value() == "NEURIX AI"
                    sw = page.locator("label", has_text="Local Session Persistence").get_by_role("switch")
                    assert sw.get_attribute("aria-checked") == "true"
                    sw.click()
                    page.wait_for_timeout(300)
                    assert (
                        page.evaluate("Object.keys(localStorage).filter(k => k.startsWith('nx:draft:'))")
                        == []
                    )

                    # Re-enable persistence & check Chat composer Thinking: auto sync
                    sw.click()
                    page.wait_for_timeout(300)
                    page.locator('nav[aria-label="Primary"] button[aria-label="Chat"]').click()
                    assert page.get_by_role("button", name=re.compile(r"Thinking:\s*auto", re.I)).is_visible()
                    assert page.evaluate("window.__cspViolations || []") == []
                    assert diag["page_errors"] == []
                    context.close()
                finally:
                    browser.close()


@e2e_test(
    id="T4_03",
    feature="F8",
    features=["F8", "F13"],
    tier=4,
    status_gate="AWAITING_M4",
    description="Chat turn + Regenerate -> 1 user bubble, < 1 / 2 > switcher surviving reload + SQLite check",
)
def test_t4_03_chat_regenerate_variant_switcher_survives_reload() -> None:
    """Scenario 3: Send message, regenerate, toggle < 1 / 2 >, reload browser, and verify SQLite."""
    with IsolatedMakimaEnv(use_real_ui_dist=True) as env:
        with ManagedServers(env, prefer_default_ports=True, start_vite=True) as servers:
            r = httpx.post(
                f"{servers.api_url}/api/settings",
                json={"auto_listen_on_start": False, "wake_word_enabled": False},
                timeout=5.0,
            )
            assert r.status_code == 200
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    context = browser.new_context(viewport={"width": 1440, "height": 900})
                    page = context.new_page()
                    diag = _attach_page_diagnostics(page)
                    page.goto(servers.vite_url, wait_until="networkidle")
                    page.locator('[role="status"][aria-label="Connection connected"]').wait_for(
                        timeout=15000
                    )

                    prompt_text = "Explain variant persistence"
                    page.locator("textarea#chat-composer").fill(prompt_text)
                    page.get_by_role("button", name="Send").click()

                    log = page.locator('[role="log"][aria-label="Conversation messages"]')
                    log.get_by_text("Reply v1:").wait_for(timeout=15000)

                    page.locator('button[aria-label="Regenerate response"]').first.click()
                    log.get_by_text("Reply v2:").wait_for(timeout=15000)
                    log.locator("text=/^2\\s*\\/\\s*2$/").wait_for(timeout=10000)

                    # Switch back to v1 and forward to v2
                    page.locator('button[aria-label="Previous variant"]').first.click()
                    log.get_by_text("Reply v1:").wait_for(timeout=5000)
                    log.locator("text=/^1\\s*\\/\\s*2$/").wait_for(timeout=5000)

                    page.locator('button[aria-label="Next variant"]').first.click()
                    log.get_by_text("Reply v2:").wait_for(timeout=5000)

                    assert log.locator("p", has_text=prompt_text).count() == 1

                    # Reload browser and re-open thread from sidebar
                    page.reload(wait_until="networkidle")
                    page.locator('[role="status"][aria-label="Connection connected"]').wait_for(
                        timeout=15000
                    )
                    sidebar_btn = page.locator(
                        'aside[aria-label="Conversations"] button',
                        has_text="Explain variant persistence",
                    ).first
                    sidebar_btn.wait_for(timeout=10000)
                    sidebar_btn.click()

                    log.locator("text=/^2\\s*\\/\\s*2$/").wait_for(timeout=10000)
                    assert log.locator("p", has_text=prompt_text).count() == 1
                    assert diag["page_errors"] == []
                    context.close()
                finally:
                    browser.close()

        # Verify SQLite SessionStore state directly
        conn = sqlite3.connect(str(env.session_db_path))
        try:
            rows = conn.execute(
                "SELECT role, content, parent_message_id, variant_id, metadata FROM messages ORDER BY rowid"
            ).fetchall()
            user_rows = [r for r in rows if r[0] == "user"]
            asst_rows = [r for r in rows if r[0] == "assistant"]
            assert len(user_rows) == 1, f"Expected 1 user row, got {len(user_rows)}"
            assert len(asst_rows) == 2, f"Expected 2 assistant variants, got {len(asst_rows)}"
            metas = [json.loads(r[4] or "{}") for r in asst_rows]
            assert metas[0].get("superseded") is True
            assert not metas[1].get("superseded")
        finally:
            conn.close()


@e2e_test(
    id="T4_04",
    feature="F9",
    features=["F9", "F14"],
    tier=4,
    status_gate="AWAITING_M4",
    description="Browser /ws/voice AudioWorklet -> {type:'start', session_id} -> voice_ready -> 16 kHz PCM16 streaming",
)
def test_t4_04_browser_voice_audioworklet_streaming() -> None:
    """Scenario 4: Live Chromium fake-media AudioWorklet capture + /ws/voice PCM16 streaming."""
    with IsolatedMakimaEnv(use_real_ui_dist=True) as env:
        with ManagedServers(env, prefer_default_ports=True, start_vite=True) as servers:
            r = httpx.post(
                f"{servers.api_url}/api/settings",
                json={"auto_listen_on_start": False, "wake_word_enabled": False},
                timeout=5.0,
            )
            assert r.status_code == 200
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=[
                        "--use-fake-ui-for-media-stream",
                        "--use-fake-device-for-media-stream",
                    ],
                )
                try:
                    context = browser.new_context(
                        viewport={"width": 1440, "height": 900},
                        permissions=["microphone"],
                    )
                    page = context.new_page()
                    diag = _attach_page_diagnostics(page)

                    ws_records: Dict[str, List[Any]] = {"sent": [], "received": []}

                    def _on_ws(ws: Any) -> None:
                        if "/ws/voice" in ws.url:
                            ws.on("framesent", lambda payload: ws_records["sent"].append(payload))
                            ws.on("framereceived", lambda payload: ws_records["received"].append(payload))

                    page.on("websocket", _on_ws)

                    page.goto(servers.vite_url, wait_until="networkidle")
                    page.locator('[role="status"][aria-label="Connection connected"]').wait_for(
                        timeout=15000
                    )

                    # Create an active session so start frame includes session_id
                    page.get_by_role("button", name="New chat").first.click()
                    page.wait_for_timeout(300)

                    start_btn = page.locator('button[aria-label="Start live voice"]').first
                    start_btn.wait_for(timeout=10000)
                    with page.expect_websocket(lambda ws: "/ws/voice" in ws.url, timeout=15000):
                        start_btn.click()

                    # Allow AudioWorklet module load + PCM16 frames to flow
                    page.wait_for_timeout(1500)

                    wl_resp = httpx.get(f"{servers.vite_url}/audio/pcm-capture-worklet.js", timeout=5.0)
                    assert wl_resp.status_code == 200, (
                        f"pcm-capture-worklet.js failed to load: {wl_resp.status_code}"
                    )
                    assert page.evaluate("window.__cspViolations || []") == []
                    assert diag["page_errors"] == []

                    text_sent = [f for f in ws_records["sent"] if isinstance(f, str)]
                    binary_sent = [f for f in ws_records["sent"] if isinstance(f, (bytes, bytearray))]
                    start_frames = [json.loads(f) for f in text_sent if '"start"' in f]
                    assert start_frames, f"Expected {{type:'start'}} frame, sent={text_sent}"
                    assert start_frames[0].get("session_id"), f"Expected session_id in start frame: {start_frames[0]}"
                    assert start_frames[0].get("model") not in ("default", "standard", "")
                    assert start_frames[0].get("voice_name") not in ("default", "standard", "")
                    assert len(binary_sent) >= 1, "Expected >=1 binary 16 kHz PCM16 frame from AudioWorklet"
                    assert all(len(b) > 0 and len(b) % 2 == 0 for b in binary_sent)

                    text_recv = [f for f in ws_records["received"] if isinstance(f, str)]
                    assert any('"voice_ready"' in f for f in text_recv), f"Missing voice_ready in {text_recv}"

                    stop_btn = page.locator('button[aria-label="Stop live voice"]').first
                    if stop_btn.count() > 0:
                        stop_btn.click()
                        page.wait_for_timeout(300)
                    context.close()
                finally:
                    browser.close()


@e2e_test(
    id="T4_05",
    feature="F7",
    features=["F2", "F3", "F7"],
    tier=4,
    status_gate="AWAITING_M2",
    description="/api/chat UI directives + Sentinel concurrent isolation without polluting SessionStore",
)
def test_t4_05_api_chat_ui_directives_and_sentinel_isolation() -> None:
    """Scenario 5: Live /api/chat UI directives + concurrent Sentinel requests stay isolated."""
    with IsolatedMakimaEnv(use_real_ui_dist=False) as env:
        with ManagedServers(env, prefer_default_ports=False, start_vite=False) as servers:

            async def _run() -> None:
                async with httpx.AsyncClient(base_url=servers.api_url, timeout=15.0) as client:
                    r_set = await client.post(
                        "/api/settings",
                        json={
                            "persona": "KestrelOps",
                            "language": "en",
                            "response_density": "compact",
                            "system_prompt": "Always sign Kestrel.",
                            "local_session_persistence": True,
                        },
                    )
                    assert r_set.status_code == 200

                    user_req = client.post(
                        "/api/chat",
                        json={
                            "prompt": "User production status check",
                            "session_id": "t4_user_sess",
                            "apply_ui_settings": True,
                            "persist_session": True,
                        },
                    )
                    sentinel_1 = client.post(
                        "/api/chat",
                        json={
                            "prompt": "Proactive sentinel probe",
                            "user_id": "sentinel_daemon",
                            "session_id": "t4_user_sess",
                            "apply_ui_settings": True,
                            "persist_session": True,
                        },
                    )
                    sentinel_2 = client.post(
                        "/api/chat",
                        json={
                            "prompt": "Listening devil probe",
                            "user_id": "listening_devil",
                            "session_id": "t4_sentinel_other",
                            "apply_ui_settings": True,
                            "persist_session": True,
                        },
                    )
                    r_u, r_s1, r_s2 = await asyncio.gather(user_req, sentinel_1, sentinel_2)
                    assert r_u.status_code == 200
                    assert r_s1.status_code == 200
                    assert r_s2.status_code == 200

                    sess_u = (await client.get("/api/sessions/t4_user_sess")).json()
                    contents = "\n".join(m["content"] for m in sess_u["messages"])
                    assert "User production status check" in contents
                    assert "Proactive sentinel probe" not in contents

                    r_other = await client.get("/api/sessions/t4_sentinel_other")
                    assert r_other.status_code == 404

            asyncio.run(_run())


@e2e_test(
    id="T4_06",
    feature="F11",
    features=["F1", "F4", "F11"],
    tier=4,
    status_gate="AWAITING_M3",
    description="Gateway concurrent multi-chat HITL approval + rejection + timeout + flush_session_persistence()",
)
def test_t4_06_gateway_concurrent_hitl_approve_deny_timeout() -> None:
    """Scenario 6: Concurrent Telegram/Discord/WhatsApp HITL approvals (approve + deny + timeout)."""
    from makima.gateway.adapters.discord import DiscordAdapter
    from makima.gateway.adapters.telegram import TelegramAdapter
    from makima.gateway.adapters.whatsapp import WhatsAppAdapter
    from makima.gateway.security import GatewaySecurityManager
    from makima.provider.adapters.base import ProviderResponse, ToolCall
    from makima.tools.registry import CapabilityToolRegistry, ToolRegistry

    reg = ToolRegistry(name="t4-06")
    executed: List[str] = []

    @reg.tool(name="deploy_change", description="Deploy change", requires_approval=True, tags=["mutating"])
    def deploy_change(target: str) -> str:
        executed.append(target)
        return f"deployed:{target}"

    with IsolatedMakimaEnv() as env:
        sec = GatewaySecurityManager(allow_all_users=True, storage_path=env.state_dir / "auth.json")
        router = FakeRouter(
            responses=[
                ProviderResponse(
                    content=None,
                    tool_calls=[ToolCall(id="c1", name="deploy_change", arguments={"target": "chatA"})],
                    finish_reason="tool_calls",
                ),
                ProviderResponse(
                    content=None,
                    tool_calls=[ToolCall(id="c2", name="deploy_change", arguments={"target": "chatB"})],
                    finish_reason="tool_calls",
                ),
                ProviderResponse(
                    content=None,
                    tool_calls=[ToolCall(id="c3", name="deploy_change", arguments={"target": "chatC"})],
                    finish_reason="tool_calls",
                ),
                ProviderResponse(content="Done A", reasoning_content="COT_A", finish_reason="stop"),
                ProviderResponse(content="Denied B", reasoning_content="COT_B", finish_reason="stop"),
                ProviderResponse(content="Timed out C", reasoning_content="COT_C", finish_reason="stop"),
            ]
        )
        engine = env.build_engine(router=router, with_episodic=True)
        cap_reg = CapabilityToolRegistry(reg, profile="chat")

        tg = TelegramAdapter(token="123:FAKE", security_manager=sec, engine=engine)
        tg._tool_registry = cap_reg
        dc = DiscordAdapter(token="DC:FAKE", security_manager=sec, engine=engine)
        dc._tool_registry = cap_reg
        wa_mock = WhatsAppMockTransport()
        wa = WhatsAppAdapter(
            bridge_url="http://127.0.0.1:3099",
            api_key="wa-secret",
            security_manager=sec,
            engine=engine,
            http_client=wa_mock.make_client(),
        )
        wa._tool_registry = cap_reg

        # Use a short timeout on WA coordinator so timeout case completes quickly in E2E
        wa_coord = getattr(wa, "_approval_coordinator", None) or getattr(wa, "approval_coordinator", None)
        assert wa_coord is not None, "WhatsAppAdapter must expose ApprovalCoordinator"
        wa.approval_timeout_seconds = 0.25
        wa_coord.default_timeout_seconds = 0.25

        bot = FakeTelegramBot()
        tg_upd = FakeTelegramUpdate(user_id=101, chat_id=1001, text="Deploy A")
        tg_ctx = FakeTelegramContext(bot=bot)
        dc_msg = FakeDiscordMessage(author_id=202, content="Deploy B", channel=make_fake_discord_dm_channel(2002))

        async def _run() -> None:
            t_a = asyncio.create_task(tg.handle_text_message(tg_upd, tg_ctx))
            t_b = asyncio.create_task(dc.handle_message(dc_msg))
            t_c = asyncio.create_task(
                wa.handle_incoming_message(
                    {"sender": "303@s.whatsapp.net", "chat_id": "3003@s.whatsapp.net", "text": "Deploy C", "is_group": False}
                )
            )
            await asyncio.sleep(0.08)

            tg_coord = getattr(tg, "_approval_coordinator", None) or getattr(tg, "approval_coordinator", None)
            dc_coord = getattr(dc, "_approval_coordinator", None) or getattr(dc, "approval_coordinator", None)
            assert tg_coord is not None and dc_coord is not None

            for (plat, cid, nonce) in list(getattr(tg_coord, "_pending", {}).keys()):
                tg_coord.resolve(plat, cid, nonce, "101", True)
            for (plat, cid, nonce) in list(getattr(dc_coord, "_pending", {}).keys()):
                dc_coord.resolve(plat, cid, nonce, "202", False)

            await asyncio.wait_for(asyncio.gather(t_a, t_b, t_c), timeout=5.0)
            await asyncio.sleep(0.35)
            await engine.flush_session_persistence("gateway:telegram:101")
            await engine.flush_session_persistence("gateway:discord:202")
            await engine.episodic_memory.close()

        asyncio.run(_run())
        assert "chatA" in executed
        assert "chatB" not in executed
        assert "chatC" not in executed
        for r in router.records:
            assert r.enable_thinking is False


@e2e_test(
    id="T4_07",
    feature="F10",
    features=["F10", "F15"],
    tier=4,
    status_gate="AWAITING_M5",
    description="/ws run triggering /ws/hud broadcast consumed by HUD + Rust makima_island launch probe",
)
def test_t4_07_ws_hud_broadcast_and_native_island_probe() -> None:
    """Scenario 7: Live /ws run emits /ws/hud frames; Python HUD parses them & makima_island.exe launches cleanly."""
    from makima.overlay import hud_native_island

    with IsolatedMakimaEnv(use_real_ui_dist=False) as env:
        with ManagedServers(env, prefer_default_ports=False, start_vite=False) as servers:
            ws_base = servers.api_url.replace("http://", "ws://")

            async def _probe_hud() -> List[Dict[str, Any]]:
                received: List[Dict[str, Any]] = []
                async with websockets.connect(f"{ws_base}/ws/hud", origin=servers.api_url) as hud:
                    async with websockets.connect(f"{ws_base}/ws", origin=servers.api_url) as ws:
                        await ws.send(
                            json.dumps(
                                {
                                    "type": "user_message",
                                    "task_id": "t4_hud_1",
                                    "message_id": "m_hud_1",
                                    "session_id": "s_hud_1",
                                    "content": "HUD lifecycle probe",
                                }
                            )
                        )
                        while True:
                            frame = json.loads(await asyncio.wait_for(ws.recv(), timeout=10.0))
                            if frame.get("type") == "status" and frame.get("stage") in ("completed", "error", "cancelled"):
                                break
                    for _ in range(5):
                        try:
                            raw = await asyncio.wait_for(hud.recv(), timeout=1.0)
                            received.append(json.loads(raw))
                        except asyncio.TimeoutError:
                            break
                return received

            events = asyncio.run(_probe_hud())
            ev_types = [e.get("type") for e in events]
            assert "thinking_start" in ev_types, f"Expected thinking_start in {events}"
            assert "run_end" in ev_types, f"Expected run_end in {events}"

        # Verify Python HUD wave_color persistence in isolated SETTINGS_FILE
        hud_native_island.save_wave_color("#38BDF8")
        assert hud_native_island.load_saved_wave_color() == "#38BDF8"

        # Verify native Rust makima_island.exe launches cleanly in isolated USERPROFILE and exits cleanly
        exe = PACKAGED_ISLAND_EXE if PACKAGED_ISLAND_EXE.is_file() else RUST_ISLAND_RELEASE_EXE
        if not exe.is_file():
            subprocess.run(["cargo", "build", "--release"], cwd=str(RUST_ISLAND_DIR), check=True)
            exe = RUST_ISLAND_RELEASE_EXE
        proc = subprocess.Popen(
            [str(exe)],
            env=env.env_dict(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            time.sleep(0.5)
            assert proc.poll() is None, f"makima_island.exe exited prematurely: {proc.returncode}"
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


@e2e_test(
    id="T4_08",
    feature="F12",
    features=["F2", "F7", "F8", "F9", "F12"],
    tier=4,
    status_gate="AWAITING_M4",
    description="local_session_persistence=false end-to-end privacy audit across UI drafts, /ws, /api/chat, /ws/voice",
)
def test_t4_08_local_session_persistence_off_privacy_audit() -> None:
    """Scenario 8: Privacy audit ensuring zero browser drafts & zero SQLite writes when persistence is OFF."""
    with IsolatedMakimaEnv(use_real_ui_dist=True) as env:
        with ManagedServers(env, prefer_default_ports=True, start_vite=True) as servers:
            r = httpx.post(
                f"{servers.api_url}/api/settings",
                json={"auto_listen_on_start": False, "wake_word_enabled": False},
                timeout=5.0,
            )
            assert r.status_code == 200
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    context = browser.new_context(viewport={"width": 1440, "height": 900})
                    page = context.new_page()
                    diag = _attach_page_diagnostics(page)
                    page.goto(servers.vite_url, wait_until="networkidle")
                    page.locator('[role="status"][aria-label="Connection connected"]').wait_for(
                        timeout=15000
                    )
                    page.evaluate("localStorage.setItem('nx:draft:preexisting', 'do not keep');")

                    # Turn OFF Local Session Persistence in UI
                    page.get_by_role("button", name="Settings").click()
                    sw = page.locator("label", has_text="Local Session Persistence").get_by_role("switch")
                    if sw.get_attribute("aria-checked") == "true":
                        sw.click()
                    page.wait_for_timeout(400)
                    assert (
                        page.evaluate("Object.keys(localStorage).filter(k => k.startsWith('nx:draft:'))")
                        == []
                    )

                    # Type draft & send message via UI /ws
                    page.locator('nav[aria-label="Primary"] button[aria-label="Chat"]').click()
                    page.locator("textarea#chat-composer").fill("Private ephemeral WS message")
                    assert (
                        page.evaluate("Object.keys(localStorage).filter(k => k.startsWith('nx:draft:'))")
                        == []
                    )
                    page.get_by_role("button", name="Send").click()
                    page.locator('[role="log"][aria-label="Conversation messages"]').get_by_text(
                        "Reply v1:"
                    ).wait_for(timeout=15000)
                    assert diag["page_errors"] == []
                    context.close()
                finally:
                    browser.close()

            # Also verify REST /api/chat & /ws/voice skip persistence while setting is OFF
            r_chat = httpx.post(
                f"{servers.api_url}/api/chat",
                json={"prompt": "Private REST message", "session_id": "t4_priv_rest", "persist_session": True},
                timeout=15.0,
            )
            assert r_chat.status_code == 200

            ws_base = servers.api_url.replace("http://", "ws://")

            async def _voice_priv() -> None:
                async with websockets.connect(f"{ws_base}/ws/voice", origin=servers.api_url) as vws:
                    await vws.send(json.dumps({"type": "start", "session_id": "t4_priv_voice"}))
                    ready = json.loads(await asyncio.wait_for(vws.recv(), timeout=5.0))
                    assert ready["type"] == "voice_ready"
                    for _ in range(10):
                        msg = await asyncio.wait_for(vws.recv(), timeout=5.0)
                        if isinstance(msg, str) and json.loads(msg).get("type") == "turn_complete":
                            break
                    await vws.send(json.dumps({"type": "stop"}))

            asyncio.run(_voice_priv())

        # Assert zero user/assistant messages persisted in SessionStore or EpisodicMemory
        conn_s = sqlite3.connect(str(env.session_db_path))
        try:
            msg_count = conn_s.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            assert msg_count == 0, f"Expected 0 persisted SessionStore messages, found {msg_count}"
        finally:
            conn_s.close()

        if env.sqlite_path.exists():
            conn_e = sqlite3.connect(str(env.sqlite_path))
            try:
                tables = {
                    r[0]
                    for r in conn_e.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "turns" in tables:
                    ep_count = conn_e.execute("SELECT COUNT(*) FROM turns").fetchone()[0]
                    assert ep_count == 0, f"Expected 0 persisted EpisodicMemory turns, found {ep_count}"
            finally:
                conn_e.close()
