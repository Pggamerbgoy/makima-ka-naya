"""
Makima v2 — Tools Package.
Auto-discovering modular toolsets, @tool decorators, dynamic schema synthesis, and execution sandboxes.
"""

from makima.tools.registry import (
    Tool,
    ToolError,
    ToolExecutionError,
    ToolNotFoundError,
    ToolRegistry,
    ToolValidationError,
    get_registry,
    reset_registry,
    tool,
)
from makima.tools.contracts import ToolResult, failure_result, normalize_tool_result
try:
    from makima.tools.terminal import execute_command
except Exception:
    execute_command = None  # type: ignore[assignment]

try:
    from makima.tools.discovery import discover_tools
except Exception:
    discover_tools = None  # type: ignore[assignment]

try:
    from makima.tools.memory import (
        manage_memory,
        remember_user_preference,
        update_user_preference,
        remember_fact,
        update_fact,
        forget_user_preference,
        forget_fact,
        get_user_profile,
        get_memory_facts,
    )
except Exception:
    manage_memory = remember_user_preference = update_user_preference = None  # type: ignore[assignment]
    remember_fact = update_fact = forget_user_preference = None  # type: ignore[assignment]
    forget_fact = get_user_profile = get_memory_facts = None  # type: ignore[assignment]

try:
    from makima.tools.web_search import (
        SearchResultList,
        fetch_page,
        web_search,
    )
except Exception:
    SearchResultList = fetch_page = web_search = None  # type: ignore[assignment]
try:
    from makima.tools.messaging import (
        check_whatsapp_status,
        send_whatsapp_message,
        summarize_inbox,
    )
except Exception:
    # Optional gateway integrations (for example Discord) must not prevent the
    # local tool registry, contracts, or unrelated tools from loading.
    check_whatsapp_status = None  # type: ignore[assignment]
    send_whatsapp_message = None  # type: ignore[assignment]
    summarize_inbox = None  # type: ignore[assignment]
try:
    from makima.tools.git import git_diff, git_log, git_status
except Exception:
    git_diff = git_log = git_status = None  # type: ignore[assignment]

try:
    from makima.tools.os import find_process_by_port, free_port, launch_application, snap_window
except ImportError:
    find_process_by_port = free_port = launch_application = snap_window = None  # type: ignore[assignment]

try:
    from makima.tools.desktop import clear_clipboard, computer_use, get_clipboard_text, set_clipboard_text
except ImportError:
    clear_clipboard = computer_use = get_clipboard_text = set_clipboard_text = None  # type: ignore[assignment]

__all__ = [
    # Core Registry & Decorator
    "Tool",
    "ToolError",
    "ToolNotFoundError",
    "ToolValidationError",
    "ToolExecutionError",
    "ToolRegistry",
    "get_registry",
    "reset_registry",
    "tool",
    "ToolResult",
    "normalize_tool_result",
    "failure_result",
    # Consolidated Execution & Automation Tools
    "discover_tools",
    "execute_command",
    "launch_application",
    "computer_use",
    "snap_window",
    "find_process_by_port",
    "free_port",
    "get_clipboard_text",
    "set_clipboard_text",
    "clear_clipboard",
    # Local Git Version Control Tools
    "git_status",
    "git_diff",
    "git_log",
    # Messaging & WhatsApp Tools
    "send_whatsapp_message",
    "check_whatsapp_status",
    "summarize_inbox",
    # Consolidated Web Search & Research
    "web_search",
    "fetch_page",
    "SearchResultList",
    # Consolidated Memory & Profile
    "manage_memory",
    "remember_user_preference",
    "update_user_preference",
    "remember_fact",
    "update_fact",
    "forget_user_preference",
    "forget_fact",
    "get_user_profile",
    "get_memory_facts",
]
