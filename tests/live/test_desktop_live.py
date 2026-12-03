"""
tests/live/test_desktop_live.py — Live GUI launch/UIA window tests extracted from
verify_app_opener.py and verify_desktop_uia.py. Run via `python -m pytest tests/live -q`.
"""

import time

import psutil

from makima.tools.desktop.uia import inspect_app_ui, read_ui_text
from makima.tools.os.app_opener import launch_application, terminate_application
from makima.tools.os.windows import list_open_windows


def test_live_launch_and_termination():
    try:
        terminate_application("calculator")
    except Exception:
        pass
    time.sleep(1)

    launch_res = launch_application("calculator")
    assert launch_res["success"] is True, f"Live launch of calculator failed: {launch_res}"

    time.sleep(2)
    calc_procs = [
        p for p in psutil.process_iter(["pid", "name"])
        if "calc" in (p.info["name"] or "").lower()
    ]
    assert len(calc_procs) > 0, "Calculator process should be active in psutil process table"

    term_res = terminate_application("calculator")
    assert term_res["success"] is True, f"Live termination of calculator failed: {term_res}"

    time.sleep(1.5)
    remaining_calcs = [
        p for p in psutil.process_iter(["pid", "name"])
        if "calc" in (p.info["name"] or "").lower()
    ]
    assert len(remaining_calcs) == 0, f"Calculator still running after termination: {remaining_calcs}"


def test_live_window_inspection_and_reading():
    open_wins = list_open_windows()
    assert len(open_wins) > 0, "There must be at least one open window on desktop"

    target = open_wins[0]
    target_hwnd = target["hwnd"]

    res = inspect_app_ui(hwnd=target_hwnd, max_elements=20, include_empty_names=True)
    assert res["success"], f"UIA inspection failed: {res.get('error')}"
    assert res["hwnd"] == target_hwnd
    assert isinstance(res.get("controls"), list)

    res_read = read_ui_text(hwnd=target_hwnd)
    assert res_read["success"], f"read_ui_text failed: {res_read.get('error')}"
    assert "total_text_blocks" in res_read
