"""
Makima v2 — Native OS Clipboard Management Tools.
Provides hardware-level reading, writing, and clearing of the system clipboard.
Uses pywin32 win32clipboard / Win32 ctypes with cross-platform fallback.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import os
import subprocess
from typing import Any, Dict, Optional, Tuple

from makima.tools.registry import tool

logger = logging.getLogger(__name__)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

_WIN32_CLIPBOARD_APIS: Optional[Tuple[Any, Any]] = None


def _get_win32_clipboard_apis() -> Tuple[Any, Any]:
    """
    Create dedicated WinDLL handles with explicit 64-bit-safe argtypes and restype
    so global ctypes.windll.kernel32/user32 prototypes are never mutated.
    """
    global _WIN32_CLIPBOARD_APIS
    if _WIN32_CLIPBOARD_APIS is None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = wintypes.BOOL
        user32.EmptyClipboard.argtypes = []
        user32.EmptyClipboard.restype = wintypes.BOOL
        user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = wintypes.HANDLE
        user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        user32.SetClipboardData.restype = wintypes.HANDLE

        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalUnlock.restype = wintypes.BOOL
        kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalFree.restype = wintypes.HGLOBAL

        _WIN32_CLIPBOARD_APIS = (user32, kernel32)
    return _WIN32_CLIPBOARD_APIS


def _open_clipboard_win32():
    """Context manager or helper for Win32 clipboard access."""
    try:
        import win32clipboard
        import win32con

        return win32clipboard, win32con
    except ImportError:
        return None, None


@tool(
    name="get_clipboard_text",
    description="Read the current text content from the local operating system clipboard.",
    tags=["desktop", "clipboard", "os"],
    purpose="Retrieve text previously copied by the user or an application.",
    capabilities=["Read Unicode text from the system clipboard safely."],
    side_effect="Read-only; does not alter clipboard contents.",
)
def get_clipboard_text() -> Dict[str, Any]:
    """
    Read text from the system clipboard.

    Returns:
        Dictionary with success status, text content, and character count.
    """
    # Strategy 1: pywin32 win32clipboard
    wcb, wcon = _open_clipboard_win32()
    if wcb and wcon:
        try:
            wcb.OpenClipboard()
            try:
                if wcb.IsClipboardFormatAvailable(wcon.CF_UNICODETEXT):
                    data = wcb.GetClipboardData(wcon.CF_UNICODETEXT)
                    text = str(data) if data is not None else ""
                    return {
                        "success": True,
                        "text": text,
                        "length": len(text),
                        "empty": len(text) == 0,
                    }
                elif wcb.IsClipboardFormatAvailable(wcon.CF_TEXT):
                    data = wcb.GetClipboardData(wcon.CF_TEXT)
                    text = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else str(data or "")
                    return {
                        "success": True,
                        "text": text,
                        "length": len(text),
                        "empty": len(text) == 0,
                    }
                else:
                    return {
                        "success": True,
                        "text": "",
                        "length": 0,
                        "empty": True,
                        "note": "Clipboard contains non-text data (e.g. image, file list).",
                    }
            finally:
                wcb.CloseClipboard()
        except Exception as exc:
            logger.debug("win32clipboard failed: %s, trying ctypes", exc)

    # Strategy 2: ctypes Win32 (explicit Win64-safe c_void_p + wstring_at)
    if os.name == "nt" and hasattr(ctypes, "WinDLL"):
        try:
            user32, kernel32 = _get_win32_clipboard_apis()
            if user32.OpenClipboard(None):
                try:
                    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                        return {
                            "success": True,
                            "text": "",
                            "length": 0,
                            "empty": True,
                        }
                    handle = user32.GetClipboardData(CF_UNICODETEXT)
                    if handle:
                        ptr = kernel32.GlobalLock(handle)
                        if ptr:
                            try:
                                text = ctypes.wstring_at(ptr)
                            finally:
                                kernel32.GlobalUnlock(handle)
                            return {
                                "success": True,
                                "text": text,
                                "length": len(text),
                                "empty": len(text) == 0,
                            }
                    else:
                        return {
                            "success": True,
                            "text": "",
                            "length": 0,
                            "empty": True,
                        }
                finally:
                    user32.CloseClipboard()
        except Exception as exc:
            logger.debug("ctypes clipboard reading failed: %s", exc)

    # Strategy 3: PowerShell (Windows) or platform utility
    if os.name == "nt":
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if res.returncode == 0:
                txt = res.stdout.rstrip("\r\n")
                return {
                    "success": True,
                    "text": txt,
                    "length": len(txt),
                    "empty": len(txt) == 0,
                }
        except Exception as exc:
            logger.debug("PowerShell Get-Clipboard failed: %s", exc)
    else:
        # Linux/Unix fallback
        for cmd in [["xclip", "-o", "-selection", "clipboard"], ["wl-paste"], ["pbpaste"]]:
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=2)
                if res.returncode == 0:
                    return {
                        "success": True,
                        "text": res.stdout,
                        "length": len(res.stdout),
                        "empty": len(res.stdout) == 0,
                    }
            except Exception:
                continue

    return {
        "success": False,
        "error": "Unable to access system clipboard in current environment.",
    }


@tool(
    name="set_clipboard_text",
    description="Set or copy text into the local operating system clipboard.",
    tags=["desktop", "clipboard", "os"],
    purpose="Copy text programmatically to the OS clipboard for pasting into other apps.",
    capabilities=["Write Unicode text into the system clipboard."],
    side_effect="Overwrites the current system clipboard text.",
)
def set_clipboard_text(text: str) -> Dict[str, Any]:
    """
    Write text to the system clipboard.

    Args:
        text: The string to place onto the clipboard.

    Returns:
        Dictionary reporting success and character count.
    """
    if not isinstance(text, str):
        text = str(text)

    # Strategy 1: pywin32 win32clipboard
    wcb, wcon = _open_clipboard_win32()
    if wcb and wcon:
        try:
            wcb.OpenClipboard()
            try:
                wcb.EmptyClipboard()
                wcb.SetClipboardData(wcon.CF_UNICODETEXT, text)
                return {
                    "success": True,
                    "chars_copied": len(text),
                    "message": f"Successfully copied {len(text)} character(s) to clipboard.",
                }
            finally:
                wcb.CloseClipboard()
        except Exception as exc:
            logger.debug("win32clipboard write failed: %s, trying ctypes", exc)

    # Strategy 2: ctypes Win32
    if os.name == "nt" and hasattr(ctypes, "WinDLL"):
        h_mem = None
        owned_by_os = False
        try:
            user32, kernel32 = _get_win32_clipboard_apis()
            buf = text.encode("utf-16le") + b"\x00\x00"
            h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(buf))
            if h_mem:
                p_mem = kernel32.GlobalLock(h_mem)
                if p_mem:
                    try:
                        ctypes.memmove(p_mem, buf, len(buf))
                    finally:
                        kernel32.GlobalUnlock(h_mem)
                    if user32.OpenClipboard(None):
                        try:
                            user32.EmptyClipboard()
                            if user32.SetClipboardData(CF_UNICODETEXT, h_mem):
                                owned_by_os = True
                                return {
                                    "success": True,
                                    "chars_copied": len(text),
                                    "message": f"Successfully copied {len(text)} character(s) to clipboard.",
                                }
                        finally:
                            user32.CloseClipboard()
        except Exception as exc:
            logger.debug("ctypes clipboard writing failed: %s", exc)
        finally:
            if h_mem and not owned_by_os:
                try:
                    _, kernel32 = _get_win32_clipboard_apis()
                    kernel32.GlobalFree(h_mem)
                except Exception:
                    pass

    # Strategy 3: PowerShell (Windows) or platform utility
    if os.name == "nt":
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Set-Clipboard", "-Value", "$input"],
                input=text,
                text=True,
                capture_output=True,
                timeout=3,
            )
            if res.returncode == 0:
                return {
                    "success": True,
                    "chars_copied": len(text),
                    "message": f"Successfully copied {len(text)} character(s) to clipboard.",
                }
        except Exception as exc:
            logger.debug("PowerShell Set-Clipboard failed: %s", exc)
    else:
        # Linux/Unix fallback
        for cmd in [["xclip", "-selection", "clipboard"], ["wl-copy"], ["pbcopy"]]:
            try:
                res = subprocess.run(cmd, input=text, text=True, capture_output=True, timeout=2)
                if res.returncode == 0:
                    return {
                        "success": True,
                        "chars_copied": len(text),
                        "message": f"Successfully copied {len(text)} character(s) to clipboard.",
                    }
            except Exception:
                continue

    return {
        "success": False,
        "error": "Unable to write to system clipboard in current environment.",
    }


@tool(
    name="clear_clipboard",
    description="Clear all content currently stored on the local system clipboard.",
    tags=["desktop", "clipboard", "os"],
    purpose="Wipe sensitive data or reset the system clipboard.",
    side_effect="Empties the system clipboard.",
)
def clear_clipboard() -> Dict[str, Any]:
    """
    Clear the system clipboard.

    Returns:
        Dictionary indicating clear operation status.
    """
    return set_clipboard_text("")
