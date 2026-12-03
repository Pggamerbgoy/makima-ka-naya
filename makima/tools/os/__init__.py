"""
Makima v2 — Operating System & Desktop Management Tools.
Exports tools for process lifecycle, window discovery/manipulation, application launching, and telemetry.
"""

from makima.tools.os.app_opener import (
    get_installed_applications,
    launch_application,
    terminate_application,
)
from makima.tools.os.apps import launch_app
try:
    from makima.tools.os.notifications import show_desktop_notification
except Exception:
    # Toast support is optional; process/window/system tools must remain usable
    # when a WinRT toast dependency is unavailable or incompatible.
    show_desktop_notification = None  # type: ignore[assignment]
from makima.tools.os.processes import (
    find_process_by_port,
    free_port,
    get_process_info,
    list_processes,
    terminate_process,
)
from makima.tools.os.system_info import get_system_stats
from makima.tools.os.windows import (
    focus_window,
    list_open_windows,
    maximize_window,
    minimize_window,
    snap_window,
)

__all__ = [
    # Process & Network tools
    "list_processes",
    "get_process_info",
    "terminate_process",
    "find_process_by_port",
    "free_port",
    # Window tools
    "list_open_windows",
    "focus_window",
    "minimize_window",
    "maximize_window",
    "snap_window",
    # Application tools
    "launch_app",
    "launch_application",
    "terminate_application",
    "get_installed_applications",
    # Notification tools
    "show_desktop_notification",
    # System Telemetry tools
    "get_system_stats",
]

