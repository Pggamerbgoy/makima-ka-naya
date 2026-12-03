"""
Makima v2 — Polyglot Native Code Search Test Suite.
Verifies integration between Python filesystem tools and high-performance Rust search engine.
"""

from pathlib import Path
from unittest.mock import patch

from makima.tools.filesystem.safe_io import (
    _resolve_native_search_binary,
    search_files,
    set_workspace_dir,
)
from makima.tools.registry import get_registry


def test_native_search_binary_resolution():
    """Verifies that the compiled makima_search binary is discovered."""
    bin_path = _resolve_native_search_binary()
    assert bin_path is not None, "makima_search binary could not be resolved!"
    assert bin_path.is_file()


def test_native_search_tool_registration():
    """Verifies search_files is registered in ToolRegistry."""
    reg = get_registry()
    tool_obj = reg.get("search_files")
    assert tool_obj is not None
    assert "filesystem" in tool_obj.tags
    assert "search" in tool_obj.tags


def test_native_search_files_integration(tmp_path: Path):
    """Verifies search_files finds matches with line numbers and relative paths."""
    set_workspace_dir(tmp_path)
    try:
        sub = tmp_path / "src"
        sub.mkdir()
        (sub / "app.py").write_text(
            "def run_server():\n    return 'server_running'\n",
            encoding="utf-8",
        )
        (tmp_path / "root.py").write_text(
            "def test_app():\n    assert run_server() == 'server_running'\n",
            encoding="utf-8",
        )

        matches = search_files(query="server_running", path=".")
        assert len(matches) == 2
        files = {m["file"] for m in matches}
        assert any("app.py" in f for f in files)
        assert any("root.py" in f for f in files)

        app_match = next(m for m in matches if "app.py" in m["file"])
        assert app_match["line"] == 2
        assert "return 'server_running'" in app_match["content"]
    finally:
        set_workspace_dir(None)


def test_native_search_glob_filtering(tmp_path: Path):
    """Verifies file pattern glob filtering (*.py vs *.rs)."""
    set_workspace_dir(tmp_path)
    try:
        (tmp_path / "code.py").write_text("MAGIC_TOKEN_ABC = 123\n", encoding="utf-8")
        (tmp_path / "code.rs").write_text("pub const MAGIC_TOKEN_ABC: u32 = 123;\n", encoding="utf-8")

        py_matches = search_files(query="MAGIC_TOKEN_ABC", path=".", file_pattern="*.py")
        assert len(py_matches) == 1
        assert "code.py" in py_matches[0]["file"]

        rs_matches = search_files(query="MAGIC_TOKEN_ABC", path=".", file_pattern="*.rs")
        assert len(rs_matches) == 1
        assert "code.rs" in rs_matches[0]["file"]
    finally:
        set_workspace_dir(None)


def test_native_search_case_sensitivity(tmp_path: Path):
    """Verifies case sensitive search behavior."""
    set_workspace_dir(tmp_path)
    try:
        (tmp_path / "data.txt").write_text("lower_token\nUPPER_TOKEN\n", encoding="utf-8")

        case_sensitive = search_files(query="UPPER_TOKEN", path=".", case_sensitive=True)
        assert len(case_sensitive) == 1
        assert case_sensitive[0]["line"] == 2

        case_insensitive = search_files(query="upper_token", path=".", case_sensitive=False)
        assert len(case_insensitive) == 1
        assert case_insensitive[0]["line"] == 2
    finally:
        set_workspace_dir(None)


def test_native_search_max_results_cap(tmp_path: Path):
    """Verifies max_results truncates match collection."""
    set_workspace_dir(tmp_path)
    try:
        (tmp_path / "multi.txt").write_text(
            "MATCH_LINE_1\nMATCH_LINE_2\nMATCH_LINE_3\n",
            encoding="utf-8",
        )

        capped = search_files(query="MATCH_LINE", path=".", max_results=1)
        assert len(capped) == 1
    finally:
        set_workspace_dir(None)


def test_resilient_fallback_when_binary_unavailable(tmp_path: Path):
    """Verifies that search_files falls back to Python os.walk when binary is missing."""
    set_workspace_dir(tmp_path)
    try:
        (tmp_path / "fallback.py").write_text("FALLBACK_KEYWORD = True\n", encoding="utf-8")

        with patch("makima.tools.filesystem.safe_io._resolve_native_search_binary", return_value=None):
            matches = search_files(query="FALLBACK_KEYWORD", path=".")
            assert len(matches) == 1
            assert "fallback.py" in matches[0]["file"]
    finally:
        set_workspace_dir(None)
