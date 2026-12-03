"""
Makima v2 — Desktop Overlay & Apple Dynamic Island HUD Subsystem.
100% Native Windows GUI (Win32 & Standalone Compiled Rust Binary).
Zero Edge. Zero Chrome. Zero HTML/Browser.
"""

from makima.overlay.hud_native_island import (
    NativeDynamicIslandHUD,
    _get_clipboard_text_safe,
    _set_clipboard_text_safe,
    launch_native_dynamic_island,
)
from makima.overlay.main import main as launch_overlay

# Clean aliases for seamless backward compatibility
DynamicIslandHUD = NativeDynamicIslandHUD
SpotlightHUD = NativeDynamicIslandHUD
launch_dynamic_island = launch_native_dynamic_island

__all__ = [
    "NativeDynamicIslandHUD",
    "launch_native_dynamic_island",
    "DynamicIslandHUD",
    "SpotlightHUD",
    "launch_overlay",
    "_get_clipboard_text_safe",
    "_set_clipboard_text_safe",
]
