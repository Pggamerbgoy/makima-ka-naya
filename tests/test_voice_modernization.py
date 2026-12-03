from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np

from makima.voice.audio_io import AudioIO
from makima.voice.controller import LiveVoiceController
from makima.voice.gemini_live import GeminiLiveSession


def test_pcm_callback_preserves_fifo_and_flush_does_not_stop_stream(monkeypatch):
    callbacks = []

    class FakeStream:
        active = True

        def __init__(self, **kwargs):
            callbacks.append(kwargs["callback"])

        def start(self):
            pass

        def stop(self):
            raise AssertionError("flush must not stop PortAudio")

        def close(self):
            raise AssertionError("flush must not close PortAudio")

    monkeypatch.setattr("makima.voice.audio_io.sd", SimpleNamespace(OutputStream=FakeStream, stop=MagicMock()))
    AudioIO.stop_playback()
    AudioIO._stream = None
    AudioIO._stream_queue = None
    try:
        first = np.arange(600, dtype=np.int16)
        second = np.arange(600, 1200, dtype=np.int16)
        assert AudioIO.play_pcm_chunk(first.tobytes())
        assert AudioIO.play_pcm_chunk(second.tobytes())
        callback = callbacks[0]

        def pull(frames=480):
            output = np.empty((frames, 1), dtype=np.int16)
            callback(output, frames, None, None)
            return output[:, 0]

        output = np.concatenate([pull(), pull(), pull()])
        np.testing.assert_array_equal(output[:1200], np.arange(1200, dtype=np.int16))
        np.testing.assert_array_equal(output[1200:], np.zeros(240, dtype=np.int16))
        AudioIO.flush_playback()
        assert AudioIO._stream.active
    finally:
        AudioIO._stream = None
        AudioIO._stream_queue = None


async def test_native_mic_callback_is_bounded_and_never_tears_down_playback(monkeypatch):
    controller = LiveVoiceController(session=MagicMock(spec=GeminiLiveSession))
    controller._is_running = True
    controller._audio_queue = asyncio.Queue(maxsize=2)
    monkeypatch.setattr(AudioIO, "stop_playback", MagicMock(side_effect=AssertionError("callback teardown")))
    monkeypatch.setattr(AudioIO, "flush_playback", MagicMock())
    controller._loop = asyncio.get_running_loop()
    for value in (1, 2, 3):
        controller._mic_callback(np.full(4, value, dtype=np.int16), 4, None, None)
    await asyncio.sleep(0)
    assert controller._audio_queue.qsize() == 2
    assert controller._audio_queue.get_nowait() == np.full(4, 2, dtype=np.int16).tobytes()


async def test_server_interruption_flushes_native_playback(monkeypatch):
    session = MagicMock(spec=GeminiLiveSession)
    session.is_active = True

    async def events():
        yield {"type": "interrupted"}

    session.receive_events = events
    flush = MagicMock()
    monkeypatch.setattr(AudioIO, "flush_playback", flush)
    controller = LiveVoiceController(session=session)
    controller._is_running = True
    await controller._receive_events_worker()
    flush.assert_called_once_with()


async def test_live_session_serializes_specific_send_methods(monkeypatch):
    session = GeminiLiveSession(api_key="test-key")
    active = 0
    max_active = 0

    class FakeLiveSocket:
        async def send_realtime_input(self, **kwargs):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0)
            active -= 1

        async def send_client_content(self, **kwargs):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0)
            active -= 1

    session._session = FakeLiveSocket()
    session._is_active = True
    await asyncio.gather(
        session.send_audio_chunk(b"\0\0"),
        session.send_text_prompt("test"),
        session.send_audio_chunk(b"\0\0"),
    )
    assert max_active == 1


async def test_live_receive_continues_during_slow_tool_and_emits_transcripts(monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()

    class Gateway:
        registry = MagicMock()

        async def execute(self, name, args, **kwargs):
            started.set()
            await release.wait()
            return "done"

    class FakeLiveSocket:
        def __init__(self):
            self.sent_responses = []

        async def receive(self):
            yield SimpleNamespace(
                server_content=SimpleNamespace(
                    model_turn=None,
                    input_transcription=SimpleNamespace(text="hello", finished=True),
                    output_transcription=SimpleNamespace(text="hi there", finished=True),
                    turn_complete=False,
                    interrupted=False,
                ),
                tool_call=None,
                session_resumption_update=SimpleNamespace(new_handle="resume-1", resumable=True),
            )
            yield SimpleNamespace(
                server_content=None,
                tool_call=SimpleNamespace(function_calls=[SimpleNamespace(name="test_tool", args={}, id="call-1")]),
                session_resumption_update=None,
            )
            yield SimpleNamespace(
                server_content=SimpleNamespace(model_turn=None, turn_complete=True, interrupted=False),
                tool_call=None,
                session_resumption_update=None,
            )

        async def send_tool_response(self, *, function_responses):
            self.sent_responses.extend(function_responses)

    live_socket = FakeLiveSocket()
    session = GeminiLiveSession(execution_gateway=Gateway())
    session._session = live_socket
    session._is_active = True
    session._available_tool_names = {"test_tool"}

    async def consume():
        return [event async for event in session.receive_events()]

    task = asyncio.create_task(consume())
    await asyncio.wait_for(started.wait(), timeout=1)
    await asyncio.sleep(0)
    assert not task.done(), "receive loop should remain live while the tool is pending"
    release.set()
    events = await asyncio.wait_for(task, timeout=1)
    assert {event.get("role") for event in events if event["type"] == "transcription"} == {"user", "assistant"}
    assert any(event["type"] == "session_resumption_update" for event in events)
    assert any(event["type"] == "tool_result" and event["result"] == "done" for event in events)
    assert len(live_socket.sent_responses) == 1


async def test_live_tool_cancellation_cancels_matching_worker():
    started = asyncio.Event()
    cancelled = asyncio.Event()

    class Gateway:
        registry = MagicMock()

        async def execute(self, name, args, **kwargs):
            started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                cancelled.set()
                raise

    class FakeLiveSocket:
        async def receive(self):
            yield SimpleNamespace(
                server_content=None,
                tool_call=SimpleNamespace(function_calls=[SimpleNamespace(name="test_tool", args={}, id="cancel-me")]),
                tool_call_cancellation=None,
            )
            await started.wait()
            yield SimpleNamespace(
                server_content=None,
                tool_call=None,
                tool_call_cancellation=SimpleNamespace(ids=["cancel-me"]),
            )

    session = GeminiLiveSession(execution_gateway=Gateway())
    session._session = FakeLiveSocket()
    session._is_active = True
    session._available_tool_names = {"test_tool"}
    events = [event async for event in session.receive_events()]
    assert any(event["type"] == "tool_call_cancellation" for event in events)
    assert cancelled.is_set()


def test_live_config_enables_transcription_and_resumption(monkeypatch):
    session = GeminiLiveSession(api_key="test-key", voice_tool_names=set())
    session._resume_handle = "resume-token"
    monkeypatch.setattr(session, "execution_gateway", SimpleNamespace(registry=SimpleNamespace(discover=lambda: None), get_schemas=lambda **kwargs: []))
    config = session._build_live_config()
    assert config.input_audio_transcription is not None
    assert config.output_audio_transcription is not None
    assert config.session_resumption.handle == "resume-token"
