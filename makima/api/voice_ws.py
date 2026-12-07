"""Browser-to-Gemini Live audio bridge.

The browser sends raw microphone PCM frames to this endpoint.  Gemini's API key
and the Makima tool registry stay on the server; only audio/status frames cross
the browser WebSocket.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import uuid
from typing import Any, Dict, List, Optional, Set

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from makima.api.ws import validate_ws_security
from makima.runtime import load_session_messages
from makima.voice.gemini_live import DEFAULT_LIVE_MODEL, GeminiLiveSession
from makima.tools.registry import get_registry
from makima.tools.selection import ToolExecutionGateway
from makima.tools.registry import ToolRegistry

logger = logging.getLogger("makima.api.voice_ws")
router = APIRouter()
_background_tasks: Set[asyncio.Task] = set()


def _get_sentinel_daemon() -> Any:
    """Return the Windows desktop sentinel only when its platform dependencies exist."""
    try:
        from makima.sentinel.event_daemon import get_sentinel_daemon
        return get_sentinel_daemon()
    except (ImportError, OSError) as exc:
        # The browser voice bridge may run on Linux/container hosts without Win32 APIs.
        logger.debug("Desktop sentinel is unavailable on this platform: %s", exc)
        return None


@router.websocket("/ws/voice")
async def voice_bridge(websocket: WebSocket) -> None:
    """Proxy a browser voice session to Gemini Live without exposing credentials."""
    allowed, reason = validate_ws_security(websocket)
    if not allowed:
        await websocket.close(code=1008, reason=reason)
        return
    await websocket.accept()
    session: Optional[GeminiLiveSession] = None
    receive_task: Optional[asyncio.Task[Any]] = None
    session_id = f"voice_{uuid.uuid4().hex[:12]}"
    send_lock = asyncio.Lock()
    registry = getattr(websocket.app.state, "registry", None) or get_registry(auto_discover=True)
    disabled_tools = lambda: getattr(websocket.app.state, "disabled_tools", set())
    execution_gateway = ToolExecutionGateway(
        registry,
        disabled_tools,
        approval_policy="fail_closed",
    )
    voice_registry = ToolRegistry(name=f"voice-{session_id}")
    voice_tool_names = {
        "search_memory", "play_song", "control_media", "set_volume", "get_volume", "toggle_mute",
        "discover_tools", "run_background_task",
    }
    for name in voice_tool_names - {"discover_tools", "run_background_task"}:
        tool_obj = registry.get(name)
        if tool_obj is not None:
            voice_registry.register_tool(tool_obj)

    task_map: Dict[str, asyncio.Task[Any]] = {}
    transcript_parts: Dict[str, List[str]] = {"user": [], "assistant": []}
    engine = getattr(websocket.app.state, "engine", None)

    def discover_voice_capabilities(query: str) -> Dict[str, Any]:
        """Return a short list; execute broader requests through run_background_task."""
        disabled = set(disabled_tools())
        schemas = [
            schema for schema in registry.get_schemas(format="openai")
            if schema.get("function", {}).get("name") not in disabled
        ]
        selector = getattr(engine, "tool_selector", None)
        if selector is not None:
            ranked = selector.rank_schemas(schemas, query, top_k=5)
            matches = ranked if isinstance(ranked, list) else []
            names = []
            for item in matches:
                schema = item[0] if isinstance(item, tuple) else item
                fn = schema.get("function", {}) if isinstance(schema, dict) else {}
                if fn.get("name"):
                    names.append({"name": fn["name"], "description": fn.get("description", "")})
            return {"tools": names, "next_step": "Use run_background_task to carry out a multi-step request."}
        return {"tools": [], "next_step": "Use run_background_task for broader requests."}

    async def run_background_task(instruction: str) -> Dict[str, Any]:
        if engine is None:
            return {"accepted": False, "error": "Background task engine is unavailable."}
        task_id = f"voice_task_{uuid.uuid4().hex[:10]}"

        async def execute_task() -> None:
            try:
                result = await engine.run(
                    prompt=instruction,
                    tools=execution_gateway,
                    tool_executor=execution_gateway.execute,
                    task="fast_chat",
                    session_id=session_id,
                    thinking_mode="off",
                )
                answer = str(getattr(result, "content", "") or "The task finished without a text result.")
                await send_json({"type": "background_task_result", "task_id": task_id, "status": "completed", "result": answer})
                active = session
                if active is not None and active.is_active:
                    await active.send_text_prompt(f"The background task is complete. Report this result briefly: {answer}")
            except asyncio.CancelledError:
                await send_json({"type": "background_task_result", "task_id": task_id, "status": "cancelled"})
                raise
            except Exception as exc:
                logger.exception("Voice background task %s failed", task_id)
                await send_json({"type": "background_task_result", "task_id": task_id, "status": "failed", "message": str(exc)[:300]})
            finally:
                task_map.pop(task_id, None)

        task = asyncio.create_task(execute_task(), name=task_id)
        task_map[task_id] = task
        active_tasks = getattr(websocket.app.state, "active_tasks", None)
        if isinstance(active_tasks, set):
            active_tasks.add(task)
            task.add_done_callback(active_tasks.discard)
        return {"accepted": True, "task_id": task_id, "message": "Started in the background; I will report back when it finishes."}

    voice_registry.register(
        discover_voice_capabilities,
        name="discover_tools",
        description="Find NEURIX AI capabilities for a request. Use run_background_task to perform broader work.",
        tags=["meta", "discovery", "tools"], read_only=True, parallel_safe=True,
    )
    voice_registry.register(
        run_background_task,
        name="run_background_task",
        description="Run a multi-step request with NEURIX AI's full assistant engine while this voice session stays responsive.",
        tags=["assistant", "background"], requires_approval=False, parallel_safe=False,
    )
    voice_execution_gateway = ToolExecutionGateway(
        voice_registry, disabled_tools, approval_policy="fail_closed"
    )

    async def persist_transcripts() -> None:
        if engine is None or getattr(engine, "episodic_memory", None) is None:
            transcript_parts["user"].clear()
            transcript_parts["assistant"].clear()
            return
        session_store = getattr(websocket.app.state, "session_store", None)
        sync_to_store = (
            session_store is not None
            and session_store.get_session(session_id) is not None
        )
        for role in ("user", "assistant"):
            text = " ".join(part.strip() for part in transcript_parts[role] if part.strip()).strip()
            transcript_parts[role].clear()
            if not text:
                continue
            await engine.episodic_memory.store_turn(
                session_id=session_id, role=role, content=text,
                metadata={"channel": "voice", "source": "gemini_live_transcription"},
            )
            if sync_to_store:
                try:
                    session_store.add_message(
                        session_id,
                        f"voice_{role}_{uuid.uuid4().hex[:10]}",
                        role,
                        text,
                        metadata={"channel": "voice", "source": "gemini_live_transcription"},
                    )
                except Exception as exc:
                    logger.debug("Voice SessionStore mirror skipped: %s", exc)
        if hasattr(engine, "_schedule_memory_consolidation"):
            engine._schedule_memory_consolidation(session_id)

    async def send_json(event: Dict[str, Any]) -> None:
        event.setdefault("session_id", session_id)
        async with send_lock:
            await websocket.send_json(event)

    async def forward_events(active_session: GeminiLiveSession) -> None:
        try:
            while active_session.is_active:
                reconnect_requested = False
                async for event in active_session.receive_events():
                    event_type = event.get("type")
                    if event_type == "audio":
                        data = event.get("data")
                        if data:
                            async with send_lock:
                                await websocket.send_bytes(data)
                    else:
                        await send_json({k: v for k, v in event.items() if k != "data"})
                    if event_type == "transcription":
                        role = str(event.get("role", ""))
                        if role in transcript_parts and event.get("text") and event.get("finished", True):
                            transcript_parts[role].append(str(event["text"]))
                    elif event_type == "turn_complete":
                        await persist_transcripts()
                    elif event_type == "reconnect_needed":
                        reconnect_requested = True
                        break
                if not reconnect_requested:
                    break
                reconnected = False
                for attempt in range(3):
                    await send_json({"type": "voice_reconnecting", "attempt": attempt + 1})
                    await asyncio.sleep(0.5 * (2 ** attempt) + random.uniform(0.0, 0.25))
                    try:
                        await active_session.reconnect()
                        await send_json({"type": "voice_ready", "model": active_session.model, "voice_name": active_session.voice_name, "resumed": True})
                        reconnected = True
                        break
                    except Exception as reconnect_exc:
                        logger.warning("Voice session resume attempt %s failed: %s", attempt + 1, reconnect_exc)
                if not reconnected:
                    await send_json({"type": "voice_error", "message": "Voice session could not be resumed. Please reconnect."})
                    break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Gemini Live receive loop failed: %s", exc)
            await send_json({"type": "voice_error", "message": str(exc)})

    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break

            binary = message.get("bytes")
            if binary is not None:
                if session and session.is_active:
                    await session.send_audio_chunk(binary)
                continue

            raw = message.get("text")
            if not raw:
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                await send_json({"type": "voice_error", "message": "Malformed voice control message."})
                continue

            if not isinstance(payload, dict):
                await send_json({"type": "voice_error", "message": "Voice control message must be a JSON object."})
                continue

            event_type = payload.get("type")
            if event_type == "start":
                if session and session.is_active:
                    await send_json({"type": "voice_ready", "model": session.model, "already_active": True})
                    continue
                requested_session_id = str(payload.get("session_id") or "").strip()[:160]
                if requested_session_id:
                    session_id = requested_session_id
                ui_cfg = getattr(websocket.app.state, "ui_settings", {}) or {}
                requested_model = str(payload.get("model") or ui_cfg.get("voice_model") or DEFAULT_LIVE_MODEL)
                requested_voice = str(payload.get("voice_name") or ui_cfg.get("voice_name") or "Aoede")
                memory_ctx = await engine._build_memory_context("", session_id) if engine is not None else ""
                recent_ctx = ""
                if requested_session_id and engine is not None and getattr(engine, "episodic_memory", None) is not None:
                    try:
                        recent_msgs = await load_session_messages(engine, session_id, limit=12)
                        lines = [
                            f"{m.role.upper()}: {(m.content or '').strip()[:300]}"
                            for m in recent_msgs
                            if m.role in ("user", "assistant") and (m.content or "").strip()
                        ]
                        if lines:
                            recent_ctx = "<recent_conversation>\n" + "\n".join(lines[-8:])[:2000] + "\n</recent_conversation>"
                    except Exception as exc:
                        logger.debug("Voice recent history preload skipped: %s", exc)
                session = GeminiLiveSession(
                    model=requested_model,
                    voice_name=requested_voice,
                    execution_gateway=voice_execution_gateway,
                    voice_tool_names=voice_tool_names,
                    system_instruction=(
                        f"{getattr(engine, 'DEFAULT_SYSTEM_PROMPT', '')}\n\n"
                        f"{memory_ctx}\n\n"
                        f"{recent_ctx}\n\n"
                        "You are speaking aloud. Keep spoken responses concise and natural; do not use markdown. "
                        "For multi-step work, start run_background_task and continue the conversation while it runs."
                    ),
                )
                try:
                    await session.connect()
                    receive_task = asyncio.create_task(forward_events(session))
                    _background_tasks.add(receive_task)
                    receive_task.add_done_callback(_background_tasks.discard)
                    sentinel = _get_sentinel_daemon()
                    if sentinel:
                        sentinel.set_live_dispatcher(
                            session.send_text_prompt,
                            loop=asyncio.get_running_loop(),
                        )
                    await send_json({"type": "voice_ready", "model": session.model, "voice_name": session.voice_name})
                except Exception as exc:
                    await send_json({"type": "voice_error", "message": str(exc)})
                    await session.close()
                    session = None
            elif event_type == "stop":
                sentinel = _get_sentinel_daemon()
                if sentinel:
                    sentinel.set_live_dispatcher(None)
                if receive_task:
                    _background_tasks.discard(receive_task)
                    receive_task.cancel()
                    await asyncio.gather(receive_task, return_exceptions=True)
                    receive_task = None
                for task in list(task_map.values()):
                    task.cancel()
                if task_map:
                    await asyncio.gather(*task_map.values(), return_exceptions=True)
                if session:
                    await session.close()
                    session = None
                await send_json({"type": "voice_stopped"})
            elif event_type == "ping":
                await send_json({"type": "voice_pong"})
            else:
                await send_json({"type": "voice_error", "message": f"Unsupported voice event '{event_type}'."})
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.exception("Voice WebSocket failed: %s", exc)
    finally:
        sentinel = _get_sentinel_daemon()
        if sentinel:
            sentinel.set_live_dispatcher(None)
        if receive_task:
            receive_task.cancel()
            await asyncio.gather(receive_task, return_exceptions=True)
        for task in list(task_map.values()):
            task.cancel()
        if task_map:
            await asyncio.gather(*task_map.values(), return_exceptions=True)
        try:
            await persist_transcripts()
        except Exception:
            logger.debug("Final voice transcript persistence failed.", exc_info=True)
        if session:
            await session.close()
