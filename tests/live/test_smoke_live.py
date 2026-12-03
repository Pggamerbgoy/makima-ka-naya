"""
tests/live/test_smoke_live.py — Quarantined live network, OS GUI, and browser smoke tests
extracted from tests/test_smoke.py. Run explicitly via `python -m pytest tests/live -q`.
"""

import time
from pathlib import Path

import pytest
import win32con
import win32gui

from makima.tools.desktop.uia import inspect_app_ui, read_ui_text, set_ui_text
from makima.tools.os import show_desktop_notification
from makima.tools.os.apps import launch_app
from makima.tools.os.processes import terminate_process
from makima.tools.os.windows import _find_target_window
from makima.tools.web_search import fetch_page, web_search


@pytest.mark.asyncio
async def test_web_search_smoke():
    empty_res = await web_search("")
    assert empty_res == []

    bad_url = await fetch_page("https://invalid-host-testing-smoke.invalid")
    assert isinstance(bad_url, dict)
    assert bad_url.get("error") is not None or bad_url.get("status_code", 0) >= 400


def test_desktop_notification_smoke():
    res = show_desktop_notification(
        title="Makima Smoke Test",
        message="Running automated smoke test.",
        wait=False,
    )
    assert res["success"] is True
    assert res["dispatched"] is True


def test_interactive_app_lifecycle_smoke(tmp_path: Path):
    test_file = tmp_path / "smoke_doc.txt"
    test_file.write_text("Smoke test baseline\n", encoding="utf-8")

    launch_res = launch_app("notepad.exe", args=[str(test_file)])
    assert launch_res.get("success") is True
    time.sleep(1.5)

    try:
        hwnd, _, _ = _find_target_window(title_query="smoke_doc")
        if not hwnd:
            hwnd, _, _ = _find_target_window(title_query="Notepad")
        assert hwnd is not None

        ui = inspect_app_ui(hwnd=hwnd, max_elements=10)
        assert ui.get("success") is True

        set_res = set_ui_text(hwnd=hwnd, control_type="Edit", text="Smoke test interactive content verified")
        assert set_res.get("success") is True

        read_res = read_ui_text(hwnd=hwnd, control_type="Edit")
        assert "Smoke test interactive content verified" in (read_res.get("text") or "")

        win32gui.SendMessage(hwnd, win32con.WM_COMMAND, 3, 0)
        time.sleep(0.5)

        win32gui.SendMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        time.sleep(0.5)
        terminate_process(name="notepad.exe")

        saved_disk = test_file.read_text(encoding="utf-8")
        assert "Smoke test interactive content verified" in saved_disk
    finally:
        terminate_process(name="notepad.exe")


def test_computer_use_smoke(tmp_path: Path):
    from makima.tools.desktop.computer_use import computer_use

    pos = computer_use(action="cursor_position")
    assert "x" in pos and "y" in pos

    launch_res = launch_app("notepad.exe")
    assert launch_res.get("success") is True
    time.sleep(1.0)

    try:
        scr = computer_use(action="screenshot", title_query="Notepad")
        assert scr.get("success") is True
        assert "image_path" in scr
        try:
            p = Path(scr["image_path"])
            if p.exists():
                p.unlink()
        except Exception:
            pass
    finally:
        terminate_process(name="notepad.exe")


@pytest.mark.asyncio
async def test_interactive_browser_smoke(tmp_path: Path):
    from makima.tools.browser.automation import browser_interact

    sample_html = tmp_path / "smoke_browser.html"
    sample_html.write_text(
        "<html><head><title>Makima Browser</title></head><body><h1>Makima Browser</h1>"
        "<input id='kw' value='' />"
        "<button onclick='document.title=\"Clicked OK\"'>Submit</button>"
        "</body></html>",
        encoding="utf-8",
    )
    url = f"file:///{sample_html.resolve().as_posix()}"

    try:
        nav = await browser_interact(action="navigate", url=url, headless=True)
        assert nav.get("success") is True
        assert "Makima Browser" in nav.get("title", "")
        assert nav.get("total_elements", 0) >= 2

        type_res = await browser_interact(action="type", index=1, text="Makima Query")
        assert type_res.get("success") is True

        click_res = await browser_interact(action="click", index=2)
        assert click_res.get("success") is True
        assert click_res.get("title") == "Clicked OK"
    finally:
        await browser_interact(action="close")
