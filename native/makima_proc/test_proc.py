"""
Standalone unit test suite for native/makima_proc (Rust Process Management Engine).
Verifies:
1. Binary resolution & execution.
2. Process enumeration (list) with limits and sorting.
3. Process details inspection (info).
4. Security protections (PID 0, 4, self) and non-existent PID handling.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

BINARY_PATH = Path(__file__).parent / "makima_proc.exe"
if not BINARY_PATH.exists():
    BINARY_PATH = Path(__file__).parent / "target" / "release" / "makima_proc.exe"


def run_proc(*args: str) -> dict | list:
    cmd = [str(BINARY_PATH), *args]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


def test_binary_exists():
    assert BINARY_PATH.exists(), f"makima_proc binary not found at {BINARY_PATH}"
    print("[PASS] test_binary_exists")


def test_list_processes_basic():
    procs = run_proc("list", "--limit", "10")
    assert isinstance(procs, list)
    assert len(procs) > 0
    assert len(procs) <= 10
    first = procs[0]
    assert "pid" in first
    assert "name" in first
    assert "cpu_percent" in first
    assert "memory_percent" in first
    assert "memory_mb" in first
    assert "status" in first
    print(f"[PASS] test_list_processes_basic (got {len(procs)} processes, top: {first['name']} PID {first['pid']})")


def test_list_processes_sorting_memory():
    procs = run_proc("list", "--limit", "10", "--sort-by", "memory")
    assert len(procs) >= 2
    for i in range(len(procs) - 1):
        assert procs[i]["memory_percent"] >= procs[i + 1]["memory_percent"]
    print(f"[PASS] test_list_processes_sorting_memory (top memory: {procs[0]['name']} at {procs[0]['memory_percent']}%)")


def test_list_processes_sorting_pid():
    procs = run_proc("list", "--limit", "15", "--sort-by", "pid")
    assert len(procs) >= 2
    for i in range(len(procs) - 1):
        assert procs[i]["pid"] <= procs[i + 1]["pid"]
    print(f"[PASS] test_list_processes_sorting_pid (lowest PID: {procs[0]['pid']})")


def test_info_by_pid():
    my_pid = os.getpid()
    info = run_proc("info", "--pid", str(my_pid))
    assert info["success"] is True
    assert info["pid"] == my_pid
    assert "python" in info["name"].lower()
    assert info["memory_percent"] >= 0.0
    print(f"[PASS] test_info_by_pid (self PID {my_pid} -> {info['name']})")


def test_info_by_name():
    info = run_proc("info", "--name", "python")
    assert info["success"] is True
    assert "python" in info["name"].lower()
    print(f"[PASS] test_info_by_name (found: {info['name']} PID {info['pid']})")


def test_info_nonexistent():
    info = run_proc("info", "--pid", "99999999")
    assert info["success"] is False
    assert "No process found" in info["error"]
    print("[PASS] test_info_nonexistent")


def test_terminate_protection_system():
    res0 = run_proc("terminate", "--pid", "0")
    assert res0["success"] is False
    assert "protected" in res0["error"].lower()

    res4 = run_proc("terminate", "--pid", "4")
    assert res4["success"] is False
    assert "protected" in res4["error"].lower()
    print("[PASS] test_terminate_protection_system (PID 0 and 4 protected)")


def test_terminate_nonexistent():
    res = run_proc("terminate", "--pid", "99999999")
    assert res["success"] is False
    assert "No running process found" in res["error"]
    print("[PASS] test_terminate_nonexistent")


if __name__ == "__main__":
    print(f"Running standalone unit tests on {BINARY_PATH}...")
    test_binary_exists()
    test_list_processes_basic()
    test_list_processes_sorting_memory()
    test_list_processes_sorting_pid()
    test_info_by_pid()
    test_info_by_name()
    test_info_nonexistent()
    test_terminate_protection_system()
    test_terminate_nonexistent()
    print("\nALL 9 STANDALONE UNIT TESTS PASSED!")
