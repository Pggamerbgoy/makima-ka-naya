"""Consolidated offline tests for FastAPI/WebSocket API, CLI, security tokens, and plugins.

Replaces:
  - tests/verify_api.py
  - tests/verify_cli.py
  - tests/test_plugin_api_contract.py
  - tests/test_plugin_claude_import.py
  - tests/test_plugin_discovery.py
  - tests/test_plugin_openapi.py
  - tests/test_ws_security_token.py
  - tests/test_runtime_wiring.py
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from rich.console import Console
from starlette.websockets import WebSocketDisconnect

import makima
from makima.api import create_app
from makima.cli import cli_main
from makima.cli.main import build_parser
from makima.core.engine import EngineResult, HermesAgentEngine
from makima.plugins import PluginManager
from makima.plugins.discovery import discover_plugin_or_api
from makima.plugins.importer import import_claude_desktop_config
from makima.plugins.manifest import PluginManifest
from makima.plugins.openapi_client import OpenAPIClient
from makima.provider.adapters.base import Message, ProviderResponse, ToolCall
from makima.provider.router import ParetoRouter
from makima.tools.registry import CapabilityToolRegistry, ToolRegistry


# ---------------------------------------------------------------------------
# Deterministic Mock Helpers
# ---------------------------------------------------------------------------


class MockEngineRouter(ParetoRouter):
    def __init__(self, responses: Optional[List[ProviderResponse]] = None):
        super().__init__()
        self.queued_responses = list(responses or [])
        self.call_count = 0

    async def execute_with_fallback(
        self,
        task: str,
        messages: List[Message],
        system_prompt: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        enable_thinking: Optional[bool] = None,
        **kwargs: Any,
    ) -> ProviderResponse:
        self.call_count += 1
        if self.queued_responses:
            return self.queued_responses.pop(0)
        last_user = next((m.content for m in reversed(messages) if m.role == "user"), "Hello")
        return ProviderResponse(
            content=f"Echo response to: {last_user}",
            model="mock-hermes-v2",
            tool_calls=[],
            finish_reason="stop",
            usage={"prompt_tokens": 10, "completion_tokens": 8, "total_tokens": 18},
        )


def _make_api_app(tmp_path: Path, mock_responses: Optional[List[ProviderResponse]] = None):
    engine = HermesAgentEngine(router=MockEngineRouter(mock_responses), enable_implicit_learning=False)
    pm = PluginManager(tmp_path / "plugins")
    return create_app(
        engine=engine,
        plugin_manager=pm,
        ui_state_path=tmp_path / "ui_state.json",
        session_db_path=tmp_path / "sessions.sqlite3",
    )


class MockCliEngine:
    def __init__(self, response_text: str = "Mock answer from Makima Hermes engine."):
        self.response_text = response_text
        self.recorded_prompts: List[str] = []
        self.call_count = 0

    async def run(
        self,
        prompt: Optional[str] = None,
        messages: Optional[List[Message]] = None,
        tools: Optional[Any] = None,
        task: Optional[str] = None,
        on_turn_end: Optional[Any] = None,
        **kwargs: Any,
    ) -> EngineResult:
        self.call_count += 1
        if prompt:
            self.recorded_prompts.append(prompt)
        if on_turn_end:
            on_turn_end(
                1,
                ProviderResponse(
                    content="Checking status...",
                    tool_calls=[ToolCall(id="call_mock_1", name="execute_command", arguments={"command": "echo test"})],
                ),
            )
        out_messages: List[Message] = list(messages or [])
        if prompt:
            out_messages.append(Message(role="user", content=prompt))
        out_messages.append(Message(role="assistant", content=self.response_text))
        return EngineResult(
            content=self.response_text,
            messages=out_messages,
            turn_count=1,
            tool_calls_executed=1,
            completed=True,
            model_used="mock-hermes-flash",
            latency_ms=35.5,
        )


class MockGatewayDaemon:
    def __init__(self):
        self.adapters = {"telegram": MagicMock(), "discord": MagicMock()}

        class MockSecurity:
            pairing_code_enabled = True
            allow_all_users = False

        self.security = MockSecurity()
        self.run_called = False

    async def run_forever(self) -> None:
        self.run_called = True


# ---------------------------------------------------------------------------
# 1. FastAPI REST & WebSocket Streaming Tests (verify_api, test_ws_security_token)
# ---------------------------------------------------------------------------


def test_api_rest_health_status_tools_and_chat(tmp_path: Path) -> None:
    app = _make_api_app(
        tmp_path,
        [
            ProviderResponse(
                content="Hello! I am Makima, your desktop assistant.",
                model="mock-hermes-v2",
                tool_calls=[],
                finish_reason="stop",
                usage={"total_tokens": 15},
            )
        ],
    )
    client = TestClient(app)

    # /health
    r_health = client.get("/health")
    assert r_health.status_code == 200
    health_data = r_health.json()
    assert health_data["status"] == "ok" and health_data["version"] == makima.__version__
    assert isinstance(health_data["uptime"], (int, float)) and health_data["uptime"] >= 0.0

    # /api/status
    r_status = client.get("/api/status")
    assert r_status.status_code == 200
    st = r_status.json()
    assert st["status"] == "operational" and "providers" in st
    for key in ("cpu_percent", "ram_percent", "ram_used_gb", "ram_total_gb", "disk_percent"):
        assert key in st["system"]

    # /api/tools
    r_tools = client.get("/api/tools")
    assert r_tools.status_code == 200
    t_data = r_tools.json()
    assert t_data["count"] == len(t_data["tools"]) and t_data["count"] > 0
    tool_names = {t["function"]["name"] for t in t_data["tools"]}
    assert {"list_processes", "get_system_stats", "list_open_windows", "launch_application"}.issubset(tool_names)

    # /api/chat validation + happy path
    assert client.post("/api/chat", json={}).status_code == 400
    r_chat = client.post("/api/chat", json={"prompt": "Introduce yourself.", "task": "fast_chat", "temperature": 0.5})
    assert r_chat.status_code == 200
    chat_data = r_chat.json()
    assert chat_data["content"] == "Hello! I am Makima, your desktop assistant."
    assert chat_data["completed"] is True and chat_data["turn_count"] == 1
    assert chat_data["model_used"] == "mock-hermes-v2" and len(chat_data["messages"]) >= 2


def test_websocket_ping_errors_streaming_and_token_enforcement(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    app = _make_api_app(
        tmp_path,
        [
            ProviderResponse(
                content="",
                model="mock-hermes-v2",
                tool_calls=[ToolCall(id="call_sys_1", name="get_system_stats", arguments={})],
                finish_reason="tool_calls",
            ),
            ProviderResponse(
                content="Your system is running smoothly with ample memory headroom.",
                model="mock-hermes-v2",
                tool_calls=[],
                finish_reason="stop",
            ),
        ],
    )
    client = TestClient(app)

    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "ping"})
        pong = ws.receive_json()
        assert pong["type"] == "pong" and "timestamp" in pong

        ws.send_json({"type": "user_message", "content": ""})
        err_empty = ws.receive_json()
        assert err_empty["type"] == "error" and "cannot be empty" in err_empty["message"]

        ws.send_json({"type": "unknown_action_xyz"})
        err_unknown = ws.receive_json()
        assert err_unknown["type"] == "error" and "Unsupported message type" in err_unknown["message"]

        ws.send_json({"type": "user_message", "content": "Check my computer performance.", "task": "fast_chat"})
        events: List[Dict[str, Any]] = []
        while True:
            ev = ws.receive_json()
            events.append(ev)
            if ev.get("type") == "status" and ev.get("stage") == "completed":
                break
            if ev.get("type") == "error":
                raise AssertionError(f"Unexpected WS error: {ev}")

        event_types = [e.get("type") for e in events]
        stages = [e.get("stage") for e in events if e.get("type") == "status"]
        assert "planning" in stages and "completed" in stages
        assert {"tool_call", "tool_result", "message"}.issubset(set(event_types))
        tc_ev = next(e for e in events if e["type"] == "tool_call")
        tr_ev = next(e for e in events if e["type"] == "tool_result")
        msg_ev = next(e for e in events if e["type"] == "message")
        assert tc_ev["name"] == "get_system_stats" and "cpu" in tr_ev["result"]
        assert "running smoothly" in msg_ev["content"]

    # WebSocket token enforcement
    monkeypatch.setenv("MAKIMA_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("MAKIMA_REQUIRE_WS_TOKEN", "1")
    monkeypatch.setenv("MAKIMA_AUTH_TOKEN", "test-secret-token-1234567890abcdef")
    sec_client = TestClient(_make_api_app(tmp_path / "sec"))

    for ws_path in ("/ws", "/ws?token=wrong_token"):
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with sec_client.websocket_connect(ws_path):
                pass
        assert exc_info.value.code == 1008

    with sec_client.websocket_connect("/ws?token=test-secret-token-1234567890abcdef") as ws_q:
        ws_q.send_json({"type": "ping"})
        assert ws_q.receive_json()["type"] == "pong"

    with sec_client.websocket_connect("/ws", headers={"x-makima-token": "test-secret-token-1234567890abcdef"}) as ws_h:
        ws_h.send_json({"type": "ping"})
        assert ws_h.receive_json()["type"] == "pong"


# ---------------------------------------------------------------------------
# 2. CLI Parser, Tools List, Status, Single-Turn, REPL & Gateway (verify_cli)
# ---------------------------------------------------------------------------


def test_cli_parser_tools_status_chat_repl_and_gateway() -> None:
    parser = build_parser()
    assert parser.prog == "makima"

    args_chat = parser.parse_args(["chat", "--task", "code", "--message", "hello", "--no-markdown"])
    assert args_chat.subcommand == "chat" and args_chat.task == "code" and args_chat.no_markdown is True

    args_tools = parser.parse_args(["tools", "list", "--tag", "terminal"])
    assert args_tools.tools_action == "list" and args_tools.tag == "terminal"

    args_gw = parser.parse_args(["gateway", "run", "--host", "0.0.0.0", "--port", "9000"])
    assert args_gw.gateway_action == "run" and args_gw.port == 9000
    assert parser.parse_args(["status"]).subcommand == "status"

    # Empty args
    buf_empty = io.StringIO()
    assert cli_main([], console=Console(file=buf_empty, force_terminal=False)) == 0

    # tools list + tag filter
    buf_tools = io.StringIO()
    assert cli_main(["tools", "list"], console=Console(file=buf_tools, force_terminal=False)) == 0
    assert "NEURIX AI Registered Tools" in buf_tools.getvalue() and "execute_command" in buf_tools.getvalue()

    buf_tag = io.StringIO()
    assert cli_main(["tools", "list", "--tag", "terminal"], console=Console(file=buf_tag, force_terminal=False)) == 0
    assert "Filter: tag='terminal'" in buf_tag.getvalue() and "execute_command" in buf_tag.getvalue()

    # status dashboard
    buf_st = io.StringIO()
    assert cli_main(["status"], console=Console(file=buf_st, force_terminal=False)) == 0
    st_out = buf_st.getvalue()
    assert "1. Host System Resources" in st_out and "2. Model Providers & Zero-Cost Routing" in st_out
    assert "3. Dual-Tier Memory Engine State" in st_out

    # chat -m
    buf_m = io.StringIO()
    eng_single = MockCliEngine("Test single prompt response.")
    assert (
        cli_main(
            ["chat", "-m", "What is the status of the engine?", "--task", "fast_chat"],
            console=Console(file=buf_m, force_terminal=False),
            engine=eng_single,
        )
        == 0
    )
    assert eng_single.call_count == 1 and "Test single prompt response." in buf_m.getvalue()

    # interactive REPL
    inputs = [":help", ":tools", ":status", ":reset", "How do I automate browser actions?", ":quit"]
    buf_repl = io.StringIO()
    eng_repl = MockCliEngine("Interactive turn response.")
    assert (
        cli_main(
            ["chat"],
            console=Console(file=buf_repl, force_terminal=False),
            engine=eng_repl,
            prompt_fn=lambda _: inputs.pop(0),
        )
        == 0
    )
    repl_out = buf_repl.getvalue()
    assert not inputs and eng_repl.call_count == 1
    assert "NEURIX AI REPL Commands" in repl_out and "Conversation history reset." in repl_out
    assert "Interactive turn response." in repl_out and "Goodbye!" in repl_out

    # gateway run
    buf_gw = io.StringIO()
    daemon = MockGatewayDaemon()
    assert cli_main(["gateway", "run"], console=Console(file=buf_gw, force_terminal=False), daemon=daemon) == 0
    assert daemon.run_called is True and "telegram, discord" in buf_gw.getvalue()


# ---------------------------------------------------------------------------
# 3. Plugin Subsystem, Discovery, OpenAPI, Security & Wiring Regressions
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_plugin_rest_lifecycle_secret_scrubbing_and_header_clear(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ambient-secret-do-not-copy")
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir(parents=True)

    pm = PluginManager(plugins_dir)
    app = create_app(
        plugin_manager=pm,
        ui_state_path=tmp_path / "ui_state.json",
        session_db_path=tmp_path / "sessions.sqlite3",
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        catalog = (await client.get("/api/plugins/catalog")).json()["catalog"]
        assert len(catalog) >= 3
        assert (await client.get("/api/plugins")).json()["count"] == 0

        open_meteo = next(item for item in catalog if item["id"] == "open_meteo")
        inst_res = await client.post("/api/plugins/install", json=open_meteo)
        assert inst_res.status_code == 200 and inst_res.json()["ok"] is True
        assert inst_res.json()["plugin"]["name"] == "Open-Meteo Weather"

        # Ambient host GITHUB_TOKEN must NOT be copied into installed plugin env
        on_disk_manifest = json.loads((plugins_dir / "open_meteo" / "plugin.json").read_text(encoding="utf-8"))
        assert "GITHUB_TOKEN" not in json.dumps(on_disk_manifest)

        listed = (await client.get("/api/plugins")).json()
        assert listed["count"] == 1 and listed["plugins"][0]["enabled"] is True

        tog = await client.post("/api/plugins/open_meteo/toggle", json={"enabled": False})
        assert tog.status_code == 200 and tog.json()["enabled"] is False

        cfg_res = await client.post(
            "/api/plugins/open_meteo/configure",
            json={"token": "sample-secret-key-999", "header_name": "X-Custom-Key"},
        )
        assert cfg_res.status_code == 200
        assert "sample-secret-key-999" not in json.dumps(cfg_res.json()["plugin"])

        # Secret stored in .secrets.json, scrubbed from plugin.json
        assert "sample-secret-key-999" not in (plugins_dir / "open_meteo" / "plugin.json").read_text(encoding="utf-8")
        assert "sample-secret-key-999" in pm.secrets_path.read_text(encoding="utf-8")
        assert pm.get_manifest("open_meteo").auth_config["header_name"] == "X-Custom-Key"

        # Clearing header_name with "" removes it from auth_config; omitting preserves
        clr_res = await client.post("/api/plugins/open_meteo/configure", json={"header_name": ""})
        assert clr_res.status_code == 200
        assert "header_name" not in (pm.get_manifest("open_meteo").auth_config or {})

        # Import Claude Desktop config (staged disabled/untrusted)
        claude_cfg = {"mcpServers": {"sqlite_imported": {"command": "uvx", "args": ["mcp-server-sqlite"]}}}
        imp_res = await client.post("/api/plugins/import/claude", json={"config": claude_cfg})
        assert imp_res.status_code == 200 and imp_res.json()["imported_count"] == 1

        # Uninstall open_meteo
        del_res = await client.delete("/api/plugins/open_meteo")
        assert del_res.status_code == 200 and del_res.json()["ok"] is True
        after_plugins = (await client.get("/api/plugins")).json()
        assert after_plugins["count"] == 1 and after_plugins["plugins"][0]["name"] == "sqlite_imported"

    from makima.plugins.catalog import fetch_external_catalog

    ext_file = tmp_path / "external_catalog.json"
    ext_file.write_text(
        json.dumps([
            {
                "id": "My-Custom Plugin!",
                "name": "My Custom Plugin",
                "description": "Community API plugin",
                "homepage": "https://github.com/example-org/sample-mcp",
                "base_url": "https://api.example.com",
            }
        ]),
        encoding="utf-8",
    )
    ext_items = await fetch_external_catalog(str(ext_file))
    assert len(ext_items) == 1
    assert ext_items[0]["id"] == "my_custom_plugin"
    assert ext_items[0]["icon"] == "https://github.com/example-org.png"


@pytest.mark.asyncio
async def test_plugin_discovery_openapi_importer_and_runtime_wiring(tmp_path: Path) -> None:
    # 1. Claude Desktop importer
    manifests = import_claude_desktop_config(
        {
            "mcpServers": {
                "sqlite": {"command": "uvx", "args": ["mcp-server-sqlite", "--db-path", "test.db"], "env": {"SQLITE_MODE": "ro"}},
                "remote_docs": {"url": "https://mcp.docs.example.com/sse", "headers": {"X-Auth": "abc"}},
            }
        }
    )
    assert len(manifests) == 2
    sqlite_m = next(m for m in manifests if m.name == "sqlite")
    assert sqlite_m.kind == "mcp_stdio" and sqlite_m.args == ("mcp-server-sqlite", "--db-path", "test.db")
    assert next(m for m in manifests if m.name == "remote_docs").kind == "mcp_sse"

    # 2. ChatGPT plugin + direct OpenAPI discovery (mocked HTTP)
    manifest_payload = {
        "schema_version": "v1",
        "name_for_human": "Crypto Tracker",
        "name_for_model": "crypto_tracker",
        "description_for_human": "Track live crypto prices.",
        "description_for_model": "Track crypto prices.",
        "auth": {"type": "user_http"},
        "api": {"type": "openapi", "url": "https://crypto.example.com/api/openapi.json"},
    }
    openapi_payload = {
        "openapi": "3.0.0",
        "info": {"title": "Petstore API", "version": "1.0.0"},
        "servers": [{"url": "https://api.example.com"}],
        "paths": {"/items": {"get": {"operationId": "get_items", "summary": "List items"}}},
    }

    async def mock_discovery_get(self, url, *args, **kwargs):
        u = str(url)
        if "crypto.example.com" in u and "/.well-known/ai-plugin.json" in u:
            return httpx.Response(200, json=manifest_payload, request=httpx.Request("GET", u))
        if "/openapi.json" in u:
            return httpx.Response(200, json=openapi_payload, request=httpx.Request("GET", u))
        return httpx.Response(404, request=httpx.Request("GET", u))

    with patch.object(httpx.AsyncClient, "get", new=mock_discovery_get):
        res_gpt = await discover_plugin_or_api("https://crypto.example.com")
        assert res_gpt.ok is True and res_gpt.plugin_type == "chatgpt_plugin" and res_gpt.auth_type == "bearer"
        res_api = await discover_plugin_or_api("https://petstore.example.com")
        assert res_api.ok is True and res_api.plugin_type == "openapi" and res_api.endpoints[0].operation_id == "get_items"

    # 3. OpenAPI Client registration & mocked execution
    weather_spec = {
        "openapi": "3.0.0",
        "info": {"title": "Weather", "version": "1.0.0"},
        "servers": [{"url": "https://api.weather-mock.com"}],
        "paths": {
            "/current": {
                "get": {
                    "operationId": "get_current_weather",
                    "summary": "Get weather",
                    "parameters": [{"name": "city", "in": "query", "required": True, "schema": {"type": "string"}}],
                }
            }
        },
    }
    manifest = PluginManifest(
        name="weather",
        kind="openapi",
        enabled=True,
        trusted=True,
        spec_raw=weather_spec,
        base_url="https://api.weather-mock.com",
        auth_type="bearer",
        auth_config={"token": "test-secret-key-123"},
    )
    reg = ToolRegistry()
    client = OpenAPIClient(manifest)
    tools = await client.load_tools(reg)
    assert tools == ["weather_get_current_weather"] and "weather_get_current_weather" in reg.list_names()

    captured: List[Dict[str, Any]] = []

    async def mock_request(self, method, url, *args, **kwargs):
        captured.append({"method": method, "url": str(url), "kwargs": kwargs})
        return httpx.Response(200, json={"city": "Tokyo", "condition": "Sunny"}, request=httpx.Request(method, url))

    with patch.object(httpx.AsyncClient, "request", new=mock_request):
        res_str = await reg.get("weather_get_current_weather").fn(city="Tokyo")
    assert captured[0]["kwargs"]["headers"]["Authorization"] == "Bearer test-secret-key-123"
    assert "Tokyo" in res_str and "Sunny" in res_str
    await client.close()

    # 4. Runtime wiring: CapabilityToolRegistry & PluginManager trust/traversal guards
    cap_reg = ToolRegistry()
    cap_reg.register(lambda: "ok", name="read_status", tags=["system"])
    cap_reg.register(lambda command: command, name="execute_command", tags=["terminal", "system"])
    assert CapabilityToolRegistry(cap_reg, profile="chat").list_names() == ["read_status"]

    p_dir = tmp_path / "wiring_plugins" / "example"
    p_dir.mkdir(parents=True)
    (p_dir / "plugin.json").write_text(
        json.dumps({"name": "example", "kind": "local", "enabled": False, "trusted": True, "module": "example"}),
        encoding="utf-8",
    )
    pm_wiring = PluginManager(tmp_path / "wiring_plugins")
    loaded_m = pm_wiring.manifests()[0]
    assert loaded_m.enabled is False and loaded_m.trusted is True
    for bad_id in ("../escape", "sub/dir", "C:drive", ""):
        with pytest.raises(ValueError):
            pm_wiring._sanitize_plugin_id(bad_id)
