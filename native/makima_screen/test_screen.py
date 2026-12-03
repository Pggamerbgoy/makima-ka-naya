"""
native/makima_screen/test_screen.py — Standalone Verification Suite for Native makima_screen.
Tests all capabilities of the native Rust compiled binary directly via subprocess.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from PIL import Image

BINARY_PATH = Path(__file__).resolve().parent / "makima_screen.exe"
if not BINARY_PATH.is_file():
    BINARY_PATH = Path(__file__).resolve().parent / "target" / "release" / "makima_screen.exe"


def run_screen(*args) -> dict:
    cmd = [str(BINARY_PATH)] + list(args)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, f"Process failed with code {proc.returncode}: {proc.stderr}"
    out = proc.stdout.strip()
    return json.loads(out)


def test_native_screen_standalone():
    print("\n========================================================")
    print(">>> RUNNING STANDALONE NATIVE SCREEN CAPTURE TESTS")
    print("========================================================")

    assert BINARY_PATH.is_file(), f"Binary not found: {BINARY_PATH}"
    print(f"[TEST 1/7] Binary located: {BINARY_PATH.name}")

    # Test 2: Capture Desktop Screen
    res_desktop = run_screen("--desktop")
    assert res_desktop["success"] is True, f"Desktop capture failed: {res_desktop}"
    assert res_desktop["width"] > 0 and res_desktop["height"] > 0
    desk_img = Path(res_desktop["image_path"])
    assert desk_img.is_file() and desk_img.stat().st_size > 0
    with Image.open(desk_img) as img:
        assert img.size == (res_desktop["width"], res_desktop["height"])
    desk_img.unlink(missing_ok=True)
    print(f"[TEST 2/7] Desktop capture PASS: {res_desktop['width']}x{res_desktop['height']}")

    # Test 3: Capture Foreground / Active Screen
    res_screen = run_screen("--screen")
    assert "success" in res_screen
    if res_screen["success"]:
        scr_img = Path(res_screen["image_path"])
        assert scr_img.is_file()
        scr_img.unlink(missing_ok=True)
        print(f"[TEST 3/7] Screen capture PASS: {res_screen.get('window_title')}")
    else:
        print(f"[TEST 3/7] Screen capture returned handled state: {res_screen.get('error')}")

    # Test 4: Live Application Window Capture by Title Query
    # Calculator is often running, or spawn Notepad with polling
    res_title = None
    proc = None
    # Check if Calculator is available first
    calc_probe = run_screen("--title", "Calculator")
    if calc_probe.get("success"):
        res_title = calc_probe
        print(f"[TEST 4/7] Existing Live Title capture PASS (Calculator): HWND={res_title['hwnd']}")
    else:
        proc = subprocess.Popen(["notepad.exe"])
        for _ in range(8):
            time.sleep(0.5)
            probe = run_screen("--title", "Notepad")
            if probe.get("success"):
                res_title = probe
                break

    try:
        assert res_title is not None and res_title["success"] is True, f"Live window capture failed: {res_title}"
        assert res_title["hwnd"] is not None
        title_img = Path(res_title["image_path"])
        assert title_img.is_file() and title_img.stat().st_size > 0
        with Image.open(title_img) as img:
            assert img.size[0] == res_title["width"]
            assert img.size[1] == res_title["height"]
        title_img.unlink(missing_ok=True)
        print(f"[TEST 4/7] Live Title capture PASS: HWND={res_title['hwnd']}, Title='{res_title['window_title']}'")

        # Test 5: Capture by explicit HWND
        hwnd = res_title["hwnd"]
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            custom_out = Path(tf.name)
        custom_out.unlink(missing_ok=True)

        res_hwnd = run_screen("--hwnd", str(hwnd), "--output", str(custom_out))
        assert res_hwnd["success"] is True, f"HWND capture failed: {res_hwnd}"
        assert res_hwnd["hwnd"] == hwnd
        assert custom_out.is_file() and custom_out.stat().st_size > 0
        custom_out.unlink(missing_ok=True)
        print(f"[TEST 5/7] Explicit HWND capture PASS: HWND={hwnd}")

    finally:
        if proc:
            proc.terminate()
            proc.wait(timeout=3)

    # Test 6: Invalid HWND handling (out of range, negative, non-digit)
    res_invalid = run_screen("--hwnd", "999999999")
    assert res_invalid["success"] is False
    assert "invalid window handle" in res_invalid["error"].lower()

    res_neg = run_screen("--hwnd", "-1")
    assert res_neg["success"] is False
    assert "invalid window handle" in res_neg["error"].lower()

    res_str = run_screen("--hwnd", "not_a_number")
    assert res_str["success"] is False
    assert "invalid window handle" in res_str["error"].lower()
    print("[TEST 6/7] Invalid HWND rejection (out-of-range, negative, non-digit) PASS")

    # Test 7: Non-existent Title query and missing argument handling
    res_notfound = run_screen("--title", "NON_EXISTENT_WINDOW_TITLE_XYZ_987")
    assert res_notfound["success"] is False
    assert "not found" in res_notfound["error"].lower()

    res_missing_title = run_screen("--title")
    assert res_missing_title["success"] is False
    assert "missing" in res_missing_title["error"].lower()

    res_missing_hwnd = run_screen("--hwnd")
    assert res_missing_hwnd["success"] is False
    assert "missing" in res_missing_hwnd["error"].lower()
    print("[TEST 7/7] Non-existent title and CLI argument guards PASS")

    print("\n>>> ALL NATIVE SCREEN TESTS PASSED 100% GREEN!\n")


if __name__ == "__main__":
    test_native_screen_standalone()
