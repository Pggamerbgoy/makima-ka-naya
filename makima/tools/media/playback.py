"""
Makima v2 — Windows Media Transport Controls.
Architectural Pattern: Direct async WinRT integration via winrt.windows.media.control.
Rule 6: Clean, modular Makima v2 code. Zero copy-paste from v1.
Rule 7: Library-first using official Windows Runtime (WinRT) APIs.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import winrt.windows.media.control as wmc

from makima.tools.registry import tool

logger = logging.getLogger(__name__)


async def _get_media_session_manager() -> Optional[wmc.GlobalSystemMediaTransportControlsSessionManager]:
    """Helper to safely obtain the WinRT media session manager."""
    try:
        return await wmc.GlobalSystemMediaTransportControlsSessionManager.request_async()
    except Exception as exc:
        logger.warning("Failed to obtain MediaTransportControlsSessionManager: %s", exc)
        return None


async def _get_active_session(
    manager: wmc.GlobalSystemMediaTransportControlsSessionManager,
) -> Optional[wmc.GlobalSystemMediaTransportControlsSession]:
    """Retrieves current or first available media session."""
    session = manager.get_current_session()
    if session is not None:
        return session

    sessions = manager.get_sessions()
    if sessions:
        return sessions[0]

    return None


@tool(
    name="control_media",
    description="Controls the active Windows media-session transport.",
    tags=["media", "playback", "windows"],
    purpose="Control playback state of an active Windows media session.",
    capabilities=[
        "Play, pause, toggle, stop, skip to next, or return to previous media.",
        "Report the active media session and its available playback state.",
    ],
    use_when=[
        "The requested target is playback state for the current Windows media session.",
        "The user asks to pause/resume/stop currently active media without selecting new content.",
    ],
    avoid_when=[
        "The user intends to close or launch an application.",
        "The user intends to close a particular browser tab or window.",
        "The user asks to search for and start a different song rather than control the current session.",
    ],
    domain="media",
    action="control",
    target="current_session",
    examples=[
        "Pause the currently active media session.",
        "Resume the current media session.",
        "Stop playback without closing the media application.",
    ],
    side_effect="Changes active playback state; does not terminate the media application.",
)
async def control_media(action: str) -> Dict[str, Any]:
    """
    Control active Windows media session playback.

    Args:
        action: Transport action to perform ('play', 'pause', 'play_pause', 'next', 'previous', 'stop').
    """
    action_clean = action.strip().lower().replace("-", "_").replace(" ", "_").replace("/", "_")
    valid_actions = {"play", "pause", "play_pause", "toggle", "next", "skip", "previous", "prev", "stop"}

    if action_clean not in valid_actions:
        return {
            "success": False,
            "action": action,
            "error": f"Unsupported media action '{action}'. Supported: play, pause, play_pause, next, previous, stop.",
        }

    manager = await _get_media_session_manager()
    if manager is None:
        return {
            "success": False,
            "action": action_clean,
            "error": "Windows Media Transport Controls Session Manager is unavailable.",
        }

    session = await _get_active_session(manager)
    if session is None:
        return {
            "success": False,
            "action": action_clean,
            "message": "No active media session found.",
            "source_app": None,
        }

    source_app = session.source_app_user_model_id or "unknown"
    success = False

    try:
        if action_clean == "play":
            success = await session.try_play_async()
        elif action_clean == "pause":
            success = await session.try_pause_async()
        elif action_clean in ("play_pause", "toggle"):
            success = await session.try_toggle_play_pause_async()
        elif action_clean in ("next", "skip"):
            success = await session.try_skip_next_async()
        elif action_clean in ("previous", "prev"):
            success = await session.try_skip_previous_async()
        elif action_clean == "stop":
            success = await session.try_stop_async()
    except Exception as exc:
        logger.warning("Error dispatching media control '%s' to %s: %s", action_clean, source_app, exc)
        return {
            "success": False,
            "action": action_clean,
            "source_app": source_app,
            "error": str(exc),
        }

    return {
        "success": bool(success),
        "action": action_clean,
        "source_app": source_app,
        "message": (
            f"Successfully executed '{action_clean}' on {source_app}."
            if success
            else f"Media player {source_app} did not accept command '{action_clean}'."
        ),
    }


@tool(
    name="get_media_status",
    description="Read the currently active Windows media session (YouTube in browser, Spotify, Media Player): source app, track/video title, artist/channel, playback status, duration/length of video or song, current position, and time remaining. This does not start, stop, or change playback.",
    tags=["media", "status", "windows", "video", "duration", "length"],
    purpose="Inspect what's currently playing, video/song duration, current progress, and playback state.",
    capabilities=["Report active media session, source application, title, artist, album, play state, video duration/length, position, and time remaining."],
    use_when=["The user asks what is playing, the length or duration of the current video or song, how much time is left, current playback position, or which application owns the current media session."],
    avoid_when=["The user asks to pause, stop, resume, skip, or start a different track; use control_media or play_song as appropriate.","The user asks for system master-volume or mute state; use get_volume."],
    examples=["What video is currently playing?","What is the duration/length of the current video?","How much time is left in the song?","Check whether media is paused."],
    side_effect="Read-only; does not change playback or system volume.",
)
async def get_media_status() -> Dict[str, Any]:
    """
    Get active media playback info, metadata, and duration timeline from Windows.
    """
    manager = await _get_media_session_manager()
    if manager is None:
        return {
            "active": False,
            "message": "Windows Media Transport Controls Session Manager is unavailable.",
            "source_app": None,
            "title": None,
            "artist": None,
            "playback_status": "none",
            "duration": None,
            "position": None,
            "time_remaining": None,
            "progress_pct": None,
        }

    session = await _get_active_session(manager)
    if session is None:
        return {
            "active": False,
            "message": "No active media session found.",
            "source_app": None,
            "title": None,
            "artist": None,
            "playback_status": "none",
            "duration": None,
            "position": None,
            "time_remaining": None,
            "progress_pct": None,
        }

    source_app = session.source_app_user_model_id or "unknown"
    info = session.get_playback_info()
    playback_status = (
        info.playback_status.name.lower()
        if info and hasattr(info, "playback_status")
        else "unknown"
    )

    title = ""
    artist = ""
    album = ""

    try:
        props = await session.try_get_media_properties_async()
        if props is not None:
            title = props.title or ""
            artist = props.artist or ""
            album = props.album_title or ""
    except Exception as exc:
        logger.debug("Failed to retrieve media properties: %s", exc)

    duration_str = None
    position_str = None
    time_remaining_str = None
    progress_pct = None
    duration_sec_val = None
    position_sec_val = None

    try:
        tl = session.get_timeline_properties()
        if tl is not None:
            pos = getattr(tl, "position", None)
            end = getattr(tl, "end_time", None) or getattr(tl, "max_seek_time", None)
            if end:
                total_sec = end.total_seconds()
                duration_sec_val = round(total_sec, 1)
                h, rem = divmod(int(total_sec), 3600)
                m, s = divmod(rem, 60)
                duration_str = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

                if pos:
                    pos_sec = pos.total_seconds()
                    position_sec_val = round(pos_sec, 1)
                    ph, prem = divmod(int(pos_sec), 3600)
                    pm, ps = divmod(prem, 60)
                    position_str = f"{ph}:{pm:02d}:{ps:02d}" if ph else f"{pm}:{ps:02d}"

                    rem_sec = max(0, total_sec - pos_sec)
                    rh, rrem = divmod(int(rem_sec), 3600)
                    rm, rs = divmod(rrem, 60)
                    time_remaining_str = f"{rh}:{rm:02d}:{rs:02d}" if rh else f"{rm}:{rs:02d}"

                    progress_pct = round((pos_sec / total_sec) * 100, 1) if total_sec > 0 else 0.0
    except Exception as exc:
        logger.debug("Failed to retrieve timeline properties: %s", exc)

    return {
        "active": True,
        "source_app": source_app,
        "title": title,
        "artist": artist,
        "album": album,
        "playback_status": playback_status,
        "duration": duration_str,
        "position": position_str,
        "time_remaining": time_remaining_str,
        "progress_pct": f"{progress_pct}%" if progress_pct is not None else None,
        "duration_seconds": duration_sec_val,
        "position_seconds": position_sec_val,
    }
