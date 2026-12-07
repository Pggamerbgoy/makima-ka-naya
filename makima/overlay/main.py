"""
Makima v2 — 100% Native Windows Dynamic Island Overlay CLI Launcher.
Run with: python -m makima.overlay.main
or:       python -m makima overlay

Priority 1: Standalone Compiled Rust Binary (makima_island.exe — 1.4MB, <5ms startup, 3MB RAM)
Priority 2: Native Windows Python Tkinter DWM Layered Window Fallback
"""

from __future__ import annotations

import logging
import pathlib
import subprocess
import sys

from makima.overlay.hud_native_island import launch_native_dynamic_island


def _safe_reconfigure_streams() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main() -> int:
    _safe_reconfigure_streams()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    print("=" * 70)
    print("[NEURIX AI] — 100% NATIVE APPLE DYNAMIC ISLAND INITIALIZED")
    print("• Pure Windows Native (Zero Edge / Zero Chrome / True Hardware Transparency)")
    print("• Click the pill to toggle between IDLE and LISTENING modes.")
    print("• Click any color dot to change the sound-wave color (persists).")
    print("• Press [Esc] to collapse back to compact pill.")
    print("• Press [Alt + Space] anywhere on Windows to toggle the island.")
    print("• Click and drag anywhere to move the island on your screen.")
    print("=" * 70)

    # Priority 1: Standalone compiled Rust binary (1.4MB, ~3MB RAM, <5ms launch)
    rust_bin = pathlib.Path(__file__).parent / "bin" / "makima_island.exe"
    if "--python" not in sys.argv and rust_bin.exists():
        print(f"[+] Launching Blazing-Fast Native Rust Dynamic Island: {rust_bin}")
        try:
            proc = subprocess.Popen([str(rust_bin)])
            return proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            return 0
        except Exception as exc:
            logging.getLogger("makima.overlay").warning("Rust binary failed (%s); falling back to Python.", exc)

    # Priority 2: Pure Native Windows Python DWM Window
    print("[+] Launching Native Windows Dynamic Island (Python fallback)...")
    launch_native_dynamic_island()
    return 0


if __name__ == "__main__":
    sys.exit(main())
