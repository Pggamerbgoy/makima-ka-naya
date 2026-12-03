"""
tests/test_tools_desktop_os.py — Consolidated Desktop UIA, Screen, OS, Filesystem, Terminal & OSWorld Suite.

Consolidates assertions from:
  - tests/verify_desktop_uia.py
  - tests/verify_notifications.py (win11toast mocked so no OS toast popup occurs)
  - tests/verify_app_opener.py (live launch/kill mocked so Calculator GUI is not spawned)
  - tests/verify_filesystem.py
  - tests/verify_terminal.py
  - tests/test_desktop_launcher.py
  - tests/test_osworld_makima.py
  - tests/test_windows_safe_osworld.py
  - tests/test_smoke.py (OS/app opener/notifications smoke sections)
  + regression tests for screen.py BitBlt/ProtectedCredentialError, snap_window dimensions, and launcher IPv6.
"""

from __future__ import annotations

import hashlib
import os
import platform
from pathlib import Path
from typing import List
from unittest.mock import MagicMock, patch

import pytest

from benchmarks.osworld_makima import MakimaOSWorldAgent, OSWORLD_SYSTEM_PROMPT
from benchmarks.run_osworld_makima import _official_osworld_runtime_available
from benchmarks.windows_safe_osworld import (
    SAFE_TASKS,
    SafeWindowsBenchmark,
    _expected_outputs,
    build_safe_registry,
    list_safe_tasks,
)
from makima.config import get_settings
from makima.core.engine import HermesAgentEngine
from makima.core.guardrails import DangerousCommandError
from makima.desktop.launcher import (
    _find_edge_executable,
    _is_port_in_use,
    _resolve_desktop_endpoint,
)
from makima.provider.adapters.base import BaseProvider, Message, ProviderResponse, ToolCall
from makima.provider.router import ParetoCandidate, ParetoRouter
from makima.tools.desktop import screen as desktop_screen
from makima.tools.desktop.uia import (
    _element_to_dict,
    click_ui_element,
    inspect_app_ui,
    read_ui_text,
)
from makima.tools.filesystem import (
    BoundaryTraversalError,
    SagaRollbackManager,
    delete_file,
    edit_file,
    get_workspace_dir,
    list_directory,
    read_file,
    resolve_safe_path,
    rollback_file,
    set_workspace_dir,
    write_file,
)
from makima.tools.os.app_opener import (
    get_installed_applications,
    launch_application,
    terminate_application,
)
from makima.tools.os.notifications import show_desktop_notification
from makima.tools.os.windows import list_open_windows, snap_window
from makima.tools.registry import ToolRegistry, get_registry
from makima.tools.terminal import (
    CommandTimeoutError,
    ConPTYSession,
    clamp_to_workspace,
    execute_command,
    get_conpty_manager,
)
from makima.tools.terminal.conpty import PYWINPTY_AVAILABLE


# ---------------------------------------------------------------------------
# 1. Desktop UIA & Screen Capture (verify_desktop_uia.py + screen.py regressions)
# ---------------------------------------------------------------------------


def test_desktop_uia_tools_errors_and_serialization() -> None:
    reg = get_registry(auto_discover=True)
    expected_tools = ["inspect_app_ui", "click_ui_element", "set_ui_text", "read_ui_text", "send_keys_to_app"]
    registered_names = {t.name for t in reg.list_tools()}
    for name in expected_tools:
        assert name in registered_names

    uia_schemas = [s for s in reg.get_schemas() if s["function"]["name"] in expected_tools]
    assert len(uia_schemas) == 5

    res_inspect = inspect_app_ui(title_query="NON_EXISTENT_WINDOW_TITLE_12345")
    assert res_inspect["success"] is False and "error" in res_inspect
    res_click = click_ui_element(title_query="NON_EXISTENT_WINDOW_TITLE_12345", name="OK")
    assert res_click["success"] is False and "error" in res_click
    res_read = read_ui_text(title_query="NON_EXISTENT_WINDOW_TITLE_12345")
    assert res_read["success"] is False and "error" in res_read

    class MockElementInfo:
        control_type = "Button"
        automation_id = "SubmitBtn1"
        class_name = "WPFButton"

    class MockRect:
        left, top, right, bottom = 100, 200, 300, 250
        def width(self): return 200
        def height(self): return 50

    class MockElement:
        element_info = MockElementInfo()
        def window_text(self): return "Submit Order"
        def rectangle(self): return MockRect()
        def is_enabled(self): return True
        def is_visible(self): return True

    d = _element_to_dict(MockElement(), depth=2)
    assert d["name"] == "Submit Order" and d["control_type"] == "Button"
    assert d["automation_id"] == "SubmitBtn1" and d["rect"]["width"] == 200 and d["depth"] == 2


def test_desktop_uia_live_window_if_present() -> None:
    open_wins = list_open_windows()
    assert isinstance(open_wins, list)
    if open_wins:
        target = open_wins[0]
        res = inspect_app_ui(hwnd=target["hwnd"], max_elements=15, include_empty_names=True)
        assert isinstance(res, dict) and "success" in res
        if res["success"]:
            res_read = read_ui_text(hwnd=target["hwnd"])
            assert res_read["success"] is True and "total_text_blocks" in res_read


def test_screen_capture_bitblt_fallback_and_credential_guard(tmp_path: Path) -> None:
    """Regression: BitBlt fallback triggers when PrintWindow=0, and save_path blocks credential files."""
    mock_save_dc = MagicMock()
    mock_mfc_dc = MagicMock()
    mock_mfc_dc.CreateCompatibleDC.return_value = mock_save_dc
    mock_bitmap = MagicMock()
    mock_bitmap.GetInfo.return_value = {"bmWidth": 2, "bmHeight": 2}
    mock_bitmap.GetBitmapBits.return_value = b"\x00\x00\x00\xff" * 4

    with (
        patch.object(desktop_screen.win32gui, "IsWindow", return_value=True),
        patch.object(desktop_screen.win32gui, "GetWindowRect", return_value=(0, 0, 2, 2)),
        patch.object(desktop_screen.win32gui, "GetWindowDC", return_value=111),
        patch.object(desktop_screen.win32gui, "IsWindowVisible", return_value=True),
        patch.object(desktop_screen.win32gui, "IsIconic", return_value=False),
        patch.object(desktop_screen.win32gui, "ReleaseDC"),
        patch.object(desktop_screen.win32gui, "DeleteObject"),
        patch.object(desktop_screen.win32ui, "CreateDCFromHandle", return_value=mock_mfc_dc),
        patch.object(desktop_screen.win32ui, "CreateBitmap", return_value=mock_bitmap),
        patch.object(desktop_screen.ctypes.windll.user32, "PrintWindow", return_value=0),
    ):
        img, err = desktop_screen._capture_hwnd_to_image(12345)
        assert err is None and img is not None and img.size == (2, 2)
        mock_save_dc.BitBlt.assert_called_once()

    fake_img = MagicMock()
    fake_img.width, fake_img.height = 10, 10
    with (
        patch.object(desktop_screen, "_find_target_window", return_value=(12345, "TestWin", None)),
        patch.object(desktop_screen, "_capture_hwnd_to_image", return_value=(fake_img, None)),
    ):
        null_res = desktop_screen.capture_window(hwnd=12345, save_path="bad\x00name.png")
        assert null_res["success"] is False and "null byte" in null_res["error"].lower()

        cred_res = desktop_screen.capture_window(hwnd=12345, save_path=str(tmp_path / ".env"))
        assert cred_res["success"] is False and "Security Violation" in cred_res["error"]


# ---------------------------------------------------------------------------
# 2. Notifications & AppOpener (verify_notifications.py & verify_app_opener.py)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_desktop_notifications_mocked() -> None:
    with patch("win11toast.toast", return_value=None):
        res1 = show_desktop_notification("Makima v2 Notification", "System telemetry operational.")
        assert res1["success"] is True and res1["dispatched"] is True

        res2 = show_desktop_notification("Deployment", "Approval requested.", buttons=["Approve", "Decline"])
        assert res2["success"] is True and res2["buttons"] == ["Approve", "Decline"]

        res3 = show_desktop_notification("Audio Alert", "Voice alert.", dialogue="Makima verified.")
        assert res3["success"] is True and res3["dialogue"] == "Makima verified."

        reg = get_registry(auto_discover=True)
        assert "show_desktop_notification" in reg
        props = reg["show_desktop_notification"].to_dict()["function"]["parameters"]["properties"]
        assert all(k in props for k in ("title", "message", "buttons", "dialogue"))
        exec_res = await reg.execute("show_desktop_notification", {"title": "Async Alert", "message": "Done"})
        assert exec_res["success"] is True and exec_res["dispatched"] is True

    assert show_desktop_notification("", "Valid")["success"] is False
    assert show_desktop_notification("   ", "Valid")["success"] is False
    assert show_desktop_notification("Valid", "")["success"] is False
    assert show_desktop_notification("Valid", "   ")["success"] is False


@pytest.mark.asyncio
async def test_app_opener_discovery_dry_run_errors_and_mocked_lifecycle() -> None:
    apps = get_installed_applications()
    assert isinstance(apps, list) and len(apps) > 0
    assert any("calc" in a or "calculator" in a for a in apps)

    res_notepad = launch_application("notepad", dry_run=True)
    assert res_notepad["success"] is True and res_notepad["dry_run"] is True

    res_proto = launch_application("calc:", dry_run=True)
    assert res_proto["success"] is True and res_proto["method"] == "protocol"

    assert launch_application("spotify:", dry_run=True)["success"] is True
    assert launch_application("calc", dry_run=True)["target"] == "calculator"
    assert launch_application("completely_fake_app_xyz_9999", dry_run=True)["success"] is False
    assert launch_application("")["success"] is False
    assert launch_application("   ")["success"] is False
    assert terminate_application("")["success"] is False
    assert terminate_application("nonexistent_app_makima_test_9999")["success"] is False

    # Mocked launch + termination lifecycle (AppOpener prints OPENING / closing to stdout)
    mock_appopener = MagicMock()
    mock_appopener.open.side_effect = lambda target, **kw: print(f"OPENING {target.upper()}")
    mock_appopener.close.side_effect = lambda target, **kw: print(f"CLOSING {target.upper()}")
    with patch("makima.tools.os.app_opener._get_appopener", return_value=mock_appopener):
        assert launch_application("calculator")["success"] is True
        assert terminate_application("calculator")["success"] is True

    reg = get_registry(auto_discover=True)
    assert "launch_application" in reg and "terminate_application" in reg
    assert (await reg.execute("launch_application", {"app_name": "calc:", "dry_run": True}))["success"] is True


def test_snap_window_dimension_validation() -> None:
    """Regression: snap_window restores maximized/minimized windows via _resolve_window_state and rejects width <= 0 or height <= 0."""
    with (
        patch("makima.tools.os.windows._find_target_window", return_value=(999, "Demo", None)),
        patch("makima.tools.os.windows._resolve_window_state", return_value="maximized"),
        patch("makima.tools.os.windows.win32gui.ShowWindow") as mock_show,
        patch("makima.tools.os.windows._get_work_area", return_value=(0, 0, 1920, 1080)),
    ):
        bad_w = snap_window(hwnd=999, x=0, y=0, width=0, height=100)
        assert bad_w["success"] is False and "positive" in bad_w["error"]
        assert mock_show.called
        bad_h = snap_window(hwnd=999, x=0, y=0, width=100, height=-5)
        assert bad_h["success"] is False and "positive" in bad_h["error"]


# ---------------------------------------------------------------------------
# 3. Safe Filesystem & SAGA Rollback (verify_filesystem.py)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_filesystem_and_saga_rollback_full_suite(tmp_path: Path) -> None:
    ws = tmp_path.resolve()
    try:
        assert get_workspace_dir() is not None
        set_workspace_dir(ws)
        assert get_workspace_dir().resolve() == ws
        resolved = resolve_safe_path("nested/test.txt")
        assert resolved == (ws / "nested" / "test.txt").resolve() and resolved.is_relative_to(ws)

        # Write & overwrite guards
        assert "notes.txt" in write_file("docs/notes.txt", "Initial documentation content.\nLine 2.")
        with pytest.raises(FileExistsError):
            write_file("docs/notes.txt", "Blocked overwrite", overwrite=False)
        assert "overwrote" in write_file("docs/notes.txt", "Replaced documentation content.", overwrite=True).lower()
        with pytest.raises(IsADirectoryError):
            write_file("docs", "Writing to dir", overwrite=True)

        # Read
        assert read_file("docs/notes.txt") == "Replaced documentation content."
        with pytest.raises(FileNotFoundError):
            read_file("nonexistent.txt")
        with pytest.raises(IsADirectoryError):
            read_file("docs")

        # Edit
        write_file("config.cfg", "timeout=30\nmode=dev\ntimeout=30\n", overwrite=True)
        assert "Successfully edited" in edit_file("config.cfg", "mode=dev", "mode=production")
        with pytest.raises(ValueError):
            edit_file("config.cfg", "missing=true", "bar")
        assert "replaced 2 of 2" in edit_file("config.cfg", "timeout=30", "timeout=60", replace_all=True)
        assert read_file("config.cfg").count("timeout=60") == 2

        # Directory listing
        write_file("src/app.py", "print('hello')", overwrite=True)
        write_file("README.md", "# Test Workspace", overwrite=True)
        items = list_directory(".")
        names = [i["name"] for i in items]
        assert {"README.md", "docs", "src", "config.cfg"}.issubset(set(names))
        assert ".snapshots" not in names
        assert next(i for i in items if i["name"] == "docs")["type"] == "directory"
        assert next(i for i in items if i["name"] == "README.md")["size_bytes"] > 0
        assert "notes.txt" in [i["name"] for i in list_directory("docs")]
        rec_paths = [i["path"].replace("\\", "/") for i in list_directory(".", recursive=True)]
        assert any("docs/notes.txt" in p for p in rec_paths)
        with pytest.raises(FileNotFoundError):
            list_directory("missing_folder")
        with pytest.raises(NotADirectoryError):
            list_directory("README.md")

        # Traversal blocking
        outside_targets = [
            "../outside.txt",
            "../../outside.txt",
            "docs/../../outside.txt",
            os.path.abspath(str(ws.parent / "escape.txt")),
        ]
        for bad in outside_targets:
            for fn in (
                lambda p=bad: read_file(p),
                lambda p=bad: write_file(p, "evil", overwrite=True),
                lambda p=bad: edit_file(p, "a", "b"),
                lambda p=bad: delete_file(p),
                lambda p=bad: list_directory(p),
            ):
                with pytest.raises((BoundaryTraversalError, PermissionError)):
                    fn()
        with pytest.raises(BoundaryTraversalError):
            delete_file(".")

        # SAGA snapshots & integrity
        mgr = SagaRollbackManager.get_instance()
        snapshots = mgr.list_snapshots()
        assert len(snapshots) > 0
        snap_dir = ws / ".snapshots"
        assert snap_dir.is_dir()
        for s in snapshots:
            assert (snap_dir / f"{s.snapshot_id}.json").is_file()
            if s.file_existed:
                data = (snap_dir / f"{s.snapshot_id}.snap").read_bytes()
                assert hashlib.sha256(data).hexdigest() == s.sha256

        # SAGA rollbacks (edit, specific snapshot, delete, tampered snapshot)
        write_file("service.py", "def start():\n    return 'v1'\n", overwrite=True)
        v1 = read_file("service.py")
        edit_file("service.py", "'v1'", "'v2'")
        assert hashlib.sha256(v1.encode("utf-8")).hexdigest() in rollback_file("service.py")
        assert read_file("service.py") == v1

        write_file("pipeline.yaml", "step: init\n", overwrite=True)
        edit_file("pipeline.yaml", "step: init", "step: process")
        snap_init = mgr.list_snapshots("pipeline.yaml")[0].snapshot_id
        edit_file("pipeline.yaml", "step: process", "step: finalize")
        rollback_file("pipeline.yaml")
        assert "step: process" in read_file("pipeline.yaml")
        rollback_file("pipeline.yaml", snapshot_id=snap_init)
        assert "step: init" in read_file("pipeline.yaml")

        write_file("ephemeral.txt", "Crucial business secret", overwrite=True)
        assert "Successfully deleted" in delete_file("ephemeral.txt")
        assert "Successfully rolled back" in rollback_file("ephemeral.txt")
        assert read_file("ephemeral.txt") == "Crucial business secret"

        write_file("tamper.txt", "Original", overwrite=True)
        edit_file("tamper.txt", "Original", "Modified")
        latest_snap = mgr.list_snapshots("tamper.txt")[0]
        (snap_dir / f"{latest_snap.snapshot_id}.snap").write_bytes(b"TAMPERED")
        with pytest.raises(ValueError, match=r"(?i)integrity failure|checksum mismatch"):
            rollback_file("tamper.txt", snapshot_id=latest_snap.snapshot_id)

        # ToolRegistry integration
        reg = get_registry()
        for t_name in ("read_file", "write_file", "edit_file", "delete_file", "list_directory"):
            assert t_name in reg
            assert reg[t_name].to_schema(format="gemini") == reg[t_name].to_gemini_dict()
        assert "rollback_file" not in reg
        assert all(
            schema.get("name") != "rollback_file"
            for schema in reg.get_schemas(format="gemini")
        )
        assert "Successfully" in await reg.execute("write_file", {"path": "reg.txt", "content": "ok", "overwrite": True})
        assert await reg.execute("read_file", {"path": "reg.txt"}) == "ok"
    finally:
        set_workspace_dir(None)
        SagaRollbackManager.reset_instance()


# ---------------------------------------------------------------------------
# 4. Sandboxed Terminal & ConPTY (verify_terminal.py)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_terminal_execution_guardrails_clamping_timeout_truncation(tmp_path: Path) -> None:
    echo_res = await execute_command("echo Hello Makima Terminal")
    assert echo_res["exit_code"] == 0 and "Hello Makima Terminal" in echo_res["stdout"]
    assert echo_res["timed_out"] is False and echo_res["truncated"] is False

    assert (await execute_command('python -c "import sys; sys.exit(42)"'))["exit_code"] == 42
    err_res = await execute_command('python -c "import sys; sys.stderr.write(\'fatal_custom_error\'); sys.exit(1)"')
    assert err_res["exit_code"] == 1 and "fatal_custom_error" in err_res["stderr"]

    for dangerous in ("rm -rf /", "rm -rf ..", "format C: /fs:NTFS", "DROP TABLE users;", "TRUNCATE TABLE accounts;", "diskpart", "shutdown /s /t 0"):
        with pytest.raises(DangerousCommandError):
            await execute_command(dangerous)

    ws = tmp_path.resolve()
    sub = ws / "allowed_sub"
    sub.mkdir(parents=True, exist_ok=True)
    assert clamp_to_workspace(None, workspace_dir=ws) == ws
    assert clamp_to_workspace("allowed_sub", workspace_dir=ws) == sub
    assert clamp_to_workspace("../../system32", workspace_dir=ws) == ws
    assert clamp_to_workspace("C:\\Windows", workspace_dir=ws) == ws
    exec_res = await execute_command("cd", cwd="../../escape_attempt", workspace_dir=str(ws))
    assert exec_res["cwd"] == str(ws)

    # Timeout handling
    res_to = await execute_command('python -c "import time; time.sleep(5)"', timeout_seconds=1)
    assert res_to["timed_out"] is True and res_to["exit_code"] == 124 and "timed out" in res_to["stderr"]
    with pytest.raises(CommandTimeoutError) as exc_info:
        await execute_command('python -c "import time; time.sleep(5)"', timeout_seconds=1, raise_on_timeout=True)
    assert exc_info.value.timeout_seconds == 1.0

    # Output 100KB truncation & secret redaction
    large_res = await execute_command('python -c "print(\'A\' * 130000)"')
    assert large_res["truncated"] is True
    assert "[Output truncated: exceeded 100KB limit]" in large_res["stdout"]
    assert len(large_res["stdout"].encode("utf-8")) <= 100 * 1024 + 200

    sec_res = await execute_command('python -c "print(\'API_TOKEN=sk-abcdef1234567890abcdef1234567890\')"')
    assert "[REDACTED_SECRET]" in sec_res["stdout"] and "sk-abcdef1234567890" not in sec_res["stdout"]

    reg = get_registry()
    assert "execute_command" in reg
    reg_res = await reg.execute("execute_command", {"command": "echo Registry Tool Dispatch"})
    assert reg_res["exit_code"] == 0 and "Registry Tool Dispatch" in reg_res["stdout"]


@pytest.mark.skipif(not PYWINPTY_AVAILABLE, reason="pywinpty required for ConPTY")
def test_conpty_session_and_manager() -> None:
    session = ConPTYSession(command="cmd.exe", dimensions=(24, 80))
    try:
        assert session.is_alive is True and session.pid is not None and session.pid > 0
        session.read_all(timeout=0.2)
        session.write("echo CONPTY_INTERACTIVE_VERIFIED\r\n")
        assert "CONPTY_INTERACTIVE_VERIFIED" in session.read_until("CONPTY_INTERACTIVE_VERIFIED", timeout=4.0)
        session.resize(cols=100, rows=30)
        assert session.dimensions == (30, 100)
    finally:
        session.close()
        assert session.is_alive is False

    with ConPTYSession(command="cmd.exe") as ctx_sess:
        assert ctx_sess.is_alive is True
    assert ctx_sess.is_alive is False

    with pytest.raises(DangerousCommandError):
        ConPTYSession(command="rm -rf /")

    mgr = get_conpty_manager()
    sess_id = "test_interactive_session_1"
    mgr_sess = mgr.create_session(session_id=sess_id, command="cmd.exe")
    assert mgr_sess.is_alive is True and any(s["session_id"] == sess_id for s in mgr.list_sessions())
    assert mgr.close_session(sess_id) is True and mgr.get_session(sess_id) is None


# ---------------------------------------------------------------------------
# 5. Desktop Launcher & OSWorld Contracts (launcher, osworld_makima, windows_safe_osworld)
# ---------------------------------------------------------------------------


def test_desktop_launcher_port_edge_and_endpoint_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not _is_port_in_use("127.0.0.1", 59871)
    exe = _find_edge_executable()
    if exe is not None:
        assert exe.exists() and exe.name.lower() in ("msedge.exe", "msedge")

    monkeypatch.setenv("MAKIMA_HOST", "::")
    monkeypatch.setenv("MAKIMA_PORT", "9123")
    bind_h, conn_h, port = _resolve_desktop_endpoint()
    assert bind_h == "::" and conn_h == "127.0.0.1" and port == 9123

    monkeypatch.setenv("MAKIMA_HOST", "fe80::1")
    _, conn_v6, _ = _resolve_desktop_endpoint()
    assert conn_v6 == "[fe80::1]"


@pytest.mark.asyncio
async def test_osworld_makima_attribution_and_cascade_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Provider(BaseProvider):
        def __init__(self) -> None:
            cfg = MagicMock()
            cfg.model = "qwen3-alibaba-backend"
            cfg.is_available = True
            super().__init__(config=cfg)
            self.responses = [
                ProviderResponse(model=self.name, tool_calls=[ToolCall(id="call-1", name="record_action", arguments={"value": "clicked"})]),
                ProviderResponse(model=self.name, content="Makima completed the task."),
            ]
            self.system_prompts: List[str] = []

        async def generate(self, messages: List[Message], tools=None, system_prompt=None, **kwargs) -> ProviderResponse:
            self.system_prompts.append(system_prompt or "")
            return self.responses.pop(0)

        async def stream(self, *args, **kwargs):
            raise NotImplementedError

    class _Router(ParetoRouter):
        def __init__(self, provider: _Provider) -> None:
            super().__init__()
            self._providers["backend"] = provider

        def get_ranked_candidates(self, task: str = "fast_chat") -> List[ParetoCandidate]:
            return [ParetoCandidate("backend", self._providers["backend"], 0, 1, 1.0, 0, True)]

    provider = _Provider()
    registry = ToolRegistry(name="osworld-test")
    seen: List[str] = []
    registry.register(lambda value: seen.append(value) or {"success": True}, name="record_action")
    agent = MakimaOSWorldAgent(HermesAgentEngine(router=_Router(provider), enable_implicit_learning=False), registry)
    run = await agent.run_task("Click the target", task_id="task-001", observation={"a11y_tree": "button"})
    assert run.agent_name == "Makima" and run.reasoning_backend == "qwen3-alibaba-backend"
    assert seen == ["clicked"] and OSWORLD_SYSTEM_PROMPT in provider.system_prompts[0]


def test_osworld_predict_and_cascade_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    router = ParetoRouter(strict_local_availability=True)
    router._ollama_probed_models = []
    registry = ToolRegistry(name="osworld-predict")
    agent = MakimaOSWorldAgent(HermesAgentEngine(router=router, enable_implicit_learning=False), registry)

    async def fake_run(*args, **kwargs):
        return MagicMock(agent_name="Makima", reasoning_backend="alibaba-model", completed=True, content="ok", tool_calls_executed=2, finish_reason="stop")

    monkeypatch.setattr(agent, "run_task", fake_run)
    pred = agent.predict("Do task")
    assert pred["agent_name"] == "Makima" and pred["reasoning_backend"] == "alibaba-model"

    ollama = next(c for c in router.get_ranked_candidates("fast_chat") if c.name == "ollama")
    assert ollama.is_available is False

    settings = get_settings(force_reload=True)
    cascade = settings.providers.cascades["osworld"]
    assert len(cascade) == 5 and cascade[0].startswith("alibaba_") and cascade[1].startswith("alibaba_")
    assert all(settings.get_backend(n) is not None for n in cascade)
    assert all(settings.get_backend(n).api_key_env == "DASHSCOPE_API_KEY" for n in cascade if n.startswith("alibaba_"))

    monkeypatch.setenv("OSWORLD_ROOT", "C:\\definitely-missing-osworld")
    assert _official_osworld_runtime_available() is False
    monkeypatch.delenv("OSWORLD_ROOT", raising=False)
    assert _official_osworld_runtime_available() is True


@pytest.mark.skipif(platform.system() != "Windows", reason="Windows-only harness")
@pytest.mark.parametrize("task_id", tuple(SAFE_TASKS))
def test_windows_safe_osworld_task_evaluator(task_id: str) -> None:
    harness = SafeWindowsBenchmark(task_id=task_id)
    try:
        harness.prepare_task()
        assert harness.evaluate_task()["passed"] is False
        for filename, content in _expected_outputs(harness.task).items():
            harness.write_task_file(filename, content)
        ev = harness.evaluate_task()
        assert ev["passed"] is True and ev["unexpected_files"] == []
    finally:
        harness.close()


@pytest.mark.skipif(platform.system() != "Windows", reason="Windows-only harness")
def test_windows_safe_osworld_registry_catalog_guards_and_manifest() -> None:
    catalog = list_safe_tasks()
    assert {item["task_id"] for item in catalog} == set(SAFE_TASKS)
    assert all("expected" not in item for item in catalog)

    harness = SafeWindowsBenchmark()
    try:
        assert set(build_safe_registry(harness).list_names()) == {
            "get_windows_environment",
            "list_safe_tasks",
            "list_task_files",
            "read_task_file",
            "write_task_file",
            "compute_task_manifest",
            "evaluate_task",
            "open_task_file_in_notepad",
        }
        harness.prepare_task()
        with pytest.raises(ValueError):
            harness.read_task_file("..\\outside.txt")
        with pytest.raises(ValueError):
            harness.read_task_file("C:\\Windows\\win.ini")
        with pytest.raises(ValueError):
            harness.write_task_file("workspace/extra.txt", "no")

        lines = harness.compute_task_manifest()["manifest"].splitlines()
        paths = [line.split("  ", 1)[1] for line in lines]
        assert paths == sorted(paths) and all(".sha256" not in line for line in lines)
        assert len(lines) == len(harness.task.seed_files)
    finally:
        harness.close()


@pytest.mark.asyncio
async def test_terminal_runner_shares_set_workspace_dir_override(tmp_path: Path) -> None:
    from makima.tools.terminal.runner import execute_command, get_workspace_dir as get_runner_workspace_dir

    target_ws = tmp_path.resolve()
    set_workspace_dir(target_ws)
    try:
        assert get_runner_workspace_dir() == target_ws
        res = await execute_command('python -c "import pathlib; print(pathlib.Path.cwd().resolve())"')
        assert res["exit_code"] == 0
        assert Path(res["cwd"]).resolve() == target_ws
    finally:
        set_workspace_dir(None)


@pytest.mark.asyncio
async def test_resolve_and_execute_quoted_powershell_and_redirection(tmp_path: Path) -> None:
    import hashlib
    import shutil
    import sys
    import zipfile

    from makima.tools.terminal.runner import execute_command, resolve_command_args

    ps_cmd = "powershell -Command \"Compress-Archive -Path 'a.txt','b.txt' -DestinationPath 'bundle.zip'\""
    bin_name, args = resolve_command_args(ps_cmd)
    if sys.platform == "win32" and shutil.which("powershell"):
        assert bin_name.lower() == "powershell"
        assert args == ["-Command", "Compress-Archive -Path 'a.txt','b.txt' -DestinationPath 'bundle.zip'"]

    pipe_ps = "powershell -NoProfile -Command \"Get-FileHash 'bundle.zip' -Algorithm SHA256 | Select-Object -ExpandProperty Hash\""
    pipe_bin, pipe_args = resolve_command_args(pipe_ps)
    if sys.platform == "win32" and shutil.which("powershell"):
        assert pipe_bin.lower() == "powershell"
        assert pipe_args == ["-NoProfile", "-Command", "Get-FileHash 'bundle.zip' -Algorithm SHA256 | Select-Object -ExpandProperty Hash"]

    py_quoted_pipe, py_args = resolve_command_args('python -c "print(1 | 2)"')
    assert py_quoted_pipe == sys.executable
    assert py_args == ["-c", "print(1 | 2)"]

    redir_bin, redir_args = resolve_command_args('python -c "print(\'redir_ok\')" > redir.txt')
    if sys.platform == "win32":
        assert "cmd" in redir_bin.lower()
        assert redir_args[:2] == ["/c", sys.executable]
    else:
        assert redir_args[0] == "-c"

    ws = tmp_path.resolve()
    set_workspace_dir(ws)
    try:
        (ws / "a.txt").write_text("alpha", encoding="utf-8")
        (ws / "b.txt").write_text("beta", encoding="utf-8")

        res_redir = await execute_command('python -c "print(\'redir_ok\')" > redir.txt')
        assert res_redir["exit_code"] == 0
        assert (ws / "redir.txt").read_text(encoding="utf-8").strip() == "redir_ok"

        if sys.platform == "win32" and shutil.which("powershell"):
            res_zip = await execute_command(ps_cmd)
            assert res_zip["exit_code"] == 0
            bundle = ws / "bundle.zip"
            assert bundle.exists()
            with zipfile.ZipFile(bundle, "r") as zf:
                assert set(zf.namelist()) >= {"a.txt", "b.txt"}

            res_hash = await execute_command(pipe_ps)
            assert res_hash["exit_code"] == 0
            expected_sha = hashlib.sha256(bundle.read_bytes()).hexdigest().lower()
            assert expected_sha in res_hash["stdout"].lower()

        chain_cmd = (
            f"cd {ws} && python3 -c \"\nimport zipfile, hashlib\n"
            "with zipfile.ZipFile('chained.zip', 'w') as zf:\n"
            "    zf.write('a.txt')\n"
            "h = hashlib.sha256(open('chained.zip', 'rb').read()).hexdigest()\n"
            "open('chained.sha256', 'w').write(h)\n"
            "print(h)\n\""
        )
        res_chain = await execute_command(chain_cmd)
        assert res_chain["exit_code"] == 0
        chained_zip = ws / "chained.zip"
        chained_sha = ws / "chained.sha256"
        assert chained_zip.exists() and chained_sha.exists()
        assert hashlib.sha256(chained_zip.read_bytes()).hexdigest() == chained_sha.read_text(encoding="utf-8").strip()
    finally:
        set_workspace_dir(None)
