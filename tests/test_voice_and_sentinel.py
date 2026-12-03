"""
tests/test_voice_and_sentinel.py — Consolidated Offline Voice & Sentinel Engine Suite.

Consolidates offline assertions from:
  - tests/verify_gemini_live.py (hardware audio stream tests live in tests/live/test_voice_hardware_live.py)
  - tests/verify_sentinel.py
  + mocked AudioIO sounddevice unit tests & isolated temp state directory handling.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import asyncio
import json
import threading
import time

import numpy as np
import pytest

from makima.core.guardrails import filter_secrets
from makima.gateway.daemon import GatewayDaemon
from makima.memory.reflection import ImplicitPreferenceLearner
from makima.memory.state import StateMemory
from makima.sentinel import (
    is_dnd_process,
    load_habits,
    run_habit_analysis,
    take_snapshot,
)
from makima.sentinel.event_daemon import (
    FileAlertEvent,
    ResourceAlertEvent,
    SentinelEventDaemon,
    StackTraceAnalyzer,
    _DownloadsEventHandler,
    get_sentinel_daemon,
)
from makima.sentinel.proactive_daemon import (
    _check_habit_window,
    _check_user_return,
    _gate_anti_fatigue,
    _gate_dnd,
    _gate_snooze,
)
from makima.tools.filesystem.safe_io import ProtectedCredentialError, resolve_safe_path
from makima.tools.registry import get_registry, reset_registry
from makima.voice.audio_io import AudioIO
from makima.voice.controller import LiveVoiceController
from makima.voice.gemini_live import (
    DEFAULT_VOICE_SYSTEM_INSTRUCTION,
    GeminiLiveSession,
    get_live_model,
    get_voice_name,
)


@pytest.fixture(autouse=True)
def _headless_and_clean_sentinel(monkeypatch: pytest.MonkeyPatch):
    """Isolate headless flag and ensure global Sentinel daemon is never leaked across tests."""
    monkeypatch.setenv("MAKIMA_HEADLESS_TEST", "true")
    existing = get_sentinel_daemon()
    if existing is not None:
        existing.stop()
    yield
    after = get_sentinel_daemon()
    if after is not None:
        after.stop()


# ---------------------------------------------------------------------------
# 1. Gemini 3.8 Live Voice & AudioIO Offline Tests
# ---------------------------------------------------------------------------


def test_zero_tts_mandate() -> None:
    edge_tts_file = Path(__file__).resolve().parent.parent / "makima" / "voice" / "edge_tts_synth.py"
    assert not edge_tts_file.exists(), "Standalone TTS module must be completely removed"

    reset_registry()
    try:
        reg = get_registry()
        reg.discover()
        registered_names = [t.name for t in reg.list_tools()]
        assert "speak_text" not in registered_names
    finally:
        reset_registry()
        get_registry(auto_discover=True)


def test_audio_io_mocked_sounddevice(monkeypatch: pytest.MonkeyPatch) -> None:
    """Offline AudioIO test mocking sounddevice so CI needs no speaker/mic hardware."""
    fake_stream = MagicMock()
    fake_stream.active = True
    fake_sd = SimpleNamespace(
        query_devices=lambda: [
            {"name": "Mock Mic", "max_input_channels": 1, "max_output_channels": 0, "default_samplerate": 16000},
            {"name": "Mock Speaker", "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 24000},
        ],
        OutputStream=MagicMock(return_value=fake_stream),
        play=MagicMock(),
        stop=MagicMock(),
    )
    monkeypatch.setattr("makima.voice.audio_io.sd", fake_sd)

    try:
        devices = AudioIO.list_audio_devices()
        assert len(devices) == 2
        assert devices[0]["name"] == "Mock Mic"
        assert devices[1]["output_channels"] == 2

        assert AudioIO.play_pcm_chunk(b"\x00\x00" * 512) is True
        fake_stream.start.assert_called_once()
        assert AudioIO.play_pcm_chunk(b"") is False

        AudioIO.stop_playback()
        fake_stream.stop.assert_called_once()
        fake_stream.close.assert_called_once()
        fake_sd.stop.assert_called_once()
    finally:
        AudioIO._stream = None
        AudioIO._stream_queue = None


def test_gemini_live_session_config() -> None:
    from google.genai import types

    session = GeminiLiveSession(
        api_key="test_mock_gemini_key",
        model="gemini-3.8-live",
        voice_name="Aoede",
    )
    assert session.voice_name == "Aoede"
    assert session.model == "gemini-3.8-live"

    reset_registry()
    try:
        config = session._build_live_config()
    finally:
        reset_registry()
        get_registry(auto_discover=True)

    assert config is not None
    assert types.Modality.AUDIO in config.response_modalities
    assert config.speech_config.voice_config.prebuilt_voice_config.voice_name == "Aoede"
    assert config.tools is not None
    func_names = [f.name for f in config.tools[0].function_declarations]
    assert "inspect_app_ui" in func_names
    assert "execute_command" in func_names


def test_live_voice_controller_flow() -> None:
    mock_session = MagicMock(spec=GeminiLiveSession)
    mock_session.is_active = True
    mock_session.send_audio_chunk = AsyncMock()

    events_received = []
    controller = LiveVoiceController(
        session=mock_session,
        voice_name="Kore",
        on_status=lambda ev, payload: events_received.append((ev, payload)),
    )

    silent_data = np.zeros(1024, dtype=np.int16)
    loop = asyncio.new_event_loop()
    controller._loop = loop
    controller._is_running = True
    try:
        controller._mic_callback(silent_data, 1024, None, None)
        assert controller._audio_queue.qsize() == 0

        loud_data = np.ones(1024, dtype=np.int16) * 10000
        with patch.object(AudioIO, "stop_playback") as mock_stop:
            controller._mic_callback(loud_data, 1024, None, None)
            mock_stop.assert_not_called()
            assert controller._audio_queue.qsize() == 0
    finally:
        controller._is_running = False
        loop.close()


@pytest.mark.asyncio
async def test_mock_live_receive_stream() -> None:
    from google.genai import types

    class MockPart:
        inline_data = types.Blob(data=b"\x00" * 480, mime_type="audio/pcm;rate=24000")
        text = None

    class MockServerContent:
        model_turn = MagicMock(parts=[MockPart()])

    class MockResponse:
        server_content = MockServerContent()
        tool_call = None

    async def _fake_receive():
        yield MockResponse()

    mock_client_session = MagicMock()
    mock_client_session.receive = _fake_receive

    session = GeminiLiveSession(api_key="mock_key")
    session._session = mock_client_session
    session._is_active = True

    events = []
    async for ev in session.receive_events():
        events.append(ev)

    assert len(events) == 1
    assert events[0]["type"] == "audio"
    assert len(events[0]["data"]) == 480


# ---------------------------------------------------------------------------
# 2. Sentinel Observer, Habit Engine, Gates & Daemon Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sentinel_observer_snapshot() -> None:
    snap = await take_snapshot()
    assert isinstance(snap, dict)
    required_keys = {
        "ts",
        "weekday",
        "hour",
        "minute",
        "active_process",
        "active_window_title",
        "user_idle_seconds",
        "fullscreen",
        "clipboard_preview",
    }
    assert required_keys.issubset(snap.keys())
    assert isinstance(snap["user_idle_seconds"], float)
    assert isinstance(snap["fullscreen"], bool)


def test_sentinel_dnd_process_filter() -> None:
    assert is_dnd_process("robloxplayerbeta.exe")
    assert is_dnd_process("cs2.exe")
    assert is_dnd_process("javaw.exe")
    assert not is_dnd_process("Code.exe")
    assert not is_dnd_process("Spotify.exe")


@pytest.mark.asyncio
async def test_sentinel_habit_engine_and_ingestion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("makima.sentinel.habit_engine._get_data_dir", lambda: tmp_path)

    now = datetime.now()
    obs_lines = []
    for day_offset in range(3):
        dt = now - timedelta(days=day_offset)
        obs_lines.append(
            json.dumps(
                {
                    "ts": dt.isoformat(),
                    "weekday": dt.strftime("%A"),
                    "hour": dt.hour,
                    "minute": 10,
                    "active_process": "Code.exe",
                    "user_idle_seconds": 5.0,
                }
            )
        )
    (tmp_path / "observations.jsonl").write_text("\n".join(obs_lines) + "\n", encoding="utf-8")

    analysis = await run_habit_analysis()
    assert "habits_confirmed" in analysis
    assert "analyzed" in analysis
    assert analysis["analyzed"] == 3
    habits = load_habits()
    assert isinstance(habits, list)
    assert not (tmp_path / "USER.md").exists(), "Habit analysis must not persist a user preference automatically"

    ImplicitPreferenceLearner._seen_prefs.clear()
    try:
        sm = StateMemory(data_dir=tmp_path)
        learner = ImplicitPreferenceLearner(state_memory=sm)
        habits_file = tmp_path / "HABITS.json"
        written_count = learner.ingest_habits(habits_file)
        assert written_count >= 0

        # Second pass must produce zero duplicates
        ImplicitPreferenceLearner._seen_prefs.clear()
        second_pass = learner.ingest_habits(habits_file)
        assert second_pass == 0
    finally:
        ImplicitPreferenceLearner._seen_prefs.clear()


def test_sentinel_proactive_gates_and_triggers() -> None:
    now = datetime.now()
    assert not _gate_anti_fatigue({"last_notification_ts": None}, now)
    assert _gate_anti_fatigue({"last_notification_ts": (now - timedelta(minutes=10)).isoformat()}, now)
    assert not _gate_anti_fatigue({"last_notification_ts": (now - timedelta(minutes=35)).isoformat()}, now)

    assert _gate_snooze({"snooze_until": (now + timedelta(hours=2)).isoformat()}, now)
    assert not _gate_snooze({"snooze_until": (now - timedelta(minutes=5)).isoformat()}, now)

    assert _gate_dnd({"fullscreen": True, "active_process": "Code.exe"})
    assert _gate_dnd({"fullscreen": False, "active_process": "robloxplayerbeta.exe"})
    assert not _gate_dnd({"fullscreen": False, "active_process": "Code.exe"})

    assert _check_user_return({"user_idle_seconds": 320.0}, {"user_idle_seconds": 4.0})
    assert not _check_user_return({"user_idle_seconds": 320.0}, {"user_idle_seconds": 310.0})

    active_habit = [
        {
            "id": "h_active",
            "label": "Active Session",
            "weekdays": [now.strftime("%A")],
            "hour_start": now.hour,
            "hour_end": now.hour + 1,
            "apps": ["Code.exe"],
        }
    ]
    assert _check_habit_window(active_habit, now) is not None


@pytest.mark.asyncio
async def test_sentinel_gateway_daemon_wiring() -> None:
    daemon = GatewayDaemon()
    await daemon.start()
    try:
        jobs = daemon.scheduler.list_jobs()
        job_ids = {j["id"] for j in jobs}
        expected = {"sentinel_observer", "habit_engine_daily", "proactive_daemon"}
        assert expected.issubset(job_ids)
        assert daemon._sentinel_event_daemon is not None
        assert daemon._sentinel_event_daemon.is_running
    finally:
        await daemon.stop()
    assert daemon._sentinel_event_daemon is None


def test_sentinel_event_daemon_analyzers_and_dlp() -> None:
    py_sample = """Traceback (most recent call last):
  File "app.py", line 42, in run_task
    result = 10 / 0
ZeroDivisionError: division by zero"""
    py_info = StackTraceAnalyzer.detect(py_sample)
    assert py_info is not None
    assert py_info.language == "Python"
    assert py_info.error_type == "ZeroDivisionError"
    assert py_info.line_number == 42

    js_sample = """TypeError: Cannot read properties of undefined (reading 'map')
    at renderList (bundle.js:120:15)
    at App (bundle.js:45:10)"""
    js_info = StackTraceAnalyzer.detect(js_sample)
    assert js_info is not None
    assert js_info.language == "JavaScript"
    assert js_info.error_type == "TypeError"
    assert js_info.line_number == 120

    rust_sample = "thread 'main' panicked at 'assertion failed: `(left == right)`', src/main.rs:88"
    rust_info = StackTraceAnalyzer.detect(rust_sample)
    assert rust_info is not None
    assert rust_info.language == "Rust"
    assert rust_info.line_number == 88

    normal_code = "def calculate_discount(price: float) -> float:\n    return price * 0.9\n"
    assert StackTraceAnalyzer.detect(normal_code) is None

    handler = _DownloadsEventHandler(callback=lambda e: None)
    assert handler._is_temp(Path("package.zip.crdownload"))
    assert handler._is_temp(Path("tempfile.tmp"))
    assert not handler._is_temp(Path("archive.zip"))
    assert handler._classify_event(Path("setup.exe")) == "installer_download"
    assert handler._classify_event(Path("data.tar.gz")) == "archive_download"
    assert handler._classify_event(Path("backend_crash.log")) == "crash_log"

    event_daemon = SentinelEventDaemon()
    event_daemon.start()
    try:
        assert event_daemon.is_running
        time.sleep(0.15)
    finally:
        event_daemon.stop()
    assert not event_daemon.is_running

    raw_sensitive = "Card 4111111111111111, Email user@example.com, Key AKIAIOSFODNN7EXAMPLE"
    sanitized = filter_secrets(raw_sensitive)
    assert "<CREDIT_CARD>" in sanitized
    assert "<EMAIL_ADDRESS>" in sanitized
    assert "AKIA" not in sanitized

    with pytest.raises(ProtectedCredentialError):
        resolve_safe_path(".env")
    with pytest.raises(ProtectedCredentialError):
        resolve_safe_path("id_rsa")


def test_sentinel_gemini_live_bridge_and_dynamic_config(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "SEMANTIC PROACTIVITY RULES" in DEFAULT_VOICE_SYSTEM_INSTRUCTION
    assert "[SYSTEM_EVENT]" in DEFAULT_VOICE_SYSTEM_INSTRUCTION
    assert "REMAIN COMPLETELY SILENT" in DEFAULT_VOICE_SYSTEM_INSTRUCTION

    assert get_sentinel_daemon() is None
    daemon = SentinelEventDaemon()
    daemon.start()
    try:
        assert get_sentinel_daemon() is daemon

        dispatched_events: list[str] = []
        dispatch_event_received = threading.Event()

        async def mock_live_dispatcher(prompt: str) -> None:
            dispatched_events.append(prompt)
            dispatch_event_received.set()

        daemon.set_live_dispatcher(mock_live_dispatcher)

        sensitive_clip = (
            "Order tracked at Delhivery AWB982137912 contact help@flipkart.com "
            "with token AKIAIOSFODNN7EXAMPLE"
        )
        daemon._handle_clipboard_text(sensitive_clip, {"process": "chrome.exe"})
        assert dispatch_event_received.wait(timeout=2.0)
        last_event = dispatched_events[-1]
        assert "[SYSTEM_EVENT]" in last_event
        assert "help@flipkart.com" not in last_event
        assert "<EMAIL_ADDRESS>" in last_event
        assert "AKIAIOSFODNN7EXAMPLE" not in last_event
        assert "chrome.exe" in last_event

        file_evt = FileAlertEvent(
            event_type="archive_download",
            path=Path("C:/Downloads/Tax_Invoice_March2026.zip"),
            filename="Tax_Invoice_March2026.zip",
            size_bytes=int(4.8 * 1024 * 1024),
            extension=".zip",
        )
        dispatch_event_received.clear()
        daemon._handle_file_alert(file_evt)
        for _ in range(25):
            if any("Tax_Invoice_March2026.zip" in e for e in dispatched_events):
                break
            time.sleep(0.05)
        file_prompts = [e for e in dispatched_events if "Tax_Invoice_March2026.zip" in e]
        assert file_prompts
        assert "archive_download" in file_prompts[-1]

        res_evt = ResourceAlertEvent(
            alert_type="high_ram",
            pid=12345,
            process_name="premiere.exe",
            memory_mb=6200.0,
            cpu_percent=45.0,
            system_ram_percent=91.0,
        )
        dispatch_event_received.clear()
        daemon._handle_resource_alert(res_evt)
        for _ in range(25):
            if any("premiere.exe" in e for e in dispatched_events):
                break
            time.sleep(0.05)
        res_prompts = [e for e in dispatched_events if "premiere.exe" in e]
        assert res_prompts
        assert "91%" in res_prompts[-1]
    finally:
        daemon.stop()
    assert get_sentinel_daemon() is None

    assert get_live_model()
    monkeypatch.setenv("MAKIMA_LIVE_MODEL", "gemini-custom-enterprise-live")
    monkeypatch.setenv("MAKIMA_VOICE_NAME", "Kore")
    assert get_live_model() == "gemini-custom-enterprise-live"
    assert get_voice_name() == "Kore"

    session = GeminiLiveSession(api_key="test_api_key_dummy")
    assert session.model == "gemini-custom-enterprise-live"
    assert session.voice_name == "Kore"
