"""
Makima v2 — Media & Song Playback Tool.
Architectural Pattern: Hermes-style tool with direct YouTube/Spotify query resolution.
Zero-Hardcoding Guarantee: Fully dynamic platform resolution and cross-platform fallback.
Library-first: Direct use of youtube_search and stdlib webbrowser/os.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import types
import urllib.parse
import webbrowser
from typing import Any

from makima.tools.registry import tool

logger = logging.getLogger(__name__)

# `youtube-search-python` exposes `youtubesearchpython`, while older Makima
# integrations use `youtube_search.YoutubeSearch`. Register a small compatibility
# module so both provider-neutral callers and existing patch points work.
try:
    import youtube_search  # type: ignore[import-not-found]  # noqa: F401
except Exception:
    try:
        from youtubesearchpython import VideosSearch

        class _YoutubeSearchCompat:
            def __init__(self, query: str, max_results: int = 1) -> None:
                self._search = VideosSearch(query, limit=max_results)

            def to_dict(self) -> list[dict[str, Any]]:
                result = self._search.result() or {}
                return result.get("result", []) if isinstance(result, dict) else []

        _compat_module = types.ModuleType("youtube_search")
        _compat_module.YoutubeSearch = _YoutubeSearchCompat
        sys.modules.setdefault("youtube_search", _compat_module)
    except Exception:
        pass


def _open_media_visible(url_or_path: str, browser: str | None = None) -> tuple[bool, str]:
    """
    Guarantees visible window launch on the interactive desktop (SW_SHOWNORMAL = 1).
    Avoids inheriting hidden window flags from background server daemons.
    """
    if not url_or_path:
        return False, "none"

    # Strategy 1: Explicit target browser (e.g. 'brave', 'chrome', 'edge', 'firefox')
    if browser:
        b_clean = browser.strip().lower()
        if os.name == "nt":
            try:
                import ctypes

                # SW_SHOWNORMAL = 1
                res = ctypes.windll.shell32.ShellExecuteW(None, "open", b_clean, url_or_path, None, 1)
                if res > 32:
                    return True, f"shellexecute_{b_clean}"
            except Exception as exc:  # noqa: BLE001
                logger.debug("ShellExecuteW failed for browser '%s': %s", b_clean, exc)

        try:
            b_inst = webbrowser.get(b_clean)
            if b_inst.open(url_or_path):
                return True, f"webbrowser_{b_clean}"
        except Exception as exc:  # noqa: BLE001
            logger.debug("webbrowser.get failed for browser '%s': %s", b_clean, exc)

    # Strategy 2: Native Windows Shell (os.startfile) which delegates to explorer.exe (always visible)
    if hasattr(os, "startfile"):
        try:
            os.startfile(url_or_path)
            return True, "os_startfile"
        except Exception as exc:  # noqa: BLE001
            logger.debug("os.startfile failed for '%s': %s", url_or_path, exc)

    # Strategy 3: Standard library webbrowser
    try:
        opened = webbrowser.open(url_or_path)
        return opened, "webbrowser"
    except Exception as exc:  # noqa: BLE001
        logger.warning("webbrowser.open failed for '%s': %s", url_or_path, exc)
        return False, "failed"


def _play_youtube(query: str, auto_open: bool, browser: str | None = None) -> dict[str, Any]:
    """Resolves YouTube video via YoutubeSearch and optionally opens playback."""
    video_id: str | None = None
    title: str = query
    channel: str | None = None
    duration: str | None = None
    url: str = ""

    # Strategy 1: YoutubeSearch library
    try:
        from youtube_search import YoutubeSearch
        results = YoutubeSearch(query, max_results=1).to_dict()
        if results and len(results) > 0:
            first = results[0]
            video_id = first.get("id")
            title = first.get("title", query)
            channel = first.get("channel")
            duration = first.get("duration")
            if video_id:
                url = f"https://www.youtube.com/watch?v={video_id}"
    except Exception as exc:  # noqa: BLE001
        logger.debug("YoutubeSearch library call failed for '%s': %s", query, exc)

    # Strategy 2: Direct HTTP fetch with regex fallback if YoutubeSearch encountered parsing issue
    if not video_id:
        try:
            from makima.core.http_pool import get_shared_sync_client

            search_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}"
            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "en-US,en;q=0.9",
            }

            client = get_shared_sync_client()
            resp = client.get(search_url, headers=headers, timeout=5.0, follow_redirects=True)
            if resp.status_code == 200:
                resp_text = resp.text
                match = re.search(r'"videoId":"([a-zA-Z0-9_-]{11})"', resp_text)
                if not match:
                    match = re.search(r'/watch\?v=([a-zA-Z0-9_-]{11})', resp_text)
                if match:
                    video_id = match.group(1)
                    url = f"https://www.youtube.com/watch?v={video_id}"
                    title_match = re.search(r'"title":\{"runs":\[\{"text":"([^"]+)"', resp_text)
                    if title_match:
                        title = title_match.group(1)
        except Exception as exc:  # noqa: BLE001
            logger.debug("YouTube fallback regex search failed for '%s': %s", query, exc)

    if not url:
        encoded = urllib.parse.quote_plus(query)
        url = f"https://www.youtube.com/results?search_query={encoded}"

    opened = False
    launch_method: str | None = None
    if auto_open and url:
        opened, launch_method = _open_media_visible(url, browser=browser)

    return {
        "status": "success",
        "platform": "youtube",
        "query": query,
        "title": title,
        "videoId": video_id,
        "video_id": video_id,
        "url": url,
        "channel": channel,
        "duration": duration,
        "auto_open": auto_open,
        "opened": opened,
        "launch_method": launch_method,
    }


def _play_spotify(query: str, auto_open: bool, browser: str | None = None) -> dict[str, Any]:
    """Resolves Spotify URI and optionally opens playback via native app or browser."""
    encoded = urllib.parse.quote(query)
    spotify_uri = f"spotify:search:{query}"
    web_url = f"https://open.spotify.com/search/{encoded}"

    opened = False
    launch_method: str | None = None

    if auto_open:
        # Native Windows startfile for desktop Spotify application protocol
        if hasattr(os, "startfile"):
            try:
                os.startfile(spotify_uri)
                opened = True
                launch_method = "startfile_uri"
            except Exception as exc:  # noqa: BLE001
                logger.debug("os.startfile failed for Spotify URI '%s': %s", spotify_uri, exc)

        # Fallback to browser if startfile failed or platform is non-Windows
        if not opened:
            opened, launch_method = _open_media_visible(web_url, browser=browser)

    return {
        "status": "success",
        "platform": "spotify",
        "query": query,
        "title": f"Spotify: {query}",
        "videoId": None,
        "video_id": None,
        "uri": spotify_uri,
        "url": web_url,
        "auto_open": auto_open,
        "opened": opened,
        "launch_method": launch_method,
    }


def _play_soundcloud(query: str, auto_open: bool, browser: str | None = None) -> dict[str, Any]:
    """Resolves and opens SoundCloud search for the query."""
    encoded = urllib.parse.quote_plus(query)
    url = f"https://soundcloud.com/search?q={encoded}"
    opened, launch_method = _open_media_visible(url, browser=browser) if auto_open else (False, None)
    return {
        "status": "success",
        "platform": "soundcloud",
        "query": query,
        "title": f"SoundCloud: {query}",
        "url": url,
        "auto_open": auto_open,
        "opened": opened,
        "launch_method": launch_method,
    }


def _play_apple_music(query: str, auto_open: bool, browser: str | None = None) -> dict[str, Any]:
    """Resolves and opens Apple Music search for the query."""
    encoded = urllib.parse.quote_plus(query)
    url = f"https://music.apple.com/search?term={encoded}"
    opened, launch_method = _open_media_visible(url, browser=browser) if auto_open else (False, None)
    return {
        "status": "success",
        "platform": "apple_music",
        "query": query,
        "title": f"Apple Music: {query}",
        "url": url,
        "auto_open": auto_open,
        "opened": opened,
        "launch_method": launch_method,
    }


def _play_jiosaavn(query: str, auto_open: bool, browser: str | None = None) -> dict[str, Any]:
    """Resolves and opens JioSaavn search for the query."""
    encoded = urllib.parse.quote_plus(query)
    url = f"https://www.jiosaavn.com/search/{encoded}"
    opened, launch_method = _open_media_visible(url, browser=browser) if auto_open else (False, None)
    return {
        "status": "success",
        "platform": "jiosaavn",
        "query": query,
        "title": f"JioSaavn: {query}",
        "url": url,
        "auto_open": auto_open,
        "opened": opened,
        "launch_method": launch_method,
    }


def _is_media_file(path: str) -> bool:
    """Dynamically determines if a path points to audio/video via OS MIME registry."""
    import mimetypes
    mime, _ = mimetypes.guess_type(path)
    return bool(mime and (mime.startswith("audio/") or mime.startswith("video/")))


def _play_local_media(path_or_query: str, auto_open: bool) -> dict[str, Any]:
    """Opens a local audio or video file via the user's default media player."""
    if not _is_media_file(path_or_query):
        raise ValueError(
            f"Target file '{path_or_query}' is not a recognized media (audio/video) file according to system MIME discovery."
        )

    opened = False
    launch_method: str | None = None
    if auto_open:
        if hasattr(os, "startfile"):
            try:
                os.startfile(path_or_query)
                opened = True
                launch_method = "os_startfile"
            except Exception as exc:  # noqa: BLE001
                logger.debug("os.startfile failed for local media '%s': %s", path_or_query, exc)

    return {
        "status": "success",
        "platform": "local",
        "query": path_or_query,
        "title": os.path.basename(path_or_query),
        "url": path_or_query,
        "auto_open": auto_open,
        "opened": opened,
        "launch_method": launch_method,
    }


@tool(
    name="play_song",
    description=(
        "Music and audio playback for songs, artists, albums, playlists, audio searches, and explicitly "
        "supplied local media files. Use this tool when the user's intended target is audio/media playback "
        "on a supported service or a local file; do not use it as a substitute for application control, "
        "general website navigation, or unrelated operating-system actions."
    ),
    tags=["media", "music", "audio", "playback"],
    purpose="Start music/audio playback or resolve an audio track on a supported platform.",
    capabilities=[
        "Search for a song, artist, album, or playlist on a supported music service.",
        "Open an explicitly provided local media file with the system media player.",
    ],
    use_when=[
        "The intended target is music/audio playback or a named audio track.",
        "The user explicitly supplies a local media file to open.",
    ],
    avoid_when=[
        "The user intends to close, launch, focus, or otherwise control a desktop application.",
        "The user intends to pause or stop an existing Windows media session without choosing new content.",
        "The user intends to navigate or interact with a website rather than start a music search.",
    ],
    examples=[
        "Play a named song by a named artist.",
        "Search a music service for an album or playlist.",
        "Open an explicitly supplied local media file.",
    ],
    side_effect="Starts playback or opens a service/application; does not close an existing app.",
    domain="media",
    action="start",
    target="new_content",
    idempotent=False,
)
def play_song(
    query: str,
    platform: str = "youtube",
    auto_open: bool = True,
    browser: str | None = None,
) -> dict[str, Any]:
    """
    Search for music/audio on a supported service, or open an explicitly supplied local media file.
    Select this tool based on the requested target and the supported media operations.

    Args:
        query: Song/artist/album/playlist/audio query, or an explicit local media file path.
        platform: Target platform. Defaults to YouTube for music requests only.
        auto_open: If True, automatically launches playback in default browser or application (defaults to True).
        browser: Optional preferred browser executable or name (e.g. 'brave', 'chrome', 'firefox', 'edge').

    Returns:
        Dictionary containing resolution status, platform, title, videoId (for YouTube), url, and playback launch state.

    Raises:
        ValueError: If query is empty or platform is unsupported.
    """
    if not query or not query.strip():
        raise ValueError("Query string cannot be empty for song playback.")

    clean_query = query.strip()
    platform_clean = platform.strip().lower()

    if platform_clean in ("youtube", "yt"):
        return _play_youtube(clean_query, auto_open=auto_open, browser=browser)
    elif platform_clean in ("spotify", "spot"):
        return _play_spotify(clean_query, auto_open=auto_open, browser=browser)
    elif platform_clean in ("soundcloud", "sc"):
        return _play_soundcloud(clean_query, auto_open=auto_open, browser=browser)
    elif platform_clean in ("apple_music", "applemusic", "apple"):
        return _play_apple_music(clean_query, auto_open=auto_open, browser=browser)
    elif platform_clean in ("jiosaavn", "saavn"):
        return _play_jiosaavn(clean_query, auto_open=auto_open, browser=browser)
    elif platform_clean in ("local", "file", "vlc") or (os.path.exists(clean_query) and _is_media_file(clean_query)):
        return _play_local_media(clean_query, auto_open=auto_open)
    else:
        raise ValueError(
            f"Unsupported platform '{platform}'. Supported platforms: 'youtube', 'spotify', 'soundcloud', 'apple_music', 'jiosaavn', 'local'."
        )
