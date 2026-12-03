"""
Standalone Unit Tests for Makima Fast Native Search Engine (Rust).
Runs independently of Makima runtime.
"""

import json
import os
import subprocess
import tempfile
from pathlib import Path

BINARY_PATH = Path(__file__).parent / "makima_search.exe"


def run_search(*args):
    cmd = [str(BINARY_PATH)] + list(args)
    proc = subprocess.run(cmd, capture_output=True, text=True)
    assert proc.returncode == 0, f"Process failed: {proc.stderr}"
    return json.loads(proc.stdout.strip())


def main():
    print("========================================================")
    print(">>> RUNNING STANDALONE NATIVE CODE SEARCH TESTS")
    print("========================================================")

    assert BINARY_PATH.is_file(), f"Binary not found: {BINARY_PATH}"
    print("[TEST 1/7] Binary located: makima_search.exe")

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        ws_root = tmp_path

        # Setup test file tree
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        (src_dir / "main.py").write_text(
            "def calculate_total(items):\n    return sum(items)\n",
            encoding="utf-8"
        )
        (src_dir / "helper.rs").write_text(
            "pub fn calculate_total(items: &[i32]) -> i32 {\n    items.iter().sum()\n}\n",
            encoding="utf-8"
        )

        ignored_dir = tmp_path / ".git"
        ignored_dir.mkdir()
        (ignored_dir / "config").write_text("calculate_total in git", encoding="utf-8")

        node_dir = tmp_path / "node_modules"
        node_dir.mkdir()
        (node_dir / "package.js").write_text("calculate_total in node", encoding="utf-8")

        # Test 2: Basic keyword search
        results = run_search(
            "--query", "calculate_total",
            "--path", str(tmp_path),
            "--workspace", str(ws_root)
        )
        assert len(results) == 2, f"Expected 2 matches, got {len(results)}"
        files = {r["file"] for r in results}
        assert "src/main.py" in files or any("main.py" in f for f in files)
        assert "src/helper.rs" in files or any("helper.rs" in f for f in files)
        print("[TEST 2/7] Keyword search and path normalization PASS")

        # Test 3: Ignored directories check
        for r in results:
            assert ".git" not in r["file"], "Git directory was not ignored!"
            assert "node_modules" not in r["file"], "node_modules was not ignored!"
        print("[TEST 3/7] Ignored directories (.git, node_modules) PASS")

        # Test 4: File pattern filtering (*.py only)
        py_results = run_search(
            "--query", "calculate_total",
            "--path", str(tmp_path),
            "--workspace", str(ws_root),
            "--pattern", "*.py"
        )
        assert len(py_results) == 1
        assert "main.py" in py_results[0]["file"]
        assert py_results[0]["line"] == 1
        print("[TEST 4/7] File pattern glob filter (*.py) PASS")

        # Test 5: Case sensitivity
        case_sensitive_res = run_search(
            "--query", "CALCULATE_TOTAL",
            "--path", str(tmp_path),
            "--workspace", str(ws_root),
            "--case-sensitive"
        )
        assert len(case_sensitive_res) == 0, "Expected 0 results for uppercase with case-sensitive"

        case_insensitive_res = run_search(
            "--query", "CALCULATE_TOTAL",
            "--path", str(tmp_path),
            "--workspace", str(ws_root)
        )
        assert len(case_insensitive_res) == 2
        print("[TEST 5/7] Case-sensitive vs case-insensitive PASS")

        # Test 6: Max results cap
        capped_results = run_search(
            "--query", "calculate_total",
            "--path", str(tmp_path),
            "--workspace", str(ws_root),
            "--max-results", "1"
        )
        assert len(capped_results) == 1
        print("[TEST 6/7] Max results limit cap PASS")

        # Test 7: Non-existent directory and empty query error resilience
        empty_res = run_search(
            "--query", "non_existent_symbol_123456",
            "--path", str(tmp_path / "non_existent_folder"),
            "--workspace", str(ws_root)
        )
        assert empty_res == []
        print("[TEST 7/7] Non-existent folder and edge-case handling PASS")

    print("\n>>> ALL 7 NATIVE CODE SEARCH TESTS PASSED 100% GREEN!\n")


if __name__ == "__main__":
    main()
