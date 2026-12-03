"""
Polyglot Process Management Tool Integration Tests.
Verifies native Rust (makima_proc.exe) acceleration with Python psutil fallback
and mock-safety gates.
"""

from __future__ import annotations

import os
from unittest.mock import Mock, patch

from makima.tools.os.processes import (
    _is_psutil_mocked,
    _resolve_native_proc_binary,
    get_process_info,
    list_processes,
    terminate_process,
)


def test_native_proc_binary_resolution():
    """Verify makima_proc.exe exists and is resolved."""
    bin_path = _resolve_native_proc_binary()
    assert bin_path is not None, "makima_proc binary should be resolvable"
    assert bin_path.exists()
    assert bin_path.name.lower().startswith("makima_proc")


def test_list_processes_live_polyglot():
    """Verify live process enumeration via native Rust engine."""
    procs = list_processes(limit=10, sort_by="cpu")
    assert isinstance(procs, list)
    assert len(procs) > 0
    assert len(procs) <= 10

    first = procs[0]
    assert "pid" in first and isinstance(first["pid"], int)
    assert "name" in first and isinstance(first["name"], str)
    assert "cpu_percent" in first
    assert "memory_percent" in first
    assert "memory_mb" in first
    assert "status" in first


def test_list_processes_sorting_memory():
    """Verify sorting by memory percent descending."""
    procs = list_processes(limit=15, sort_by="memory")
    assert len(procs) >= 2
    for i in range(len(procs) - 1):
        assert procs[i]["memory_percent"] >= procs[i + 1]["memory_percent"]


def test_list_processes_sorting_pid():
    """Verify sorting by PID ascending."""
    procs = list_processes(limit=15, sort_by="pid")
    assert len(procs) >= 2
    for i in range(len(procs) - 1):
        assert procs[i]["pid"] <= procs[i + 1]["pid"]


def test_get_process_info_by_pid():
    """Verify getting details for current process."""
    my_pid = os.getpid()
    info = get_process_info(pid=my_pid)
    assert isinstance(info, dict)
    assert info["success"] is True
    assert info["pid"] == my_pid
    assert "python" in info["name"].lower()


def test_get_process_info_by_name():
    """Verify finding process by executable name."""
    info = get_process_info(name="python")
    assert isinstance(info, dict)
    assert info["success"] is True
    assert "python" in info["name"].lower()


def test_terminate_process_security_protections():
    """Verify protected PIDs and self PID cannot be terminated."""
    my_pid = os.getpid()
    self_res = terminate_process(pid=my_pid)
    assert self_res["success"] is False
    assert "current makima process" in self_res["error"].lower()

    p0_res = terminate_process(pid=0)
    assert p0_res["success"] is False
    assert "protected" in p0_res["error"].lower()

    p4_res = terminate_process(pid=4)
    assert p4_res["success"] is False
    assert "protected" in p4_res["error"].lower()


def test_mock_safety_detection():
    """Verify that when psutil is mocked, _is_psutil_mocked() returns True and routes to mock."""
    with patch("psutil.process_iter") as mock_iter:
        mock_proc = Mock()
        mock_proc.info = {
            "pid": 99999,
            "name": "mocked_process.exe",
            "cpu_percent": 99.9,
            "memory_percent": 12.34,
            "memory_info": Mock(rss=1024 * 1024 * 50),
            "status": "running",
            "username": "mock_user",
            "create_time": 123456.78,
        }
        mock_iter.return_value = [mock_proc]

        assert _is_psutil_mocked() is True
        res = list_processes(limit=5)
        assert len(res) == 1
        assert res[0]["pid"] == 99999
        assert res[0]["name"] == "mocked_process.exe"
        mock_iter.assert_called_once()


def test_resilient_fallback_when_binary_unavailable():
    """Verify graceful fallback to psutil if binary path returns None."""
    with patch("makima.tools.os.processes._resolve_native_proc_binary", return_value=None):
        procs = list_processes(limit=5, sort_by="cpu")
        assert isinstance(procs, list)
        assert len(procs) > 0
        assert "pid" in procs[0]
