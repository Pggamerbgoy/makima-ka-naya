"""
tests_fresh/test_polyglot_screen.py — Verification suite for Makima v2 Polyglot Rust Screen & Window Capture Engine.
Tests integration between Python makima.tools.desktop.screen and compiled native Rust binary.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch
from PIL import Image

from makima.tools.desktop.screen import (
    _resolve_native_screen_binary,
    capture_screen,
    capture_window,
)
from makima.tools.registry import get_registry


def test_native_screen_binary_resolution():
    """Verify that native compiled makima_screen executable is detected."""
    bin_path = _resolve_native_screen_binary()
    assert bin_path is not None, "Native screen binary was not found!"
    assert bin_path.is_file(), f"Path is not a valid file: {bin_path}"
    assert "makima_screen" in bin_path.name.lower()


def test_native_screen_tool_registration():
    """Verify tools are registered in the global ToolRegistry."""
    reg = get_registry(auto_discover=True)
    assert "capture_window" in reg
    assert "capture_screen" in reg

    schema_w = reg["capture_window"].to_dict()
    assert schema_w["function"]["name"] == "capture_window"
    props_w = schema_w["function"]["parameters"]["properties"]
    assert "title_query" in props_w
    assert "hwnd" in props_w
    assert "save_path" in props_w

    schema_s = reg["capture_screen"].to_dict()
    assert schema_s["function"]["name"] == "capture_screen"


def test_native_screen_capture_live_or_screen(tmp_path: Path):
    """Test capturing screen/active window via the native polyglot pipeline."""
    out_file = tmp_path / "test_screen_out.png"
    res = capture_screen(save_path=str(out_file))
    assert isinstance(res, dict)
    assert "success" in res
    if res["success"]:
        assert "image_path" in res
        assert "path" in res
        assert res["width"] > 0
        assert res["height"] > 0
        assert out_file.is_file() and out_file.stat().st_size > 0
        with Image.open(out_file) as img:
            assert img.size == (res["width"], res["height"])


def test_native_capture_window_by_title_or_hwnd(tmp_path: Path):
    """Test capture_window targeting an existing window (e.g. Calculator) or handled failure."""
    out_file = tmp_path / "test_calc.png"
    res = capture_window(title_query="Calculator", save_path=str(out_file))
    assert isinstance(res, dict)
    if res.get("success"):
        assert res["hwnd"] is not None
        assert res["width"] > 0
        assert res["height"] > 0
        assert "rect" in res
        assert out_file.is_file() and out_file.stat().st_size > 0
        with Image.open(out_file) as img:
            assert img.size == (res["width"], res["height"])


def test_native_capture_window_error_handling():
    """Test error handling for non-existent window titles and invalid HWND."""
    res_notfound = capture_window(title_query="DEFINITELY_NON_EXISTENT_WINDOW_TITLE_123456")
    assert res_notfound["success"] is False
    err = res_notfound["error"].lower()
    assert "not found" in err or "no open window found" in err

    res_bad_hwnd = capture_window(hwnd=999999999)
    assert res_bad_hwnd["success"] is False
    assert "invalid window handle" in res_bad_hwnd["error"].lower()


def test_native_capture_window_security_guards(tmp_path: Path):
    """Test that safe_io path traversal and protected credential patterns are enforced for capture_window."""
    null_res = capture_window(title_query="Calculator", save_path="null\x00byte.png")
    assert null_res["success"] is False
    assert "null byte" in null_res["error"].lower()

    env_res = capture_window(title_query="Calculator", save_path=str(tmp_path / ".env"))
    assert env_res["success"] is False
    assert "security violation" in env_res["error"].lower() or "protected" in env_res["error"].lower()

    trav_res = capture_window(title_query="Calculator", save_path="../../escaped_window.png")
    assert trav_res["success"] is False
    assert "violation" in trav_res["error"].lower() or "escapes" in trav_res["error"].lower()


def test_native_capture_screen_security_guards(tmp_path: Path):
    """Test that safe_io path traversal and protected credential patterns are enforced for capture_screen."""
    null_res = capture_screen(save_path="null\x00byte.png")
    assert null_res["success"] is False
    assert "null byte" in null_res["error"].lower()

    env_res = capture_screen(save_path=str(tmp_path / ".env"))
    assert env_res["success"] is False
    assert "security violation" in env_res["error"].lower() or "protected" in env_res["error"].lower()

    trav_res = capture_screen(save_path="../../escaped_screen.png")
    assert trav_res["success"] is False
    assert "violation" in trav_res["error"].lower() or "escapes" in trav_res["error"].lower()


def test_native_screen_hwnd_edge_cases():
    """Verify negative and invalid string HWND handling."""
    res_neg = capture_window(hwnd=-1)
    assert res_neg["success"] is False
    assert "invalid window handle" in res_neg["error"].lower()

    res_zero = capture_window(hwnd=0)
    assert res_zero["success"] is False
    assert "invalid window handle" in res_zero["error"].lower()


def test_resilient_fallback_when_binary_unavailable():
    """Verify that if native binary resolution fails, the engine falls back gracefully."""
    with patch("makima.tools.desktop.screen._resolve_native_screen_binary", return_value=None):
        # Attempting capture with missing native binary should not crash
        res = capture_window(title_query="DEFINITELY_NON_EXISTENT_WINDOW_TITLE_123456")
        assert res["success"] is False
        err = res["error"].lower()
        assert "not found" in err or "no open window found" in err
