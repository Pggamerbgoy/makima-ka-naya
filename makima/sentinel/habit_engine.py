"""
Makima Sentinel — Habit Pattern Detector.
Architectural Pattern: Daily cron job that reads observations.jsonl, finds
3-day confirmed patterns and writes HABITS.json for later review.
Runs at 3 AM daily via APScheduler cron trigger.
"""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("makima.sentinel.habit_engine")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
CONFIRMATION_DAYS = 3  # Minimum distinct days to confirm a habit
HOUR_BUCKET_SIZE = 1   # Group by single hour (can widen to 2 if too noisy)
MAX_AGE_DAYS = 30      # Look back up to 30 days for habit pattern analysis



# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _get_data_dir() -> Path:
    from makima.config import get_settings
    return Path(get_settings().app.data_dir).expanduser()


def _load_observations(obs_path: Path) -> List[Dict[str, Any]]:
    """Read observations.jsonl, skipping malformed lines and entries older than MAX_AGE_DAYS."""
    if not obs_path.exists():
        return []

    cutoff = datetime.now() - timedelta(days=MAX_AGE_DAYS)
    rows: List[Dict[str, Any]] = []
    try:
        for line in obs_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                ts = datetime.fromisoformat(obj.get("ts", ""))
                if ts >= cutoff:
                    rows.append(obj)
            except Exception:
                continue
    except Exception as exc:
        logger.warning("Could not read observations.jsonl: %s", exc)
    return rows


def _build_habit_id(weekday: str, hour: int, process: str) -> str:
    """Stable, filesystem-safe ID for a habit pattern."""
    clean_proc = re.sub(r"\.exe$", "", process, flags=re.IGNORECASE).replace(" ", "_").lower()
    return f"{weekday[:3].lower()}_{hour:02d}h_{clean_proc}"


def _app_label(process: str) -> str:
    """Human-readable app label from process name."""
    labels = {
        "code.exe": "VS Code",
        "windowsterminal.exe": "Terminal",
        "chrome.exe": "Chrome",
        "msedge.exe": "Edge",
        "firefox.exe": "Firefox",
        "spotify.exe": "Spotify",
        "discord.exe": "Discord",
        "notion.exe": "Notion",
        "obsidian.exe": "Obsidian",
        "pycharm64.exe": "PyCharm",
        "idea64.exe": "IntelliJ",
    }
    return labels.get(process.lower(), re.sub(r"\.exe$", "", process, flags=re.IGNORECASE))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def run_habit_analysis() -> Dict[str, Any]:
    """
    Reads observations.jsonl, detects confirmed habits (≥3 distinct days),
    and writes HABITS.json. Persisting a habit to USER.md is a model decision
    made through the memory tools, not an automatic side effect of analysis.
    Called by APScheduler daily at 3:00 AM.
    """
    data_dir = _get_data_dir()
    obs_path = data_dir / "observations.jsonl"
    habits_path = data_dir / "HABITS.json"

    observations = _load_observations(obs_path)
    if not observations:
        logger.info("HabitEngine: No observations to analyze.")
        return {"habits_confirmed": 0, "analyzed": 0}

    # -----------------------------------------------------------------------
    # Group by (weekday, hour_bucket, active_process) → set of distinct dates
    # -----------------------------------------------------------------------
    # key: (weekday, hour, process_name)
    # value: set of date strings (distinct days the pattern appeared)
    pattern_dates: Dict[tuple, set] = defaultdict(set)

    for obs in observations:
        proc = obs.get("active_process", "").strip().lower()
        if not proc:
            continue
        # Skip idle snapshots (user away from desk > 5 min)
        if obs.get("user_idle_seconds", 0) > 300:
            continue

        try:
            ts = datetime.fromisoformat(obs["ts"])
        except Exception:
            continue

        weekday = ts.strftime("%A")
        hour = ts.hour
        day_str = ts.strftime("%Y-%m-%d")
        key = (weekday, hour, proc)
        pattern_dates[key].add(day_str)

    # -----------------------------------------------------------------------
    # Identify confirmed habits (appeared on ≥ CONFIRMATION_DAYS distinct days)
    # -----------------------------------------------------------------------
    confirmed: List[Dict[str, Any]] = []

    # Load existing habits to preserve metadata
    existing_habits: Dict[str, Dict[str, Any]] = {}
    if habits_path.exists():
        try:
            data = json.loads(habits_path.read_text(encoding="utf-8"))
            for h in data.get("habits", []):
                existing_habits[h["id"]] = h
        except Exception:
            pass

    # 30 days me ek specific weekday max ~4.3 baar aata hai
    max_possible_weekday_occurrences = max(1.0, MAX_AGE_DAYS / 7.0)

    # Read rejection_log from sentinel_state.json (falling back to legacy proactive_state.json)
    rejections: Dict[str, int] = defaultdict(int)
    sentinel_state_path = data_dir / "sentinel_state.json"
    legacy_state_path = data_dir / "proactive_state.json"
    state_file = sentinel_state_path if sentinel_state_path.exists() else legacy_state_path
    if state_file.exists():
        try:
            p_state = json.loads(state_file.read_text(encoding="utf-8"))
            if isinstance(p_state, dict):
                for entry in p_state.get("rejection_log", []):
                    if isinstance(entry, dict):
                        h_id = entry.get("habit_id")
                        if h_id:
                            rejections[h_id] += 1
        except Exception:
            pass

    for (weekday, hour, process), day_set in pattern_dates.items():
        if len(day_set) < CONFIRMATION_DAYS:
            continue

        habit_id = _build_habit_id(weekday, hour, process)
        raw_confidence = min(1.0, round(len(day_set) / max_possible_weekday_occurrences, 2))

        # Rejection decay: if rejected by user, reduce confidence and suppress if >= 3 rejections
        reject_count = rejections.get(habit_id, 0)
        is_confirmed = reject_count < 3
        confidence = max(0.0, round(raw_confidence - 0.2 * reject_count, 2))

        # Preserve existing metadata if available
        existing = existing_habits.get(habit_id, {})

        habit: Dict[str, Any] = {
            "id": habit_id,
            "label": f"{_app_label(process)} on {weekday}s ~{hour:02d}:00",
            "weekdays": existing.get("weekdays", [weekday]),
            "hour_start": hour,
            "hour_end": hour + 1,
            "apps": [process],
            "confidence": confidence,
            "confirmed": is_confirmed,
            "last_updated": date.today().isoformat(),
            "sample_days": sorted(day_set),
            "rejections": reject_count,
        }
        confirmed.append(habit)

    # -----------------------------------------------------------------------
    # Write HABITS.json
    # -----------------------------------------------------------------------
    habits_data = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "habits": confirmed,
    }
    try:
        habits_path.parent.mkdir(parents=True, exist_ok=True)
        habits_path.write_text(
            json.dumps(habits_data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        logger.info("HabitEngine: Wrote %d confirmed habit(s) to HABITS.json", len(confirmed))
    except Exception as exc:
        logger.error("HabitEngine: Failed to write HABITS.json: %s", exc)
        return {"habits_confirmed": 0, "analyzed": len(observations), "error": str(exc)}

    return {"habits_confirmed": len(confirmed), "analyzed": len(observations)}


def load_habits(data_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """
    Utility: load current confirmed habits from HABITS.json.
    Used by proactive_daemon to check trigger windows.
    """
    if data_dir is None:
        data_dir = _get_data_dir()
    habits_path = data_dir / "HABITS.json"
    if not habits_path.exists():
        return []
    try:
        data = json.loads(habits_path.read_text(encoding="utf-8"))
        return [h for h in data.get("habits", []) if h.get("confirmed")]
    except Exception:
        return []
