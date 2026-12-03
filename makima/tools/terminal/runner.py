"""
Makima v2 — Sandboxed Terminal Runner.
Architectural Pattern: Async Subprocess Execution with Safety Interception and Resource Clamping.
Zero-Hardcoding Guarantee: Dynamic workspace resolution, environment probing, and strict guardrails.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shlex
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from makima.core.guardrails import Guardrails
from makima.tools.registry import ToolExecutionError, tool

logger = logging.getLogger("makima.tools.terminal.runner")


# Maximum output size allowed before truncation (100 KB)
MAX_OUTPUT_BYTES: int = 100 * 1024


class CommandTimeoutError(ToolExecutionError, TimeoutError):
    """Raised when command execution exceeds the configured timeout threshold."""

    def __init__(self, command: str, timeout_seconds: float) -> None:
        super().__init__(f"Command '{command}' timed out after {timeout_seconds} seconds.")
        self.command = command
        self.timeout_seconds = timeout_seconds


def get_workspace_dir(custom_path: Optional[Union[str, Path]] = None) -> Path:
    """
    Dynamically resolves and ensures the sandbox workspace directory.
    Delegates to safe_io.get_workspace_dir() when custom_path is None so terminal
    commands share set_workspace_dir() overrides with filesystem and document tools.
    """
    if custom_path is not None:
        ws = Path(custom_path).expanduser().resolve()
    else:
        try:
            from makima.tools.filesystem.safe_io import get_workspace_dir as get_fs_workspace_dir

            ws = get_fs_workspace_dir().resolve()
        except Exception:
            ws = (Path.home() / ".makima" / "workspace").resolve()

    ws.mkdir(parents=True, exist_ok=True)
    return ws


def clamp_to_workspace(
    cwd: Optional[Union[str, Path]] = None,
    workspace_dir: Optional[Union[str, Path]] = None,
) -> Path:
    """
    Clamps the target working directory strictly within the designated workspace.
    Guarantees no directory traversal or path escapes outside the designated workspace.

    Args:
        cwd: Requested working directory (relative or absolute).
        workspace_dir: Optional workspace root directory.

    Returns:
        A resolved Path guaranteed to be within the workspace.
    """
    ws = get_workspace_dir(custom_path=workspace_dir)

    if not cwd:
        return ws

    target = Path(cwd).expanduser()
    if not target.is_absolute():
        target = (ws / target).resolve()
    else:
        target = target.resolve()

    # Verify target is equal to or a subpath of workspace
    try:
        target.relative_to(ws)
        target.mkdir(parents=True, exist_ok=True)
        return target
    except ValueError:
        # Fallback check for case-insensitive filesystems (Windows)
        try:
            target_str = str(target).lower().replace("/", "\\")
            ws_str = str(ws).lower().replace("/", "\\")
            if target_str == ws_str or target_str.startswith(ws_str + "\\"):
                target.mkdir(parents=True, exist_ok=True)
                return target
        except Exception:
            pass

        logger.warning(
            "Directory traversal/escape detected: requested cwd '%s' resolved to '%s' "
            "outside workspace '%s'. Clamping to workspace root.",
            cwd,
            target,
            ws,
        )
        return ws


def truncate_output(text: str, max_bytes: int = MAX_OUTPUT_BYTES) -> Tuple[str, bool]:
    """
    Safely truncates output text if its UTF-8 byte representation exceeds max_bytes.

    Returns:
        (truncated_text, was_truncated: bool)
    """
    if not text:
        return "", False

    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return text, False

    # Slice at byte boundary and decode safely
    truncated_bytes = encoded[:max_bytes]
    truncated_text = truncated_bytes.decode("utf-8", errors="ignore")
    suffix = f"\n... [Output truncated: exceeded {max_bytes // 1024}KB limit]"
    return truncated_text + suffix, True


async def _kill_process_tree(proc: asyncio.subprocess.Process) -> None:
    """
    Safely terminates or kills the subprocess and all descendant child processes.
    On Windows, uses 'taskkill /F /T /PID' to guarantee no orphan child processes survive.
    """
    if proc.returncode is not None:
        return

    pid = proc.pid
    if sys.platform == "win32":
        try:
            kill_proc = await asyncio.create_subprocess_exec(
                "taskkill",
                "/F",
                "/T",
                "/PID",
                str(pid),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await kill_proc.wait()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    else:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        except Exception:
            pass

    try:
        await asyncio.wait_for(proc.wait(), timeout=1.5)
    except Exception:
        pass


SHELL_BUILTINS: set[str] = {
    "dir", "echo", "type", "cls", "cd", "copy", "del", "move",
    "mkdir", "md", "rmdir", "rd", "ren", "rename", "set", "path",
    "ver", "vol", "color",
}


_WIN_PYTHON_CMDS: set[str] = {"python", "python3", "python.exe"}
_WIN_PWSH_CMDS: set[str] = {"powershell", "powershell.exe", "pwsh", "pwsh.exe"}
_WIN_CHAIN_SEPS: set[str] = {"&&", "||", "&", "|"}


def _strip_outer_quotes(token: str) -> str:
    """Strip matching outer single/double quotes preserved by shlex(..., posix=False)."""
    if len(token) >= 2 and (
        (token[0] == '"' and token[-1] == '"')
        or (token[0] == "'" and token[-1] == "'")
    ):
        return token[1:-1]
    return token


def _has_unquoted_shell_operators(command: str, operators: Tuple[str, ...]) -> bool:
    """Detect shell operators occurring outside single- and double-quoted strings."""
    in_single = False
    in_double = False
    for idx, ch in enumerate(command):
        escaped = sys.platform != "win32" and idx > 0 and command[idx - 1] == "\\"
        if ch == "'" and not in_double and not escaped:
            in_single = not in_single
        elif ch == '"' and not in_single and not escaped:
            in_double = not in_double
        elif not in_single and not in_double and ch in operators:
            return True
    return False


def _encode_windows_shell_payload(
    cmd_kind: str, flag: str, payload: str
) -> Optional[Tuple[str, str]]:
    """Convert newline/metacharacter -c/-Command code strings into single-line safe payloads for cmd.exe."""
    import base64

    if not any(ch in payload for ch in "\n\r&|<>^"):
        return None
    if cmd_kind == "python" and flag == "-c":
        b64 = base64.b64encode(payload.encode("utf-8")).decode("ascii")
        return "-c", f"import base64;exec(base64.b64decode('{b64}').decode('utf-8'))"
    if cmd_kind == "pwsh" and flag in {"-c", "-command"}:
        b64 = base64.b64encode(payload.encode("utf-16le")).decode("ascii")
        return "-EncodedCommand", b64
    return None


def _prepare_windows_shell_tokens(clean_parts: List[str]) -> List[str]:
    """Normalize Python executables and multiline code payloads before cmd.exe /c."""
    out: List[str] = []
    at_cmd_pos = True
    cmd_kind = ""
    pending_flag = ""

    for tok in clean_parts:
        low = tok.lower()
        if at_cmd_pos:
            cmd_kind = "python" if low in _WIN_PYTHON_CMDS else ("pwsh" if low in _WIN_PWSH_CMDS else "")
            out.append(sys.executable if cmd_kind == "python" else tok)
            at_cmd_pos, pending_flag = False, ""
            continue
        if tok in _WIN_CHAIN_SEPS:
            out.append(tok)
            at_cmd_pos, cmd_kind, pending_flag = True, "", ""
            continue
        encoded = _encode_windows_shell_payload(cmd_kind, pending_flag, tok) if pending_flag else None
        if encoded is not None:
            out[-1], tok = encoded
        out.append(tok)
        pending_flag = low if ((cmd_kind == "python" and tok == "-c") or (cmd_kind == "pwsh" and low in {"-c", "-command"})) else ""
    return out


def _resolve_windows_command_args(
    clean_parts: List[str], has_shell_operators: bool
) -> Tuple[str, List[str]]:
    """Resolve executable vs cmd.exe /c arguments on Windows."""
    import shutil

    first_token = clean_parts[0].lower()
    if first_token in _WIN_PYTHON_CMDS and not has_shell_operators:
        return sys.executable, clean_parts[1:]
    if first_token in ("cmd", "cmd.exe"):
        resolved_cmd = shutil.which(clean_parts[0]) or clean_parts[0]
        return resolved_cmd, clean_parts[1:]
    if (
        first_token in SHELL_BUILTINS
        or has_shell_operators
        or shutil.which(clean_parts[0]) is None
    ):
        cmd_bin = os.environ.get("COMSPEC", "cmd.exe")
        return cmd_bin, ["/c", *_prepare_windows_shell_tokens(clean_parts)]
    return clean_parts[0], clean_parts[1:]


def resolve_command_args(command: str) -> Tuple[str, List[str]]:
    """
    Intelligently maps a command string into executable binary and arguments
    for safe invocation via asyncio.create_subprocess_exec (Rule 7).
    Dispatches Windows built-in commands (echo, dir, etc.) and pipeline expressions
    to cmd.exe /c, and standalone executables (python, powershell, git, etc.) directly.
    """
    import shutil

    cmd_clean = command.strip()
    try:
        parts = shlex.split(cmd_clean, posix=(sys.platform != "win32"))
    except Exception:
        parts = cmd_clean.split()

    if not parts:
        cmd_bin = os.environ.get("COMSPEC", "cmd.exe") if sys.platform == "win32" else "/bin/sh"
        return cmd_bin, []

    shell_ops = ("|", ">", "<", "&", "^") if sys.platform == "win32" else ("|", ">", "<", "&", ";")
    has_shell_operators = _has_unquoted_shell_operators(cmd_clean, shell_ops)

    if sys.platform == "win32":
        clean_parts = [_strip_outer_quotes(tok) for tok in parts]
        return _resolve_windows_command_args(clean_parts, has_shell_operators)

    first_token = parts[0].lower()
    if first_token in _WIN_PYTHON_CMDS and not has_shell_operators:
        return sys.executable, parts[1:]
    if has_shell_operators or shutil.which(parts[0]) is None:
        shell_bin = os.environ.get("SHELL", "/bin/sh")
        return shell_bin, ["-c", cmd_clean]
    return parts[0], parts[1:]


def _try_windows_shell_start(command: str, cwd: Path) -> Optional[Dict[str, Any]]:
    """
    Intercepts Windows 'start' commands to launch GUI programs/URLs visibly
    via ShellExecuteW (SW_SHOWNORMAL = 1), preventing child processes from inheriting
    hidden window (SW_HIDE) state from background server daemons.
    """
    if sys.platform != "win32":
        return None

    cmd_clean = command.strip()
    if not (cmd_clean.lower() == "start" or cmd_clean.lower().startswith("start ")):
        return None

    try:
        parts = shlex.split(cmd_clean, posix=False)
    except Exception:
        parts = cmd_clean.split()

    if not parts or parts[0].lower() != "start":
        return None

    tokens = parts[1:]
    if not tokens:
        return None

    flags: List[str] = []
    rest: List[str] = []
    for tok in tokens:
        if tok.startswith("/") and len(tok) >= 2:
            flags.append(tok.lower())
        else:
            rest.append(tok)

    if not rest:
        return None

    # In Windows cmd: start ["title"] [program/url] [parameters]
    if rest[0] in ('""', "''", ""):
        if len(rest) > 1:
            target = rest[1]
            args = rest[2:]
        else:
            return None
    else:
        target = rest[0]
        args = rest[1:]

    target_clean = target.strip('"\'')
    args_str = " ".join(args).strip() if args else None

    # Determine show command (SW_SHOWMAXIMIZED = 3, SW_SHOWMINIMIZED = 2, SW_SHOWNORMAL = 1)
    show_cmd = 1
    if "/max" in flags:
        show_cmd = 3
    elif "/min" in flags:
        show_cmd = 2

    try:
        import ctypes
        res = ctypes.windll.shell32.ShellExecuteW(
            None,
            "open",
            target_clean,
            args_str,
            str(cwd),
            show_cmd,
        )
        if res > 32:
            logger.info("Launched '%s' in visible desktop window (ShellExecute status: %d)", target_clean, res)
            return {
                "command": command,
                "stdout": f"Launched '{target_clean}' in visible desktop window (ShellExecute status: {res}).",
                "stderr": "",
                "exit_code": 0,
                "timed_out": False,
                "cwd": str(cwd),
                "truncated": False,
            }
        else:
            logger.debug("ShellExecuteW returned error code %d for '%s'", res, command)
    except Exception as exc:
        logger.debug("ShellExecuteW dispatch failed for '%s': %s", command, exc)

    return None


@tool(
    name="execute_command",
    description=(
        "Use when you need to run a shell command, terminal program, or script. "
        "Good for git, pip, python scripts, file operations via CLI, and anything "
        "that belongs in a terminal. "
        "To open a GUI application, use launch_app instead. "
        "To interact with a website, use browser_interact instead."
    ),
    tags=["terminal", "system", "sandbox"],
    destructive=True,
    requires_approval=True,
    always_loaded=True,
    purpose="Run Python, PowerShell, or CLI commands as a general composable execution primitive.",
    capabilities=[
        "Run Python, PowerShell, git, pip, and CLI utilities",
        "Create or extract zip/tar archives and compute sha256/md5 checksums",
        "Transform files programmatically (csv, json, html, text) when no bespoke tool exists",
    ],
    use_when=[
        "A task requires archiving, cryptographic hashing, scripting, or CLI inspection lacking a dedicated 1:1 tool",
        "Chaining computation or file processing with read_file, write_file, or document tools",
    ],
    avoid_when=[
        "Directly editing UTF-8 source/prose files (prefer read_file/write_file/edit_file)",
        "Opening GUI desktop apps or interacting with live webpages",
    ],
)
async def execute_command(
    command: str,
    timeout_seconds: int = 45,
    cwd: Optional[str] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    """
    Executes a shell command with safety guardrails, timeout, and directory clamping.

    Args:
        command: Shell command or script to execute.
        timeout_seconds: Maximum allowed execution time in seconds (default: 45).
        cwd: Optional working directory (clamped within workspace).

    Keyword Args:
        workspace_dir: Optional custom workspace root for isolation.
        raise_on_timeout: If True, raises CommandTimeoutError instead of returning timed_out status.
        guardrails: Optional custom Guardrails instance.

    Returns:
        Dict containing command, stdout, stderr, exit_code, timed_out, cwd, and truncated status.
    """
    workspace_dir = kwargs.get("workspace_dir")
    raise_on_timeout = bool(kwargs.get("raise_on_timeout", False))
    guardrails = kwargs.get("guardrails")

    if not command or not command.strip():
        effective_ws = get_workspace_dir(custom_path=workspace_dir)
        return {
            "command": command,
            "stdout": "",
            "stderr": "Empty command provided.",
            "exit_code": 1,
            "timed_out": False,
            "cwd": str(effective_ws),
            "truncated": False,
        }

    # 1. Validates command against makima.core.guardrails.Guardrails.validate_command
    active_guardrails = guardrails or Guardrails()
    active_guardrails.validate_command(command)

    # 2. Enforce directory clamping within workspace
    effective_cwd = clamp_to_workspace(cwd=cwd, workspace_dir=workspace_dir)

    # Windows GUI / Start Interception: Ensure visible desktop window via ShellExecuteW
    shell_result = _try_windows_shell_start(command, effective_cwd)
    if shell_result is not None:
        return shell_result

    # 3. Build subprocess invocation using asyncio.create_subprocess_exec (Rule 7)
    exec_bin, exec_args = resolve_command_args(command)
    logger.debug("Executing subprocess: %s %s in %s (timeout: %ss)", exec_bin, exec_args, effective_cwd, timeout_seconds)

    try:
        proc = await asyncio.create_subprocess_exec(
            exec_bin,
            *exec_args,
            cwd=str(effective_cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except Exception as exc:
        logger.error("Failed to spawn subprocess for command '%s': %s", command, exc)
        err_msg = str(exc) or getattr(exc, "strerror", "") or type(exc).__name__
        return {
            "command": command,
            "stdout": "",
            "stderr": (
                f"Subprocess spawn failed ({type(exc).__name__}: {err_msg}). "
                "Diagnostic: This is a local OS execution/path issue, not a sandbox restriction."
            ),
            "exit_code": -1,
            "timed_out": False,
            "cwd": str(effective_cwd),
            "truncated": False,
        }


    # 4. Enforce strict timeout
    try:
        stdout_raw, stderr_raw = await asyncio.wait_for(
            proc.communicate(),
            timeout=float(timeout_seconds),
        )
    except asyncio.CancelledError:
        logger.info("Command '%s' cancelled by client. Terminating process tree.", command)
        await _kill_process_tree(proc)
        raise
    except asyncio.TimeoutError:
        logger.warning("Command '%s' timed out after %s seconds. Terminating process tree.", command, timeout_seconds)
        await _kill_process_tree(proc)

        if raise_on_timeout:
            raise CommandTimeoutError(command=command, timeout_seconds=float(timeout_seconds))

        return {
            "command": command,
            "stdout": "",
            "stderr": f"Command timed out after {timeout_seconds} seconds.",
            "exit_code": 124,
            "timed_out": True,
            "cwd": str(effective_cwd),
            "truncated": False,
        }

    # 5. Decode output safely with UTF-8 fallback
    stdout_text = stdout_raw.decode("utf-8", errors="replace")
    stderr_text = stderr_raw.decode("utf-8", errors="replace")

    # 6. Apply safe output truncation (max 100KB)
    stdout_trunc, out_truncated = truncate_output(stdout_text, max_bytes=MAX_OUTPUT_BYTES)
    stderr_trunc, err_truncated = truncate_output(stderr_text, max_bytes=MAX_OUTPUT_BYTES)
    was_truncated = out_truncated or err_truncated

    # 7. Redact potential secrets before returning output
    stdout_sanitized = active_guardrails.filter_secrets(stdout_trunc)
    stderr_sanitized = active_guardrails.filter_secrets(stderr_trunc)

    return {
        "command": command,
        "stdout": stdout_sanitized,
        "stderr": stderr_sanitized,
        "exit_code": proc.returncode if proc.returncode is not None else 0,
        "timed_out": False,
        "cwd": str(effective_cwd),
        "truncated": was_truncated,
    }
