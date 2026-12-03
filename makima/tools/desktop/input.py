"""Windows desktop input tools backed by the Win32 SendInput API."""

from __future__ import annotations

import ctypes
import logging
import struct
import sys
import time
from dataclasses import dataclass
from ctypes import wintypes
from typing import Any, Literal, Optional

import win32con

from makima.tools.registry import tool

logger = logging.getLogger(__name__)
user32 = getattr(ctypes, "windll", None).user32 if hasattr(ctypes, "windll") else None


def ensure_process_dpi_aware() -> bool:
    """
    Ensures the Python process is per-monitor DPI aware on Windows.
    Prevents coordinate drift and mismatch between screen captures and mouse input synthesis.
    Reference: 'Windows 125%-200% scaling split logical from physical pixels; call SetProcessDpiAwareness(2)'
    """
    if sys.platform != "win32":
        return False
    try:
        if hasattr(ctypes, "windll"):
            if hasattr(ctypes.windll, "shcore") and hasattr(ctypes.windll.shcore, "SetProcessDpiAwareness"):
                return ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0
            if hasattr(ctypes.windll, "user32") and hasattr(ctypes.windll.user32, "SetProcessDPIAware"):
                return bool(ctypes.windll.user32.SetProcessDPIAware())
    except Exception as exc:
        logger.debug("DPI awareness initialization notice: %s", exc)
    return False


ensure_process_dpi_aware()

# ---------------------------------------------------------------------------
# Win32 C Structure Definitions for SendInput
# ---------------------------------------------------------------------------

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
INPUT_HARDWARE = 2

# Mouse flags
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_ABSOLUTE = 0x8000

# Keyboard flags
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

WHEEL_DELTA = 120


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_ulonglong),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_ulonglong),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTunion(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUTunion),
    ]


# ---------------------------------------------------------------------------
# Virtual Key Code Mapping
# ---------------------------------------------------------------------------

KEY_MAP: dict[str, int] = {
    "enter": win32con.VK_RETURN,
    "return": win32con.VK_RETURN,
    "esc": win32con.VK_ESCAPE,
    "escape": win32con.VK_ESCAPE,
    "backspace": win32con.VK_BACK,
    "tab": win32con.VK_TAB,
    "space": win32con.VK_SPACE,
    "ctrl": win32con.VK_CONTROL,
    "control": win32con.VK_CONTROL,
    "alt": win32con.VK_MENU,
    "shift": win32con.VK_SHIFT,
    "win": win32con.VK_LWIN,
    "windows": win32con.VK_LWIN,
    "meta": win32con.VK_LWIN,
    "up": win32con.VK_UP,
    "down": win32con.VK_DOWN,
    "left": win32con.VK_LEFT,
    "right": win32con.VK_RIGHT,
    "delete": win32con.VK_DELETE,
    "del": win32con.VK_DELETE,
    "insert": win32con.VK_INSERT,
    "home": win32con.VK_HOME,
    "end": win32con.VK_END,
    "pageup": win32con.VK_PRIOR,
    "pagedown": win32con.VK_NEXT,
    "capslock": win32con.VK_CAPITAL,
    "printscreen": win32con.VK_SNAPSHOT,
    "f1": win32con.VK_F1,
    "f2": win32con.VK_F2,
    "f3": win32con.VK_F3,
    "f4": win32con.VK_F4,
    "f5": win32con.VK_F5,
    "f6": win32con.VK_F6,
    "f7": win32con.VK_F7,
    "f8": win32con.VK_F8,
    "f9": win32con.VK_F9,
    "f10": win32con.VK_F10,
    "f11": win32con.VK_F11,
    "f12": win32con.VK_F12,
}


def _send_inputs(inputs: list[INPUT]) -> int:
    """Submit input events once and return the count accepted by Windows."""
    if not inputs or not user32:
        return 0
    n = len(inputs)
    arr = (INPUT * n)(*inputs)
    return max(0, min(int(user32.SendInput(n, arr, ctypes.sizeof(INPUT))), n))


@dataclass(frozen=True)
class _InputDispatch:
    requested: int
    accepted: int
    release_requested: int = 0
    release_accepted: int = 0

    @property
    def success(self) -> bool:
        return self.accepted == self.requested


def _release_events_for(inputs: list[INPUT]) -> list[INPUT]:
    """Build key/button up events for presses present in an accepted event prefix."""
    held: list[tuple[tuple[int, ...], INPUT]] = []
    mouse_pairs = {
        MOUSEEVENTF_LEFTDOWN: MOUSEEVENTF_LEFTUP,
        MOUSEEVENTF_RIGHTDOWN: MOUSEEVENTF_RIGHTUP,
        MOUSEEVENTF_MIDDLEDOWN: MOUSEEVENTF_MIDDLEUP,
    }
    mouse_releases = {up: down for down, up in mouse_pairs.items()}

    for event in inputs:
        if event.type == INPUT_MOUSE:
            flags = int(event.union.mi.dwFlags)
            if flags in mouse_pairs:
                release = INPUT(type=INPUT_MOUSE)
                release.union.mi = MOUSEINPUT(
                    dx=0, dy=0, mouseData=0, dwFlags=mouse_pairs[flags], time=0, dwExtraInfo=0
                )
                held.append(((INPUT_MOUSE, flags), release))
            elif flags in mouse_releases:
                token = (INPUT_MOUSE, mouse_releases[flags])
                for idx in range(len(held) - 1, -1, -1):
                    if held[idx][0] == token:
                        held.pop(idx)
                        break
        elif event.type == INPUT_KEYBOARD:
            key = event.union.ki
            identity = (INPUT_KEYBOARD, int(key.wVk), int(key.wScan), int(key.dwFlags & ~KEYEVENTF_KEYUP))
            if key.dwFlags & KEYEVENTF_KEYUP:
                for idx in range(len(held) - 1, -1, -1):
                    if held[idx][0] == identity:
                        held.pop(idx)
                        break
            else:
                release = INPUT(type=INPUT_KEYBOARD)
                release.union.ki = KEYBDINPUT(
                    wVk=key.wVk,
                    wScan=key.wScan,
                    dwFlags=key.dwFlags | KEYEVENTF_KEYUP,
                    time=0,
                    dwExtraInfo=0,
                )
                held.append((identity, release))

    return [release for _, release in reversed(held)]


def _dispatch_inputs(inputs: list[INPUT]) -> _InputDispatch:
    """Send an event batch once and best-effort release presses from a partial prefix."""
    accepted = _send_inputs(inputs)
    release_events = _release_events_for(inputs[:accepted]) if accepted < len(inputs) else []
    released = _send_inputs(release_events)
    return _InputDispatch(
        requested=len(inputs),
        accepted=accepted,
        release_requested=len(release_events),
        release_accepted=released,
    )


def _dispatch_fields(result: _InputDispatch) -> dict[str, int]:
    fields = {
        "events_requested": result.requested,
        "events_dispatched": result.accepted,
    }
    if result.release_requested:
        fields["release_events_requested"] = result.release_requested
        fields["release_events_dispatched"] = result.release_accepted
    return fields


def _dispatch_error(result: _InputDispatch) -> str:
    detail = f"Windows accepted {result.accepted} of {result.requested} requested input events."
    if result.release_requested:
        detail += (
            f" Makima attempted to release {result.release_requested} held input(s); "
            f"Windows accepted {result.release_accepted}."
        )
    return detail + " The action may have been partially applied."


def _get_active_window_info(target_hwnd: Optional[int] = None) -> str:
    """Helper to retrieve foreground window title or process name without throwing exceptions."""
    try:
        from makima.tools.os.windows import _open_interactive_desktop
        import win32gui
        import win32process
        import psutil

        if target_hwnd and win32gui.IsWindow(target_hwnd):
            t = win32gui.GetWindowText(target_hwnd).strip()
            if t:
                return t

        with _open_interactive_desktop():
            fg = win32gui.GetForegroundWindow()
            if fg and win32gui.IsWindow(fg):
                title = win32gui.GetWindowText(fg).strip()
                if title:
                    return title
                # Fallback to process name if window has no title bar text
                _, pid = win32process.GetWindowThreadProcessId(fg)
                if pid:
                    proc = psutil.Process(pid)
                    return proc.name()
    except Exception:
        pass
    return ""


# ---------------------------------------------------------------------------
# Public Desktop Input Tools
# ---------------------------------------------------------------------------


@tool(
    name="get_cursor_position",
    description="Get current physical screen coordinates (X, Y) of the mouse cursor.",
    tags=["desktop", "input", "mouse"],
    fallback_for="computer_use",
    domain="desktop",
    action="read",
    target="cursor_position",
    read_only=True,
)
def get_cursor_position() -> dict[str, int]:
    """Returns the current mouse cursor coordinates."""
    if not user32:
        return {"x": 0, "y": 0}
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return {"x": int(pt.x), "y": int(pt.y)}


@tool(
    name="mouse_move",
    description="Move the mouse cursor to specific physical screen coordinates (X, Y). Supports smooth multi-step motion.",
    tags=["desktop", "input", "mouse"],
    fallback_for="computer_use",
    domain="desktop",
    action="control",
    target="mouse_cursor",
    side_effect="Moves the physical mouse cursor without clicking.",
)
def mouse_move(
    x: int,
    y: int,
    smooth: bool = False,
    steps: int = 5,
) -> dict[str, Any]:
    """
    Moves mouse cursor to target screen coordinates.

    Args:
        x: Horizontal screen pixel coordinate.
        y: Vertical screen pixel coordinate.
        smooth: Whether to interpolate movement smoothly.
        steps: Number of interpolation steps if smooth is True.
    """
    try:
        curr = get_cursor_position()
        curr_x, curr_y = curr["x"], curr["y"]

        if smooth and steps > 1:
            for i in range(1, steps + 1):
                ix = int(curr_x + (x - curr_x) * (i / steps))
                iy = int(curr_y + (y - curr_y) * (i / steps))
                if not user32 or not user32.SetCursorPos(ix, iy):
                    return {
                        "success": False,
                        "target": {"x": x, "y": y},
                        "actual": get_cursor_position(),
                        "error": f"Windows rejected cursor movement at step {i} of {steps}.",
                    }
                time.sleep(0.005)
        else:
            if not user32 or not user32.SetCursorPos(int(x), int(y)):
                return {
                    "success": False,
                    "target": {"x": x, "y": y},
                    "actual": get_cursor_position(),
                    "error": "Windows rejected cursor movement.",
                }

        final_pos = get_cursor_position()
        return {
            "success": True,
            "target": {"x": x, "y": y},
            "actual": final_pos,
        }
    except Exception as exc:
        logger.exception("Failed moving mouse: %s", exc)
        return {"success": False, "error": str(exc)}


@tool(
    name="mouse_click",
    description="Perform a mouse click (single, double, triple, right, middle) at optional coordinates or current cursor location. Success means Windows accepted the requested input events; it does not confirm the target application acted on them.",
    tags=["desktop", "input", "mouse"],
    fallback_for="computer_use",
    domain="desktop",
    action="control",
    target="mouse_button",
    side_effect="Clicks the physical mouse at the requested target.",
)
def mouse_click(
    x: int | None = None,
    y: int | None = None,
    button: Literal["left", "right", "middle"] = "left",
    click_type: Literal["single", "double", "triple"] = "single",
) -> dict[str, Any]:
    """
    Clicks the mouse.

    Args:
        x: Optional horizontal screen coordinate. If omitted, clicks at current position.
        y: Optional vertical screen coordinate. If omitted, clicks at current position.
        button: Mouse button ('left', 'right', 'middle').
        click_type: Click repetition ('single', 'double', 'triple').
    """
    try:
        if x is not None and y is not None:
            if not user32 or not user32.SetCursorPos(int(x), int(y)):
                return {
                    "success": False,
                    "events_requested": 0,
                    "events_dispatched": 0,
                    "error": "Windows rejected cursor positioning before the click.",
                }
            time.sleep(0.01)

        btn_norm = button.strip().lower()
        if btn_norm == "right":
            down_flag, up_flag = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
        elif btn_norm == "middle":
            down_flag, up_flag = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
        else:
            down_flag, up_flag = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP

        reps = 1
        if click_type == "double":
            reps = 2
        elif click_type == "triple":
            reps = 3

        inputs: list[INPUT] = []
        for _ in range(reps):
            inp_down = INPUT(type=INPUT_MOUSE)
            inp_down.union.mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=down_flag, time=0, dwExtraInfo=0)
            inp_up = INPUT(type=INPUT_MOUSE)
            inp_up.union.mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=up_flag, time=0, dwExtraInfo=0)
            inputs.extend([inp_down, inp_up])

        dispatch = _dispatch_inputs(inputs)
        pos = get_cursor_position()
        result = {
            "success": dispatch.success,
            "button": btn_norm,
            "click_type": click_type,
            "coordinates": pos,
            "active_window": _get_active_window_info(),
            **_dispatch_fields(dispatch),
        }
        if not dispatch.success:
            result["error"] = _dispatch_error(dispatch)
        return result
    except Exception as exc:
        logger.exception("Failed mouse click: %s", exc)
        return {"success": False, "error": str(exc)}


@tool(
    name="mouse_drag",
    description="Drag and drop the mouse from start coordinates to end coordinates. Success means Windows accepted the requested input events; it does not confirm the target application acted on them.",
    tags=["desktop", "input", "mouse"],
    fallback_for="computer_use",
    domain="desktop",
    action="control",
    target="mouse_drag",
    side_effect="Drags the physical mouse between two screen coordinates.",
)
def mouse_drag(
    start_x: int,
    start_y: int,
    end_x: int,
    end_y: int,
    button: Literal["left", "right"] = "left",
    steps: int = 10,
) -> dict[str, Any]:
    """Performs a smooth mouse drag-and-drop operation."""
    if steps < 1:
        return {"success": False, "error": "Drag steps must be at least 1."}

    button_norm = button.strip().lower()
    if button_norm not in ("left", "right"):
        return {"success": False, "error": f"Unsupported drag button: {button}."}

    down_flag = MOUSEEVENTF_RIGHTDOWN if button_norm == "right" else MOUSEEVENTF_LEFTDOWN
    up_flag = MOUSEEVENTF_RIGHTUP if button_norm == "right" else MOUSEEVENTF_LEFTUP
    inp_down = INPUT(type=INPUT_MOUSE)
    inp_down.union.mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=down_flag, time=0, dwExtraInfo=0)
    inp_up = INPUT(type=INPUT_MOUSE)
    inp_up.union.mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=up_flag, time=0, dwExtraInfo=0)

    events_requested = 0
    events_dispatched = 0
    movement_steps_dispatched = 0
    pressed = False
    recovery_accepted = 0
    recovery_requested = 0

    def fail(error: str, *, release_attempted: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "success": False,
            "start": {"x": start_x, "y": start_y},
            "end": {"x": end_x, "y": end_y},
            "button": button_norm,
            "events_requested": events_requested,
            "events_dispatched": events_dispatched,
            "movement_steps_requested": steps,
            "movement_steps_dispatched": movement_steps_dispatched,
            "error": error,
        }
        if release_attempted or recovery_requested:
            result["release_events_requested"] = recovery_requested
            result["release_events_dispatched"] = recovery_accepted
        return result

    try:
        if not user32 or not user32.SetCursorPos(int(start_x), int(start_y)):
            return fail("Windows rejected cursor positioning at the start of the drag.")
        time.sleep(0.02)

        events_requested += 1
        down_accepted = _send_inputs([inp_down])
        events_dispatched += down_accepted
        if down_accepted != 1:
            return fail("Windows did not accept the drag button press.")
        pressed = True
        time.sleep(0.02)

        for i in range(1, steps + 1):
            ix = int(start_x + (end_x - start_x) * (i / steps))
            iy = int(start_y + (end_y - start_y) * (i / steps))
            if not user32.SetCursorPos(ix, iy):
                recovery_requested += 1
                recovery_accepted = _send_inputs([inp_up])
                pressed = recovery_accepted != 1
                if pressed:
                    recovery_requested += 1
                    retry_accepted = _send_inputs([inp_up])
                    recovery_accepted += retry_accepted
                    pressed = retry_accepted != 1
                return fail(f"Windows rejected cursor movement at drag step {i} of {steps}.", release_attempted=True)
            movement_steps_dispatched += 1
            time.sleep(0.01)

        events_requested += 1
        release_accepted = _send_inputs([inp_up])
        events_dispatched += release_accepted
        pressed = release_accepted != 1
        if pressed:
            recovery_requested += 1
            retry_accepted = _send_inputs([inp_up])
            recovery_accepted = retry_accepted
            pressed = retry_accepted != 1

        result = {
            "success": release_accepted == 1,
            "start": {"x": start_x, "y": start_y},
            "end": {"x": end_x, "y": end_y},
            "button": button_norm,
            "active_window": _get_active_window_info(),
            "events_requested": events_requested,
            "events_dispatched": events_dispatched,
            "movement_steps_requested": steps,
            "movement_steps_dispatched": movement_steps_dispatched,
        }
        if pressed or release_accepted != 1:
            result["release_events_requested"] = recovery_requested
            result["release_events_dispatched"] = recovery_accepted
            result["error"] = "Windows did not accept the drag release event on the first attempt."
        return result
    except Exception as exc:
        logger.exception("Failed mouse drag: %s", exc)
        if pressed:
            recovery_requested += 1
            recovery_accepted = _send_inputs([inp_up])
        return fail(str(exc), release_attempted=pressed)


@tool(
    name="mouse_scroll",
    description="Scroll the mouse wheel vertically or horizontally. Success means Windows accepted the requested input event; it does not confirm the target application acted on it.",
    tags=["desktop", "input", "mouse"],
    fallback_for="computer_use",
    domain="desktop",
    action="control",
    target="mouse_wheel",
    side_effect="Scrolls the physical mouse wheel.",
)
def mouse_scroll(
    clicks: int,
    direction: Literal["vertical", "horizontal"] = "vertical",
) -> dict[str, Any]:
    """
    Scrolls the mouse wheel.

    Args:
        clicks: Positive for scrolling up/forward, negative for down/backward.
        direction: 'vertical' or 'horizontal'.
    """
    try:
        flag = MOUSEEVENTF_HWHEEL if direction.lower() == "horizontal" else MOUSEEVENTF_WHEEL
        delta = int(clicks * WHEEL_DELTA)

        inp = INPUT(type=INPUT_MOUSE)
        inp.union.mi = MOUSEINPUT(dx=0, dy=0, mouseData=delta, dwFlags=flag, time=0, dwExtraInfo=0)
        dispatch = _dispatch_inputs([inp])
        result = {
            "success": dispatch.success,
            "clicks": clicks,
            "direction": direction,
            "wheel_delta": delta,
            "active_window": _get_active_window_info(),
            **_dispatch_fields(dispatch),
        }
        if not dispatch.success:
            result["error"] = _dispatch_error(dispatch)
        return result
    except Exception as exc:
        logger.exception("Failed mouse scroll: %s", exc)
        return {"success": False, "error": str(exc)}


@tool(
    name="keyboard_type",
    description="Type text into the active foreground window or target application using Win32 Unicode keystrokes. Supports international characters, symbols, and emojis. Success means Windows accepted all requested input events; it does not confirm the target application processed them.",
    tags=["desktop", "input", "keyboard"],
    fallback_for="computer_use",
    domain="desktop",
    action="update",
    target="focused_window_text",
    side_effect="Types text into the targeted foreground window.",
)
def keyboard_type(
    text: str,
    delay_ms: float = 0.0,
    title_query: str | None = None,
    hwnd: int | None = None,
) -> dict[str, Any]:
    """
    Types text using KEYEVENTF_UNICODE.

    Args:
        text: String of text to type.
        delay_ms: Optional millisecond delay between keystrokes.
        title_query: Optional window title to target.
        hwnd: Optional window HWND to target.
    """
    try:
        target_hwnd = None
        if title_query or hwnd:
            try:
                from makima.tools.os.windows import _find_target_window, focus_window
                target_hwnd, _, _ = _find_target_window(title_query=title_query, hwnd=hwnd)
                if target_hwnd:
                    focus_window(hwnd=target_hwnd)
                    time.sleep(0.1)
            except Exception:
                pass

        chars_typed = 0
        events_requested = 0
        events_dispatched = 0
        release_events_requested = 0
        release_events_dispatched = 0
        for char in text:
            # Encode to UTF-16-LE so BMP characters produce 1 WORD and astral
            # characters (e.g. emojis > U+FFFF) produce surrogate pair WORDs cleanly.
            utf16_bytes = char.encode("utf-16-le")
            code_units = struct.unpack(f"<{len(utf16_bytes) // 2}H", utf16_bytes)
            inputs: list[INPUT] = []
            for unit in code_units:
                inp_down = INPUT(type=INPUT_KEYBOARD)
                inp_down.union.ki = KEYBDINPUT(
                    wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0
                )

                inp_up = INPUT(type=INPUT_KEYBOARD)
                inp_up.union.ki = KEYBDINPUT(
                    wVk=0,
                    wScan=unit,
                    dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                    time=0,
                    dwExtraInfo=0,
                )
                inputs.extend([inp_down, inp_up])

            dispatch = _dispatch_inputs(inputs)
            events_requested += dispatch.requested
            events_dispatched += dispatch.accepted
            release_events_requested += dispatch.release_requested
            release_events_dispatched += dispatch.release_accepted
            if not dispatch.success:
                result = {
                    "success": False,
                    "chars_typed": chars_typed,
                    "text_length": len(text),
                    "active_window": _get_active_window_info(target_hwnd),
                    "events_requested": events_requested,
                    "events_dispatched": events_dispatched,
                    "error": _dispatch_error(dispatch),
                }
                if release_events_requested:
                    result["release_events_requested"] = release_events_requested
                    result["release_events_dispatched"] = release_events_dispatched
                return result
            chars_typed += 1

            if delay_ms > 0:
                time.sleep(delay_ms / 1000.0)

        result = {
            "success": True,
            "chars_typed": chars_typed,
            "text_length": len(text),
            "active_window": _get_active_window_info(target_hwnd),
            "events_requested": events_requested,
            "events_dispatched": events_dispatched,
        }
        if release_events_requested:
            result["release_events_requested"] = release_events_requested
            result["release_events_dispatched"] = release_events_dispatched
        return result
    except Exception as exc:
        logger.exception("Failed typing text: %s", exc)
        return {"success": False, "error": str(exc)}


@tool(
    name="keyboard_hotkey",
    description="Press a combination or chord of keys simultaneously (e.g. ['ctrl', 's'], ['alt', 'tab'], ['ctrl', 'shift', 'esc'], ['win', 'r']). Success means Windows accepted all requested input events; it does not confirm the target application processed them.",
    tags=["desktop", "input", "keyboard"],
    fallback_for="computer_use",
    domain="desktop",
    action="control",
    target="focused_window_keyboard",
    side_effect="Sends a keyboard shortcut to the targeted foreground window.",
)
def keyboard_hotkey(
    keys: list[str],
    title_query: Optional[str] = None,
    hwnd: Optional[int] = None,
) -> dict[str, Any]:
    """
    Executes a keyboard hotkey combination.

    Args:
        keys: List of key names to press in order, then release in reverse order.
        title_query: Optional substring or exact title of window to focus before hotkey.
        hwnd: Optional explicit window handle to focus before hotkey.
    """
    try:
        if not keys:
            return {"success": False, "error": "At least one key is required for a hotkey."}

        target_hwnd = hwnd
        if not target_hwnd and title_query:
            try:
                from makima.tools.os.windows import _find_target_window, focus_window
                target_hwnd, _, _ = _find_target_window(title_query=title_query, hwnd=hwnd)
                if target_hwnd:
                    focus_window(hwnd=target_hwnd)
                    time.sleep(0.05)
            except Exception:
                pass

        vk_codes: list[int] = []
        for k in keys:
            norm = k.strip().lower()
            if norm in KEY_MAP:
                vk_codes.append(KEY_MAP[norm])
            elif len(norm) == 1:
                # Character key: get virtual key code via VkKeyScanW or ord(upper)
                if not user32:
                    return {"success": False, "error": "Windows keyboard input is unavailable."}
                char_vk = user32.VkKeyScanW(ord(norm)) & 0xFF
                if char_vk > 0:
                    vk_codes.append(char_vk)
                else:
                    vk_codes.append(ord(norm.upper()))
            else:
                return {"success": False, "error": f"Unknown key in chord: '{k}'"}

        downs: list[INPUT] = []
        for vk in vk_codes:
            inp = INPUT(type=INPUT_KEYBOARD)
            inp.union.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)
            downs.append(inp)
        ups: list[INPUT] = []
        for vk in reversed(vk_codes):
            inp = INPUT(type=INPUT_KEYBOARD)
            inp.union.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
            ups.append(inp)

        down_dispatch = _dispatch_inputs(downs)
        if not down_dispatch.success:
            result = {
                "success": False,
                "keys_pressed": keys,
                "vk_codes": vk_codes,
                "active_window": _get_active_window_info(target_hwnd),
                **_dispatch_fields(down_dispatch),
                "error": _dispatch_error(down_dispatch),
            }
            return result

        time.sleep(0.05)

        release_accepted = _send_inputs(ups)
        recovery_requested = 0
        recovery_accepted = 0
        if release_accepted < len(ups):
            remaining_releases = ups[release_accepted:]
            recovery_requested = len(remaining_releases)
            recovery_accepted = _send_inputs(remaining_releases)

        # Allow 50ms for Windows title/focus settling if Enter or Tab was pressed
        if any(k.lower() in ("enter", "return", "tab") for k in keys):
            time.sleep(0.05)

        result = {
            "success": release_accepted == len(ups),
            "keys_pressed": keys,
            "vk_codes": vk_codes,
            "active_window": _get_active_window_info(target_hwnd),
            "events_requested": len(downs) + len(ups),
            "events_dispatched": len(downs) + release_accepted,
        }
        if recovery_requested:
            result["release_events_requested"] = recovery_requested
            result["release_events_dispatched"] = recovery_accepted
            result["error"] = (
                f"Windows accepted {release_accepted} of {len(ups)} key-release events on the first attempt. "
                f"Makima retried {recovery_requested}; Windows accepted {recovery_accepted}."
            )
        return result
    except Exception as exc:
        logger.exception("Failed keyboard hotkey: %s", exc)
        result: dict[str, Any] = {"success": False, "error": str(exc)}
        if "down_dispatch" in locals() and down_dispatch.success and "ups" in locals():
            rescue_accepted = _send_inputs(ups)
            result.update({
                "release_events_requested": len(ups),
                "release_events_dispatched": rescue_accepted,
            })
            result["error"] += (
                f" Makima attempted emergency release of {len(ups)} key(s); "
                f"Windows accepted {rescue_accepted}."
            )
        return result
