"""
Makima v2 — Gemini Live Native Voice Controller.
Architectural Pattern: Full-duplex microphone-to-Gemini-to-speaker pipeline.
Strict Mandate: Zero standalone TTS. Uses Gemini Live's native bidirectional audio generation.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Callable, Optional

try:
    import sounddevice as sd
except (ImportError, OSError):
    sd = None  # type: ignore[assignment]

from makima.voice.audio_io import AudioIO
from makima.voice.gemini_live import GeminiLiveSession
from makima.tools.registry import ToolRegistry, get_registry
from makima.tools.selection import ToolExecutionGateway

logger = logging.getLogger(__name__)


class LiveVoiceController:
    """
    Coordinates full-duplex live conversation with Gemini Live:
    - Streams microphone PCM chunks directly to Gemini Live API.
    - Streams Gemini's generated audio directly to speakers.
    - Handles barge-in / speech interruption: stops speaker playback immediately when user speaks.
    - Zero TTS dependencies.
    """

    def __init__(
        self,
        session: Optional[GeminiLiveSession] = None,
        voice_name: str = "Aoede",  # Options: Aoede, Charon, Fenrir, Kore, Puck
        on_status: Optional[Callable[[str, Any], None]] = None,
        engine: Optional[Any] = None,
    ) -> None:
        self.session = session
        self.on_status = on_status
        self.engine = engine
        self._owns_engine = False
        self._voice_session_id = f"voice_{uuid.uuid4().hex[:12]}"
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._transcript_parts: dict[str, list[str]] = {"user": [], "assistant": []}
        self._is_running = False
        self._mic_stream: Optional[Any] = None
        self._audio_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=50)
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._tasks: list[asyncio.Task[Any]] = []

    @property
    def is_running(self) -> bool:
        return self._is_running

    def _mic_callback(self, indata, frames, time_info, status):
        """Called by sounddevice InputStream in real-time."""
        if status:
            logger.debug("Microphone status notice: %s", status)
        if self._is_running:
            raw_bytes = indata.tobytes()
            if self._loop is None or not self._loop.is_running():
                logger.debug("Dropping microphone frame because the event loop is unavailable.")
                return
            try:
                self._loop.call_soon_threadsafe(self._queue_audio_frame, raw_bytes)
            except RuntimeError:
                logger.debug("Dropping microphone frame because the event loop is closed.")

    def _queue_audio_frame(self, raw_bytes: bytes) -> None:
        """Keep microphone buffering bounded; discard stale frames under load."""
        try:
            self._audio_queue.put_nowait(raw_bytes)
        except asyncio.QueueFull:
            try:
                self._audio_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                self._audio_queue.put_nowait(raw_bytes)
            except asyncio.QueueFull:
                logger.debug("Dropping microphone frame because the audio queue is full.")

    async def _initialize_live_session(self) -> None:
        """Create a session-scoped voice registry and a background engine runner."""
        provided_session = self.session
        if self.engine is None:
            from makima.runtime import build_engine
            self.engine = build_engine()
            self._owns_engine = True
        base_registry = getattr(self.engine, "memory_tool_registry", None) or get_registry(auto_discover=True)
        voice_registry = ToolRegistry(name=f"native-{self._voice_session_id}")
        names = {"search_memory", "play_song", "control_media", "set_volume", "get_volume", "toggle_mute", "get_media_status"}
        for name in names:
            item = base_registry.get(name)
            if item is not None:
                voice_registry.register_tool(item)
        execution_gateway = ToolExecutionGateway(base_registry, approval_policy="fail_closed")

        async def run_background_task(instruction: str) -> dict[str, Any]:
            task_id = f"native_voice_task_{uuid.uuid4().hex[:10]}"

            async def execute() -> None:
                try:
                    result = await self.engine.run(
                        prompt=instruction,
                        tools=execution_gateway,
                        tool_executor=execution_gateway.execute,
                        task="fast_chat",
                        session_id=self._voice_session_id,
                        thinking_mode="off",
                    )
                    answer = str(getattr(result, "content", "") or "The task finished without a text result.")
                    if self.on_status:
                        self.on_status("background_task_result", {
                            "task_id": task_id, "status": "completed", "result": answer,
                        })
                    if self.session is not None and self.session.is_active:
                        await self.session.send_text_prompt(
                            f"The background task is complete. Report this result briefly: {answer}"
                        )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.exception("Native voice background task failed.")
                    if self.on_status:
                        self.on_status("background_task_result", {
                            "task_id": task_id, "status": "failed", "message": str(exc)[:300],
                        })

            task = asyncio.create_task(execute(), name=task_id)
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)
            return {
                "accepted": True, "task_id": task_id,
                "message": "Started in the background; I will report back when it finishes.",
            }

        voice_registry.register(
            run_background_task,
            name="run_background_task",
            description="Run a multi-step request with NEURIX AI's assistant engine while voice remains responsive.",
            tags=["assistant", "background"], requires_approval=False,
        )
        system_instruction = (
            f"{self.engine.DEFAULT_SYSTEM_PROMPT}\n\n"
            f"{await self.engine._build_memory_context('', self._voice_session_id)}\n\n"
            "Speak naturally and concisely. Use run_background_task for multi-step work."
        )
        voice_gateway = ToolExecutionGateway(voice_registry, approval_policy="fail_closed")
        if provided_session is not None:
            provided_session.execution_gateway = voice_gateway
            provided_session.voice_tool_names = names | {"run_background_task"}
            provided_session.system_instruction = provided_session.system_instruction or system_instruction
        else:
            self.session = GeminiLiveSession(
                execution_gateway=voice_gateway,
                voice_tool_names=names | {"run_background_task"},
                system_instruction=system_instruction,
            )

    async def _send_mic_worker(self) -> None:
        """Pulls audio chunks from queue and sends them to Gemini Live."""
        while self._is_running:
            try:
                chunk = await asyncio.wait_for(self._audio_queue.get(), timeout=0.5)
                if self.session is not None and self.session.is_active:
                    await self.session.send_audio_chunk(chunk)
            except asyncio.TimeoutError:
                continue
            except Exception as exc:
                if self._is_running:
                    logger.debug("Send mic chunk notice: %s", exc)

    async def _receive_events_worker(self) -> None:
        """Receives Gemini Live audio output and in-stream tool executions."""
        try:
            while self._is_running:
                reconnect_requested = False
                async for event in self.session.receive_events():
                    if not self._is_running:
                        return
                    ev_type = event.get("type")
                    if ev_type == "audio":
                        pcm_data = event.get("data")
                        if pcm_data:
                            AudioIO.play_pcm_chunk(pcm_data)
                        if self.on_status:
                            self.on_status("audio_chunk", len(pcm_data or b""))
                    elif ev_type in ("text", "transcription"):
                        if self.on_status:
                            self.on_status("transcript", event.get("text", ""))
                        role = str(event.get("role", "assistant"))
                        if (ev_type == "transcription" and role in self._transcript_parts
                                and event.get("text") and event.get("finished", True)):
                            self._transcript_parts[role].append(str(event["text"]))
                    elif ev_type == "tool_call":
                        if self.on_status:
                            self.on_status("tool_call", event)
                    elif ev_type == "tool_result":
                        if self.on_status:
                            self.on_status("tool_result", event)
                    elif ev_type == "interrupted":
                        AudioIO.flush_playback()
                        if self.on_status:
                            self.on_status(ev_type, event)
                    elif ev_type == "turn_complete":
                        await self._persist_transcripts()
                        if self.on_status:
                            self.on_status(ev_type, event)
                    elif ev_type == "reconnect_needed":
                        reconnect_requested = True
                        break
                    elif ev_type in ("turn_complete", "session_resumption_update", "tool_call_cancellation"):
                        if self.on_status:
                            self.on_status(ev_type, event)
                if not reconnect_requested:
                    return
                for attempt in range(3):
                    try:
                        await asyncio.sleep(0.5 * (2 ** attempt))
                        await self.session.reconnect()
                        break
                    except Exception as reconnect_exc:
                        if attempt == 2:
                            raise reconnect_exc

        except Exception as exc:
            if self._is_running:
                logger.error("Receive events worker error: %s", exc)

    async def start(self) -> None:
        """Starts live microphone capture and connects to Gemini Live session."""
        if sd is None:
            raise RuntimeError(
                "Cannot start audio hardware streaming: 'sounddevice' (PortAudio) is unavailable on this machine."
            )

        self._loop = asyncio.get_running_loop()
        self._audio_queue = asyncio.Queue(maxsize=50)
        self._is_running = True

        # 1. Connect to Gemini Live API
        try:
            await self._initialize_live_session()
        except Exception:
            self._is_running = False
            raise
        if self.session is not None and not self.session.is_active:
            try:
                await self.session.connect()
            except Exception:
                self._is_running = False
                raise

        # Wire Sentinel live session dispatcher if active
        try:
            from makima.sentinel.event_daemon import get_sentinel_daemon
            sentinel = get_sentinel_daemon()
            if sentinel:
                sentinel.set_live_dispatcher(self.session.send_text_prompt, loop=self._loop)
        except Exception as _e:
            logger.debug("Could not link Sentinel daemon to live voice controller: %s", _e)

        # 2. Start microphone input stream
        try:
            self._mic_stream = sd.InputStream(
                samplerate=AudioIO.DEFAULT_INPUT_RATE,
                channels=1,
                dtype="int16",
                blocksize=1024,
                callback=self._mic_callback,
            )
            self._mic_stream.start()
        except Exception as exc:
            logger.warning("Could not open microphone stream (running in test/headless mode?): %s", exc)

        logger.info("Gemini Live Voice Controller active (Model native audio, Zero TTS)")

        # 3. Launch concurrent send and receive tasks
        self._tasks = [
            asyncio.create_task(self._send_mic_worker()),
            asyncio.create_task(self._receive_events_worker()),
        ]

    async def _persist_transcripts(self) -> None:
        episodic = getattr(self.engine, "episodic_memory", None)
        if episodic is None:
            self._transcript_parts["user"].clear()
            self._transcript_parts["assistant"].clear()
            return
        for role in ("user", "assistant"):
            text = " ".join(part.strip() for part in self._transcript_parts[role] if part.strip()).strip()
            self._transcript_parts[role].clear()
            if text:
                await episodic.store_turn(
                    session_id=self._voice_session_id,
                    role=role,
                    content=text,
                    metadata={"channel": "voice", "source": "gemini_live_transcription"},
                )
        if hasattr(self.engine, "_schedule_memory_consolidation"):
            self.engine._schedule_memory_consolidation(self._voice_session_id)

    async def stop(self) -> None:
        """Cleanly stops voice session and hardware streams."""
        self._is_running = False
        AudioIO.stop_playback()

        for task in list(self._background_tasks):
            task.cancel()
        if self._background_tasks:
            await asyncio.gather(*self._background_tasks, return_exceptions=True)
            self._background_tasks.clear()

        if self._mic_stream is not None:
            try:
                self._mic_stream.stop()
                self._mic_stream.close()
            except Exception as exc:
                logger.debug("Mic stream stop notice: %s", exc)
            self._mic_stream = None

        if self._tasks:
            for t in self._tasks:
                t.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks.clear()

        try:
            from makima.sentinel.event_daemon import get_sentinel_daemon
            sentinel = get_sentinel_daemon()
            if sentinel:
                sentinel.set_live_dispatcher(None)
        except Exception:
            pass

        if self.session is not None:
            try:
                await self._persist_transcripts()
            except Exception:
                logger.debug("Final native voice transcript persistence failed.", exc_info=True)
            await self.session.close()
            self.session = None
        if self._owns_engine and self.engine is not None:
            for service_name in ("episodic_memory", "core_store", "vector_search"):
                service = getattr(self.engine, service_name, None)
                if service is not None:
                    try:
                        await service.close()
                    except Exception:
                        logger.debug("Could not close native voice %s", service_name, exc_info=True)
            router = getattr(self.engine, "router", None)
            if router is not None and hasattr(router, "close"):
                try:
                    result = router.close()
                    if asyncio.iscoroutine(result):
                        await result
                except Exception:
                    logger.debug("Could not close native voice router.", exc_info=True)
            self.engine = None
            self._owns_engine = False
        logger.info("Gemini Live Voice Controller stopped.")
