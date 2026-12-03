"""
Makima v2 — 100% Native Windows Apple Dynamic Island HUD.
Zero Browser. Zero Edge. Zero Chrome. Zero HTML/WebView.

Features:
- Pure Win32 / Tkinter hardware-layered transparent window using Windows DWM Colorkey.
- 100% transparent background outside the pill (zero white box, zero window borders).
- TRUE AUDIO REACTIVITY:
    - In silence: Waves stay calm and FLAT (4px resting baseline dots). Zero phantom fake waves!
    - When you speak / whisper: Real-time microphone RMS volume detection makes the waves surge and dance to your actual voice.
    - When Makima speaks: Waves dance in sync with assistant TTS / voice output.
    - Microphone is only opened while listening, and instantly released in idle (privacy-first).
- Apple Dynamic Island with smooth state morphing:
    1. IDLE: Compact floating pill (330px x 52px) with M-badge, prompt hint, and breathing mic dot.
    2. LISTENING: Symmetrical 15-bar Siri-style audio visualizer (480px x 76px).
    3. THINKING: Real-time agent step label with dynamic glowing progress bar.
- Interactive Sound Wave Color Palette:
    - 7 built-in vibrant swatches (Violet, Cyan, Emerald, Amber, Rose, Crimson, White).
    - Active color has a crisp glowing halo ring.
    - Click any dot to instantly switch colors in real time.
    - Automatically persists preference to ~/.makima/island_settings.json.
- Smart Toggling & Silence Auto-Stop:
    - Click anywhere on the pill to start listening.
    - Click anywhere on the pill again to IMMEDIATELY stop listening and return to idle.
    - 10-second auto-silence timeout: smoothly collapses back to idle if no audio is heard.
- Draggable anywhere on screen by holding and moving the mouse.
- Global Hotkeys: Esc to collapse to idle, Space to toggle listening.
- WebSocket integration with Makima gateway daemon (ws://127.0.0.1:8080/ws).
"""

from __future__ import annotations

import ctypes
import json
import logging
import math
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from typing import Any, List, Tuple

# Audio capture dependencies
try:
    import sounddevice as sd
    import numpy as np
except Exception:
    sd = None
    np = None

logger = logging.getLogger("makima.overlay.native_island")

# Enable Per-Monitor High-DPI scaling on Windows
if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _resolve_brain_url() -> str:
    """Resolves the Makima brain URL dynamically from config/environment."""
    from makima.config import resolve_brain_url
    return resolve_brain_url()


_resolve_workspace_url = _resolve_brain_url


def _get_clipboard_text_safe() -> str:
    """Safely retrieves current text from Windows clipboard."""
    try:
        from makima.tools.desktop.clipboard import get_clipboard_text
        res = get_clipboard_text()
        return str(res.get("text", "") or "") if res.get("success") else ""
    except Exception:
        return ""


def _set_clipboard_text_safe(text: str) -> bool:
    """Safely sets current text to Windows clipboard."""
    try:
        from makima.tools.desktop.clipboard import set_clipboard_text
        res = set_clipboard_text(text=text)
        return bool(res.get("success", False))
    except Exception:
        return False

# ---------------------------------------------------------------------------
# Constants & Color Palette
# ---------------------------------------------------------------------------

TRANS_KEY = "#000001"          # Windows DWM transparent colorkey
BG_PILL = "#0D0B18"            # Deep obsidian glass
BORDER_COLOR = "#2A2244"       # Subtle purple-gray border
TEXT_COLOR = "#F1F5F9"         # Crisp white
TEXT_MUTED = "#94A3B8"         # Muted silver
BADGE_GRADIENT = "#7C3AED"     # Makima signature violet

# Sound wave color presets
WAVE_SWATCHES = [
    ("#A78BFA", "Violet"),
    ("#38BDF8", "Cyan"),
    ("#34D399", "Emerald"),
    ("#FBBF24", "Amber"),
    ("#F472B6", "Rose"),
    ("#F87171", "Crimson"),
    ("#FFFFFF", "White"),
]

SETTINGS_FILE = Path.home() / ".makima" / "island_settings.json"


def load_saved_wave_color() -> str:
    """Load user's saved waveform color or default to Violet."""
    try:
        if SETTINGS_FILE.exists():
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            col = data.get("wave_color")
            if col and isinstance(col, str) and col.startswith("#"):
                return col
    except Exception:
        pass
    return WAVE_SWATCHES[0][0]


def save_wave_color(color: str) -> None:
    """Persist waveform color preference to ~/.makima/island_settings.json."""
    try:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps({"wave_color": color}, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.debug("Could not save island settings: %s", exc)


# ---------------------------------------------------------------------------
# Native Dynamic Island HUD Class
# ---------------------------------------------------------------------------

class NativeDynamicIslandHUD:
    """
    100% Native Windows Dynamic Island Overlay Window with True Audio Reactivity.
    """

    def __init__(self, title: str = "Makima Dynamic Island") -> None:
        self.title = title
        self.state = "idle"  # "idle" | "listening" | "thinking"
        self.wave_color = load_saved_wave_color()
        self.step_label = "Thinking..."
        self.progress_pct = 0.0
        self._running = True

        # Geometry dimensions
        self.idle_w, self.idle_h = 330, 52
        self.expanded_w, self.expanded_h = 480, 76
        self.thinking_w, self.thinking_h = 380, 64
        self.current_w, self.current_h = self.idle_w, self.idle_h

        # Waveform visualizer state: 15 symmetrical Siri-style bars
        self.num_bars = 15
        self.wave_time = 0.0
        self.bar_items: List[Tuple[int, float]] = []  # (canvas_item_id, center_x)
        self.swatch_items: List[int] = []

        # Real audio reactivity levels (0.0 to 1.0)
        self._current_audio_volume = 0.0
        self._smoothed_volume = 0.0
        self._mic_stream: Any = None
        self._noise_floor = 0.003

        # Auto-silence timer: returns to idle after 10s of total silence
        self._last_speech_time = 0.0
        self._auto_silence_timeout = 10.0

        # Drag state
        self._drag_start_x = 0
        self._drag_start_y = 0
        self._did_drag = False

        # Initialize native Tkinter root
        self.root = tk.Tk()
        self.root.title(self.title)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=TRANS_KEY)

        # Windows DWM Colorkey Transparency (zero white box)
        if sys.platform == "win32":
            self.root.attributes("-transparentcolor", TRANS_KEY)

        # Center on primary monitor at top
        screen_w = self.root.winfo_screenwidth()
        self.pos_x = max(0, (screen_w - self.current_w) // 2)
        self.pos_y = 12
        self.root.geometry(f"{self.current_w}x{self.current_h}+{self.pos_x}+{self.pos_y}")

        # Canvas for hardware drawing
        self.canvas = tk.Canvas(
            self.root,
            width=self.current_w,
            height=self.current_h,
            bg=TRANS_KEY,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack(fill="both", expand=True)

        # Mouse & keyboard event bindings
        self.canvas.bind("<ButtonPress-1>", self._on_mouse_down)
        self.canvas.bind("<B1-Motion>", self._on_mouse_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_mouse_up)
        self.root.bind("<Escape>", lambda _: self._collapse_to_idle())
        self.root.bind("<space>", lambda _: self._toggle_state())

        # Build initial canvas layout & start animation loop
        self._build_layout()
        self._animate_loop()
        self._start_ws_listener()

    # -----------------------------------------------------------------------
    # Hardware Microphone Stream Management
    # -----------------------------------------------------------------------

    def _start_mic_stream(self) -> None:
        """Starts capturing microphone RMS amplitude in the background."""
        if sd is None or np is None:
            return

        def audio_callback(indata, frames, time_info, status):
            try:
                # Compute root mean square (RMS) amplitude
                rms = float(np.linalg.norm(indata) / np.sqrt(len(indata)))
                if rms > self._noise_floor:
                    # Scale voice amplitude cleanly from 0.0 to 1.0
                    vol = min(1.0, (rms - self._noise_floor) * 22.0)
                    self._current_audio_volume = vol
                    self._last_speech_time = time.monotonic()
                else:
                    self._current_audio_volume = 0.0
            except Exception:
                self._current_audio_volume = 0.0

        try:
            self._stop_mic_stream()
            self._mic_stream = sd.InputStream(
                callback=audio_callback,
                channels=1,
                samplerate=16000,
                blocksize=512,
            )
            self._mic_stream.start()
            self._last_speech_time = time.monotonic()
        except Exception as exc:
            logger.debug("Could not start mic stream: %s", exc)
            self._mic_stream = None

    def _stop_mic_stream(self) -> None:
        """Stops and closes microphone stream, turning off the recording indicator."""
        if self._mic_stream is not None:
            try:
                self._mic_stream.stop()
                self._mic_stream.close()
            except Exception:
                pass
            self._mic_stream = None
        self._current_audio_volume = 0.0
        self._smoothed_volume = 0.0

    # -----------------------------------------------------------------------
    # Canvas Geometry & Layout Builder
    # -----------------------------------------------------------------------

    def _draw_rounded_pill(
        self, x1: float, y1: float, x2: float, y2: float, r: float, fill: str, outline: str = "", width: int = 1
    ) -> int:
        """Draws a smooth anti-aliased pill polygon."""
        points = [
            x1 + r, y1,
            x2 - r, y1,
            x2, y1,
            x2, y1 + r,
            x2, y2 - r,
            x2, y2,
            x2 - r, y2,
            x1 + r, y2,
            x1, y2,
            x1, y2 - r,
            x1, y1 + r,
            x1, y1,
        ]
        return self.canvas.create_polygon(points, smooth=True, fill=fill, outline=outline, width=width)

    def _build_layout(self) -> None:
        """Reconstructs the canvas items for the current state."""
        self.canvas.delete("all")
        self.bar_items.clear()
        self.swatch_items.clear()

        w, h = self.current_w, self.current_h
        r = min(26, h // 2)

        # 1. Base Obsidian Pill Container
        self._draw_rounded_pill(2, 2, w - 2, h - 2, r, fill=BG_PILL, outline=BORDER_COLOR, width=1)

        # 2. Signature M-Badge (Left side)
        badge_cx, badge_cy = 26, h // 2
        badge_r = 14
        self.canvas.create_oval(
            badge_cx - badge_r,
            badge_cy - badge_r,
            badge_cx + badge_r,
            badge_cy + badge_r,
            fill=BADGE_GRADIENT,
            outline="",
        )
        self.canvas.create_text(
            badge_cx,
            badge_cy,
            text="M",
            fill="#FFFFFF",
            font=("Segoe UI", 11, "bold"),
        )

        # 3. State-Specific Contents
        if self.state == "idle":
            self._build_idle_elements(badge_cx, badge_cy)
        elif self.state == "listening":
            self._build_listening_elements(badge_cx, badge_cy)
        elif self.state == "thinking":
            self._build_thinking_elements(badge_cx, badge_cy)

    def _build_idle_elements(self, badge_cx: int, badge_cy: int) -> None:
        """Draws idle mode: prompt hint and subtle breathing dot."""
        # Status text
        self.canvas.create_text(
            badge_cx + 22,
            badge_cy,
            anchor="w",
            text="Ask Makima anything...",
            fill=TEXT_MUTED,
            font=("Segoe UI", 10),
        )
        # Glowing mic/wave indicator dot on the right
        dot_cx = self.current_w - 24
        dot_cy = badge_cy
        self.canvas.create_oval(
            dot_cx - 5, dot_cy - 5, dot_cx + 5, dot_cy + 5,
            fill=self.wave_color,
            outline="",
        )

    def _build_listening_elements(self, badge_cx: int, badge_cy: int) -> None:
        """Draws listening mode: 15 Siri wave bars + color palette swatches."""
        h = self.current_h
        cy = h // 2

        # A. 15 Symmetrical Siri Wave Bars in Center (initially flat baseline dots)
        num_bars = self.num_bars
        bar_w = 4
        bar_gap = 5
        wave_start_x = badge_cx + 24

        for i in range(num_bars):
            bx = wave_start_x + i * (bar_w + bar_gap)
            # Default flat resting baseline height (4px)
            line_id = self.canvas.create_line(
                bx, cy - 2, bx, cy + 2,
                fill=self.wave_color,
                width=bar_w,
                capstyle=tk.ROUND,
            )
            self.bar_items.append((line_id, bx))

        # B. Color Swatch Dots on Right Side
        swatch_start_x = self.current_w - (len(WAVE_SWATCHES) * 17) - 16
        for i, (hex_code, name) in enumerate(WAVE_SWATCHES):
            sx = swatch_start_x + i * 17
            sy = cy
            is_active = (hex_code.lower() == self.wave_color.lower())
            dot_r = 6 if is_active else 4
            tag = f"swatch_{i}"

            # Halo outline on active color
            if is_active:
                self.canvas.create_oval(
                    sx - 8, sy - 8, sx + 8, sy + 8,
                    outline="#FFFFFF", width=1, tags=("swatch", tag)
                )

            sw_id = self.canvas.create_oval(
                sx - dot_r, sy - dot_r, sx + dot_r, sy + dot_r,
                fill=hex_code, outline="", tags=("swatch", tag)
            )
            self.swatch_items.append(sw_id)

            # Bind individual swatch click
            self.canvas.tag_bind(
                tag,
                "<Button-1>",
                lambda e, c=hex_code: self._handle_swatch_click(c),
            )

    def _build_thinking_elements(self, badge_cx: int, badge_cy: int) -> None:
        """Draws thinking mode: active step and glowing progress bar."""
        h = self.current_h
        cy = h // 2

        # Step title
        self.canvas.create_text(
            badge_cx + 22,
            cy - 8,
            anchor="w",
            text=self.step_label,
            fill=TEXT_COLOR,
            font=("Segoe UI", 9, "bold"),
        )

        # Progress bar
        bx1 = badge_cx + 22
        bx2 = self.current_w - 24
        by = cy + 10
        total_w = bx2 - bx1

        # Background track
        self.canvas.create_line(bx1, by, bx2, by, fill="#1E1935", width=4, capstyle=tk.ROUND)

        # Progress fill
        fill_w = max(8, int(total_w * min(1.0, max(0.05, self.progress_pct))))
        self.canvas.create_line(bx1, by, bx1 + fill_w, by, fill=self.wave_color, width=4, capstyle=tk.ROUND)

    # -----------------------------------------------------------------------
    # True Audio Reactivity Animation Loop (Flat in Silence, Dances on Voice)
    # -----------------------------------------------------------------------

    def _animate_loop(self) -> None:
        """Updates wave coordinates dynamically based on REAL microphone or speaker volume."""
        if not self._running:
            return

        if self.state == "listening":
            # Auto-silence check: if complete silence continues for >10s, collapse to idle
            elapsed = time.monotonic() - self._last_speech_time
            if elapsed > self._auto_silence_timeout:
                self._collapse_to_idle()
                self.root.after(30, self._animate_loop)
                return

            # Smooth volume interpolation (attack fast, release smoothly)
            target_vol = self._current_audio_volume
            if target_vol > self._smoothed_volume:
                self._smoothed_volume += (target_vol - self._smoothed_volume) * 0.6
            else:
                self._smoothed_volume += (target_vol - self._smoothed_volume) * 0.15

            cy = self.current_h // 2
            half_num = self.num_bars // 2

            # If user is completely silent: waves are CALM AND FLAT (resting baseline dots)
            if self._smoothed_volume < 0.02:
                for bid, bx in self.bar_items:
                    # Flat 4px resting dot
                    self.canvas.coords(bid, bx, cy - 2, bx, cy + 2)
            else:
                # USER OR MAKIMA IS SPEAKING: Dance in real-time to the audio energy!
                self.wave_time += 0.28
                for i, (bid, bx) in enumerate(self.bar_items):
                    dist = abs(i - half_num)
                    bell = math.exp(-(dist**2) / 14.0)

                    s1 = math.sin(self.wave_time * 2.4 + i * 0.45)
                    s2 = math.cos(self.wave_time * 1.2 - i * 0.3)
                    harmonic = abs(s1 * 0.7 + s2 * 0.3)

                    # Dynamic height scales with ACTUAL SPEECH VOLUME
                    amplitude = self._smoothed_volume * 50.0 * bell
                    h_val = max(4.0, harmonic * amplitude + 4.0)

                    by1 = cy - (h_val / 2.0)
                    by2 = cy + (h_val / 2.0)
                    self.canvas.coords(bid, bx, by1, bx, by2)

        # Schedule next frame (~30ms = 33 FPS)
        self.root.after(30, self._animate_loop)

    # -----------------------------------------------------------------------
    # User Interactions: Clicks, Swatches, State Morphing
    # -----------------------------------------------------------------------

    def _handle_swatch_click(self, hex_code: str) -> None:
        """Changes the sound-wave color without toggling the island state."""
        self.wave_color = hex_code
        save_wave_color(hex_code)
        for bid, _ in self.bar_items:
            self.canvas.itemconfig(bid, fill=self.wave_color)
        self._last_speech_time = time.monotonic()
        self._build_layout()

    def _toggle_state(self) -> None:
        """Toggles between Idle and Listening modes cleanly."""
        if self.state == "idle":
            self._expand_to_listening()
        else:
            self._collapse_to_idle()

    def _expand_to_listening(self) -> None:
        """Morphs window into listening sound wave capsule and starts microphone."""
        self.state = "listening"
        self._start_mic_stream()
        self._resize_window(self.expanded_w, self.expanded_h)

    def _collapse_to_idle(self) -> None:
        """Morphs window back to compact idle pill and shuts down microphone."""
        self.state = "idle"
        self._stop_mic_stream()
        self._resize_window(self.idle_w, self.idle_h)

    def _set_thinking(self, step: str, progress: float = 0.5) -> None:
        """Switches to thinking progress mode with live step label."""
        self.state = "thinking"
        self.step_label = step
        self.progress_pct = progress
        self._stop_mic_stream()
        self._resize_window(self.thinking_w, self.thinking_h)

    def _resize_window(self, new_w: int, new_h: int) -> None:
        """Resizes canvas and window, maintaining top-center alignment."""
        self.current_w = new_w
        self.current_h = new_h
        screen_w = self.root.winfo_screenwidth()
        self.pos_x = max(0, (screen_w - new_w) // 2)
        self.root.geometry(f"{new_w}x{new_h}+{self.pos_x}+{self.pos_y}")
        self.canvas.config(width=new_w, height=new_h)
        self._build_layout()

    # -----------------------------------------------------------------------
    # Mouse Dragging & Click Handling
    # -----------------------------------------------------------------------

    def _on_mouse_down(self, event: tk.Event) -> None:
        self._drag_start_x = event.x
        self._drag_start_y = event.y
        self._did_drag = False

    def _on_mouse_drag(self, event: tk.Event) -> None:
        dx = event.x - self._drag_start_x
        dy = event.y - self._drag_start_y
        if abs(dx) > 2 or abs(dy) > 2:
            self._did_drag = True
            self.pos_x += dx
            self.pos_y += dy
            self.root.geometry(f"{self.current_w}x{self.current_h}+{self.pos_x}+{self.pos_y}")

    def _on_mouse_up(self, event: tk.Event) -> None:
        if self._did_drag:
            self._did_drag = False
            return

        clicked_tags = self.canvas.gettags(tk.CURRENT)
        if any("swatch" in t for t in clicked_tags):
            return

        # Click anywhere on the pill toggles:
        # In Idle: click -> starts listening
        # In Listening: click -> stops listening, shuts down mic & returns to idle
        self._toggle_state()

    # -----------------------------------------------------------------------
    # Gateway WebSocket Feed Listener
    # -----------------------------------------------------------------------

    def _start_ws_listener(self) -> None:
        """Listens for gateway status updates on ws://127.0.0.1:8080/ws."""
        def run_ws():
            try:
                import websockets
                import asyncio

                async def ws_loop():
                    uri = "ws://127.0.0.1:8080/ws"
                    while self._running:
                        try:
                            async with websockets.connect(uri, ping_timeout=10) as ws:
                                async for msg_text in ws:
                                    if not self._running:
                                        break
                                    try:
                                        data = json.loads(msg_text)
                                        m_type = data.get("type")
                                        if m_type == "tool_start":
                                            step = data.get("label", "Executing tool...")
                                            self.root.after(0, lambda s=step: self._set_thinking(s, 0.2))
                                        elif m_type == "tool_progress":
                                            step = data.get("label", "Processing...")
                                            pct = float(data.get("progress", 0.5))
                                            self.root.after(0, lambda s=step, p=pct: self._set_thinking(s, p))
                                        elif m_type in ("tool_end", "assistant_message"):
                                            self.root.after(800, self._collapse_to_idle)
                                        # Assistant audio speaking event: animate waves to Makima's voice
                                        elif m_type == "audio_chunk" or m_type == "tts_speaking":
                                            self._current_audio_volume = 0.5
                                            self._last_speech_time = time.monotonic()
                                    except Exception:
                                        pass
                        except Exception:
                            await asyncio.sleep(5)

                asyncio.run(ws_loop())
            except Exception as exc:
                logger.debug("WS background loop notice: %s", exc)

        t = threading.Thread(target=run_ws, daemon=True)
        t.start()

    # -----------------------------------------------------------------------
    # Main Event Loop
    # -----------------------------------------------------------------------

    def mainloop(self) -> None:
        """Starts the native Tkinter event loop."""
        try:
            self.root.mainloop()
        except KeyboardInterrupt:
            self.close()

    def close(self) -> None:
        """Closes the overlay window and releases audio hardware."""
        self._running = False
        self._stop_mic_stream()
        try:
            self.root.destroy()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Convenience Launcher
# ---------------------------------------------------------------------------

def launch_native_dynamic_island() -> None:
    """Launches the 100% Native Windows Dynamic Island HUD."""
    hud = NativeDynamicIslandHUD()
    hud.mainloop()


if __name__ == "__main__":
    launch_native_dynamic_island()
