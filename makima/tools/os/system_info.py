"""
Makima v2 — Hardware & System Telemetry Tools.
Architectural Pattern: Library-first telemetry inspection using psutil directly.
Zero-Cost / Zero-Hardcoding: Dynamically inspects CPU, RAM, Disk, and Battery across platforms.
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple

import psutil

from makima.tools.registry import tool

logger = logging.getLogger(__name__)


def _parse_addr_port(addr: str) -> Tuple[str, Optional[int]]:
    """
    Strictly parse 'host:port', '[ipv6]:port', or '*:port' into (ip, port).
    Avoids substring matching bugs (e.g. port 80 matching 8080 or 8000).
    """
    raw = (addr or "").strip()
    if ":" not in raw:
        return raw, None
    host_part, port_str = raw.rsplit(":", 1)
    if not port_str.isdigit():
        return raw, None
    if host_part.startswith("[") and host_part.endswith("]"):
        host_part = host_part[1:-1]
    return host_part, int(port_str)


def collect_port_bindings(
    port: Optional[int] = None,
    *,
    listening_only: bool = False,
) -> List[Dict[str, Any]]:
    """
    Collect local TCP/UDP port bindings with exact port matching and cross-platform fallbacks.
    Shared by both find_port_listeners and find_process_by_port.
    """
    results: List[Dict[str, Any]] = []
    psutil_failed = False

    try:
        for conn in psutil.net_connections(kind="inet"):
            if listening_only and conn.status != psutil.CONN_LISTEN:
                continue
            laddr = conn.laddr
            if not laddr:
                continue
            if port is not None and laddr.port != port:
                continue
            results.append({
                "port": laddr.port,
                "ip": laddr.ip,
                "pid": conn.pid,
                "type": "tcp" if conn.type == 1 else "udp",
            })
    except (psutil.AccessDenied, PermissionError):
        psutil_failed = True
        logger.debug("Port enumeration via psutil requires elevated permissions.")
    except Exception as exc:
        psutil_failed = True
        logger.debug("Port inspection notice: %s", exc)

    # Fallback if psutil failed or found nothing for a specific port (e.g. elevated service sockets)
    if psutil_failed or (port is not None and not any(r.get("pid") for r in results)):
        seen = {(r["port"], r.get("pid"), r["type"], r["ip"]) for r in results}
        if os.name == "nt":
            try:
                out = subprocess.check_output(
                    ["netstat", "-ano"],
                    shell=False,
                    text=True,
                    stderr=subprocess.DEVNULL,
                    timeout=4,
                )
                for line in out.splitlines():
                    parts = line.strip().split()
                    if len(parts) < 4:
                        continue
                    proto = parts[0].upper()
                    if proto not in ("TCP", "UDP"):
                        continue
                    if listening_only and proto == "TCP" and parts[3].upper() != "LISTENING":
                        continue
                    ip_str, parsed_port = _parse_addr_port(parts[1])
                    if parsed_port is None:
                        continue
                    if port is not None and parsed_port != port:
                        continue
                    if not parts[-1].isdigit():
                        continue
                    pid_val = int(parts[-1])
                    key = (parsed_port, pid_val, proto.lower(), ip_str)
                    if key not in seen:
                        seen.add(key)
                        results.append({
                            "port": parsed_port,
                            "ip": ip_str,
                            "pid": pid_val if pid_val > 0 else None,
                            "type": proto.lower(),
                        })
            except Exception as exc:
                logger.debug("netstat fallback notice: %s", exc)
        elif port is not None:
            try:
                out = subprocess.check_output(
                    ["lsof", "-t", f"-i:{port}"],
                    text=True,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                )
                for line in out.strip().splitlines():
                    if line.strip().isdigit():
                        pid_val = int(line.strip())
                        key = (port, pid_val, "tcp", "")
                        if key not in seen:
                            seen.add(key)
                            results.append({
                                "port": port,
                                "ip": "",
                                "pid": pid_val,
                                "type": "tcp",
                            })
            except Exception as exc:
                logger.debug("lsof fallback notice: %s", exc)

    return sorted(results, key=lambda x: x["port"])


@tool(
    name="get_system_stats",
    description=(
        "Use when you need to check current hardware status — CPU or RAM usage, "
        "available disk space, battery level, or OS details. "
        "Good for diagnosing performance issues, checking free space before large operations, "
        "or answering questions like 'how much RAM is free' or 'is my battery low'."
    ),
    tags=["os", "hardware", "telemetry", "system"],
    always_loaded=True,
)
def get_system_stats() -> Dict[str, Any]:
    """
    Get current hardware and OS metrics.

    Returns:
        Dictionary containing:
        - cpu: percent, cores_logical, cores_physical, freq_mhz
        - ram: percent, total_gb, used_gb, available_gb, swap_percent
        - disk: system_drive, percent, total_gb, used_gb, free_gb, partitions
        - battery: has_battery, percent, power_plugged, secsleft
        - os: system, release, version, machine, hostname, uptime_seconds
    """
    # 1. CPU Telemetry
    cpu_pct = psutil.cpu_percent(interval=0.1)
    cpu_cores_logical = psutil.cpu_count(logical=True)
    cpu_cores_physical = psutil.cpu_count(logical=False)
    freq = psutil.cpu_freq()
    cpu_freq_mhz = round(freq.current, 1) if freq else None

    # 2. RAM & Swap Telemetry
    mem = psutil.virtual_memory()
    swap = psutil.swap_memory()

    # 3. Disk Storage Telemetry
    system_drive = os.getenv("SystemDrive", "C:")
    if not system_drive.endswith("\\"):
        system_drive += "\\"

    try:
        sys_disk = psutil.disk_usage(system_drive)
        disk_percent = sys_disk.percent
        disk_total_gb = round(sys_disk.total / (1024**3), 2)
        disk_used_gb = round(sys_disk.used / (1024**3), 2)
        disk_free_gb = round(sys_disk.free / (1024**3), 2)
    except Exception:
        disk_percent = 0.0
        disk_total_gb = 0.0
        disk_used_gb = 0.0
        disk_free_gb = 0.0

    partitions_info: List[Dict[str, Any]] = []
    try:
        for part in psutil.disk_partitions(all=False):
            try:
                u = psutil.disk_usage(part.mountpoint)
                partitions_info.append(
                    {
                        "device": part.device,
                        "mountpoint": part.mountpoint,
                        "fstype": part.fstype,
                        "total_gb": round(u.total / (1024**3), 2),
                        "used_gb": round(u.used / (1024**3), 2),
                        "free_gb": round(u.free / (1024**3), 2),
                        "percent": u.percent,
                    }
                )
            except (PermissionError, OSError):
                continue
    except Exception as part_exc:
        logger.debug("Failed enumerating disk partitions: %s", part_exc)

    # 4. Battery / Power Telemetry
    battery = psutil.sensors_battery()
    battery_info: Dict[str, Any] = {
        "has_battery": battery is not None,
        "percent": battery.percent if battery else None,
        "power_plugged": battery.power_plugged if battery else True,
        "secsleft": battery.secsleft if battery else None,
    }

    # 5. OS & Host Info
    uptime_seconds = round(time.time() - psutil.boot_time())

    return {
        "cpu": {
            "percent": cpu_pct,
            "cores_logical": cpu_cores_logical,
            "cores_physical": cpu_cores_physical,
            "freq_mhz": cpu_freq_mhz,
        },
        "ram": {
            "percent": mem.percent,
            "total_gb": round(mem.total / (1024**3), 2),
            "used_gb": round(mem.used / (1024**3), 2),
            "available_gb": round(mem.available / (1024**3), 2),
            "swap_percent": swap.percent,
        },
        "disk": {
            "system_drive": system_drive,
            "percent": disk_percent,
            "total_gb": disk_total_gb,
            "used_gb": disk_used_gb,
            "free_gb": disk_free_gb,
            "partitions": partitions_info,
        },
        "battery": battery_info,
        "os": {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
            "hostname": platform.node(),
            "uptime_seconds": uptime_seconds,
        },
    }


@tool(
    name="get_gpu_info",
    description="Check dedicated GPU hardware metrics (NVIDIA VRAM, compute usage, temperature, driver version).",
    tags=["os", "hardware", "gpu", "telemetry"],
)
def get_gpu_info() -> Dict[str, Any]:
    """
    Retrieves graphics card (GPU) telemetry using nvidia-smi with cross-platform fallback.

    Returns:
        Dictionary containing GPU model, VRAM total/used/free, temperature, and utilization percent.
    """
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return {
            "available": False,
            "message": "nvidia-smi is not found. Dedicated NVIDIA GPU or driver not detected.",
            "gpus": [],
        }

    try:
        cmd = [
            nvidia_smi,
            "--query-gpu=name,memory.total,memory.used,memory.free,temperature.gpu,utilization.gpu",
            "--format=csv,noheader,nounits",
        ]
        out = subprocess.check_output(cmd, text=True, timeout=3.0).strip()
        gpus: List[Dict[str, Any]] = []
        for line in out.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 6:
                gpus.append({
                    "name": parts[0],
                    "vram_total_mb": float(parts[1]),
                    "vram_used_mb": float(parts[2]),
                    "vram_free_mb": float(parts[3]),
                    "temperature_c": float(parts[4]),
                    "utilization_pct": float(parts[5]),
                })
        return {
            "available": True,
            "count": len(gpus),
            "gpus": gpus,
        }
    except Exception as exc:
        return {
            "available": False,
            "error": str(exc),
            "gpus": [],
        }


@tool(
    name="find_port_listeners",
    description="Inspect active network listening ports and identify which process/PID is binding them.",
    tags=["os", "network", "ports", "debug"],
)
def find_port_listeners(port: Optional[int] = None) -> List[Dict[str, Any]]:
    """
    Inspects TCP/UDP network connections to identify which application is listening on specific ports.

    Args:
        port: Optional specific port number (e.g. 3000, 8000, 5432). If omitted, lists all listening ports.

    Returns:
        List of matching port listeners with port, pid, process_name, and status.
    """
    bindings = collect_port_bindings(port=port, listening_only=True)
    results: List[Dict[str, Any]] = []
    for entry in bindings:
        pid = entry.get("pid")
        proc_name = ""
        if pid:
            try:
                proc_name = psutil.Process(pid).name()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                proc_name = "[System / Inaccessible]"
        results.append({
            "port": entry["port"],
            "ip": entry["ip"],
            "pid": pid,
            "process_name": proc_name,
            "type": entry["type"],
        })
    return results
