"""Makima v2 real-time WebSocket protocol with task correlation and cancel."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import time
import uuid
from typing import Any, Dict, Optional, Set, Tuple

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from makima.core.engine import HermesAgentEngine
from makima.provider.adapters.base import ProviderResponse
from makima.runtime import (
    build_engine,
    build_registry,
    rehydrate_combined_session_history,
)
from makima.tools.registry import ToolRegistry
from makima.tools.selection import ToolExecutionGateway, classify_tool_risk

logger = logging.getLogger("makima.api.ws")
router = APIRouter()

pending_permissions: Dict[str, asyncio.Future[bool]] = {}
_background_tasks: Set[asyncio.Task] = set()


def _is_destructive_tool(name: str, args: Optional[Dict[str, Any]] = None) -> bool:
    """Return True if the tool name or serialized arguments require interactive HITL approval."""
    return bool(classify_tool_risk(name, args).get("requires_approval"))


def validate_ws_security(websocket: WebSocket) -> Tuple[bool, str]:
    """Validate allowed UI origin and optional MAKIMA_REQUIRE_WS_TOKEN auth token."""
    origin = websocket.headers.get("origin", "").rstrip("/")
    allowed_origins = {
        o.strip().rstrip("/").lower()
        for o in getattr(websocket.app.state, "allowed_ui_origins", [])
        if isinstance(o, str) and o.strip()
    }
    if origin and origin.lower() not in allowed_origins:
        return False, "Origin is not allowed for this local Makima instance."

    require_token = os.getenv("MAKIMA_REQUIRE_WS_TOKEN", "").strip().lower() in {"1", "true", "yes", "on"}
    if require_token:
        expected = os.getenv("MAKIMA_AUTH_TOKEN", "")
        auth_header = websocket.headers.get("authorization", "").strip()
        bearer_token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        provided = websocket.query_params.get("token") or websocket.headers.get("x-makima-token") or bearer_token
        if not expected or not provided or not secrets.compare_digest(provided, expected):
            return False, "Valid WebSocket authentication token required."

    return True, ""


def _nested_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    nested = payload.get("payload")
    return nested if isinstance(nested, dict) else {}


def _task_id(payload: Dict[str, Any]) -> str:
    value = payload.get("task_id") or _nested_payload(payload).get("task_id")
    return str(value or f"task_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}")


def _session_id(payload: Dict[str, Any], store: Any) -> str:
    value = payload.get("session_id") or _nested_payload(payload).get("session_id")
    if value:
        session_id = str(value)[:160]
        if store.get_session(session_id):
            return session_id
        try:
            res = store.create_session(
                title=str(payload.get("title") or payload.get("content") or "New session")[:60],
                session_id=session_id,
            )
            if res and res.get("id"):
                return str(res["id"])
        except Exception:
            pass
        return session_id
    try:
        created = store.create_session(str(payload.get("title") or "New session"))
        created_id = created.get("id") if isinstance(created, dict) else None
        if created_id:
            return str(created_id)
    except Exception as exc:
        # A local/read-only or temporarily locked session database must not
        # strand the WebSocket task before it can emit tool/approval events.
        # Continue with an in-memory correlation id and let persistence recover
        # on the next writable turn.
        logger.warning("Session creation unavailable; using ephemeral WebSocket session: %s", exc)
    return f"ws_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"


def _attachment_context(payload: Dict[str, Any]) -> str:
    """Turn bounded client-side attachment metadata into model context.

    The local UI deliberately sends text previews instead of writing arbitrary
    uploads to disk.  Keep this boundary strict so a client cannot inflate a
    prompt or smuggle path-like names into tool instructions.
    """
    raw_attachments = payload.get("attachments")
    if not isinstance(raw_attachments, list):
        return ""
    lines = []
    for item in raw_attachments[:5]:
        if not isinstance(item, dict):
            continue
        raw_name = str(item.get("name") or "unnamed-file")[:180]
        name = re.sub(r"[^A-Za-z0-9._()\- ]", "_", raw_name).strip() or "unnamed-file"
        mime_type = str(item.get("mime_type") or "application/octet-stream")[:100]
        try:
            size = max(0, min(int(item.get("size") or 0), 8 * 1024 * 1024))
        except (TypeError, ValueError):
            size = 0
        preview = item.get("text_preview")
        if isinstance(preview, str) and preview:
            lines.append(f"[Attached file: {name}]\n{preview[:120_000]}")
        else:
            lines.append(f"[Attached file: {name} ({mime_type}, {size} bytes; no text preview available)]")
    return "\n\n".join(lines)


@router.websocket("/ws")
async def websocket_bridge(websocket: WebSocket) -> None:
    """Serve the Makima event stream without blocking the receive loop."""
    allowed, reason = validate_ws_security(websocket)
    if not allowed:
        await websocket.close(code=1008, reason=reason)
        return
    await websocket.accept()
    engine: Optional[HermesAgentEngine] = getattr(websocket.app.state, "engine", None)
    registry: ToolRegistry = getattr(websocket.app.state, "registry", None) or build_registry()
    execution_gateway = ToolExecutionGateway(
        registry,
        lambda: getattr(websocket.app.state, "disabled_tools", set()),
    )
    session_store = getattr(websocket.app.state, "session_store", None)
    running: Dict[str, asyncio.Task[Any]] = {}
    conn_perms: set[str] = set()
    send_lock = asyncio.Lock()
    connection_session_id: Optional[str] = None

    async def send(event: Dict[str, Any], task_id: Optional[str] = None) -> None:
        if task_id and "task_id" not in event:
            event["task_id"] = task_id
        try:
            async with send_lock:
                await websocket.send_json(event)
        except Exception as exc:
            logger.debug("WebSocket send failed: %s", exc)

    async def run_message(payload: Dict[str, Any], current_task_id: str) -> None:
        nonlocal engine, connection_session_id
        nested = _nested_payload(payload)
        req_session_id = payload.get("session_id") or nested.get("session_id")
        if req_session_id:
            if session_store:
                current_session_id = _session_id(payload, session_store)
            else:
                current_session_id = str(req_session_id)[:160]
            connection_session_id = current_session_id
        elif connection_session_id:
            current_session_id = connection_session_id
        elif session_store:
            current_session_id = _session_id(payload, session_store)
            connection_session_id = current_session_id
        else:
            current_session_id = ""

        user_message_id = str(payload.get("message_id") or f"message_{current_task_id}")[:160]
        if engine is None:
            engine = getattr(websocket.app.state, "engine", None)
            if engine is None:
                engine = build_engine(registry=registry)
                websocket.app.state.engine = engine

        content = payload.get("content")
        if content is None:
            content = nested.get("text", "")
        content = str(content).strip()
        attachment_context = _attachment_context(payload)
        if attachment_context:
            content = f"{content}\n\nAttached files:\n{attachment_context}".strip()
        if not content:
            await send({"type": "error", "message": "Field 'content' cannot be empty in 'user_message'."}, current_task_id)
            return

        if session_store:
            session_store.add_message(current_session_id, user_message_id, "user", content, metadata={"operation": payload.get("operation", "send")})

        ui_cfg = getattr(websocket.app.state, "ui_settings", {}) or {}
        active_task = payload.get("task", "fast_chat")
        raw_backend = payload.get("backend") or payload.get("provider") or ui_cfg.get("active_backend") or None
        preferred_backend = (
            str(raw_backend).strip()
            if raw_backend and str(raw_backend).strip().lower() != "auto"
            else None
        )

        try:
            session_messages = await rehydrate_combined_session_history(
                engine=engine,
                session_store=session_store,
                session_id=current_session_id or None,
                current_prompt=content,
                active_task=active_task,
                preferred_backend=preferred_backend,
                tool_schemas=execution_gateway.get_schemas(),
                exclude_message_ids={user_message_id},
                strip_empty_store=True,
            )
        except Exception as rehydrate_exc:
            logger.warning("Combined session history rehydration failed for '%s': %s", current_session_id, rehydrate_exc)
            session_messages = []

        await send({"type": "status", "stage": "planning", "session_id": current_session_id, "message_id": user_message_id}, current_task_id)

        executed_tool_trace: list[str] = []
        executed_steps: list[Dict[str, Any]] = []

        def _safe_serialize(val: Any) -> Any:
            if val is None or isinstance(val, (int, float, bool, str)):
                return val
            if isinstance(val, (list, tuple)):
                return [_safe_serialize(x) for x in val[:50]]
            if isinstance(val, dict):
                return {str(k): _safe_serialize(v) for k, v in list(val.items())[:50]}
            return str(val)

        def _format_tool_trace_entry(name: str, args: Dict[str, Any], res: Any) -> str:
            key_parts = []
            for k in ("action", "url", "query", "selector", "index", "text", "app_name", "path"):
                if k in args and args[k] is not None and str(args[k]).strip():
                    val = str(args[k]).strip().replace("\n", " ")[:100]
                    key_parts.append(f"{k}='{val}'")
            arg_summary = ", ".join(key_parts)
            status = "ok"
            if isinstance(res, dict):
                if res.get("success") is False or res.get("error"):
                    status = f"error({str(res.get('error') or 'failed')[:60]})"
                elif res.get("url") or res.get("current_url"):
                    u = str(res.get("url") or res.get("current_url"))[:100]
                    status = f"ok(url={u})"
            elif isinstance(res, str) and (
                res.startswith("[TOOL_FAILED")
                or res.startswith("[TOOL_DISABLED")
                or res.startswith("[TOOL_PERMISSION_DENIED")
                or res.startswith("[TOOL_APPROVAL_DENIED")
                or res.startswith("[GUARDRAIL_BLOCKED")
                or res.startswith("[IDEMPOTENCY_CONFLICT")
            ):
                status = res[:80]
            return f"{name}({arg_summary}) -> {status}"

        async def ws_tool_executor(name: str, args: Dict[str, Any]) -> Any:
            call_id = f"call_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
            start_ts = time.time()
            stage_display = f"Executing {name}..."
            if name == "browser_interact":
                action_name = str((args or {}).get("action") or "").lower()
                stage_display = f"Browsing live web ({action_name})..." if action_name else "Browsing live web..."
            elif name in ("web_search", "search_web"):
                q_text = str((args or {}).get("query") or "")[:30]
                stage_display = f"Searching web: '{q_text}'..." if q_text else "Searching web..."
            elif name in ("fetch_page", "fetch_web_page"):
                stage_display = "Fetching webpage content..."
            elif name in ("execute_command", "run_command"):
                c_text = str((args or {}).get("command") or "")[:30]
                stage_display = f"Running command: '{c_text}'..." if c_text else "Executing command..."

            step_entry: Dict[str, Any] = {
                "id": call_id,
                "type": "tool",
                "name": name,
                "stage": stage_display,
                "arguments": _safe_serialize(args or {}),
                "status": "running",
                "timestamp": int(start_ts * 1000),
            }
            executed_steps.append(step_entry)

            await send({"type": "tool_call", "id": call_id, "name": name, "arguments": args}, current_task_id)

            async def ws_approval_handler(
                tool_name: str,
                tool_args: Dict[str, Any],
                risk_info: Dict[str, Any],
            ) -> bool:
                perm_id = f"perm_{uuid.uuid4().hex[:12]}"
                loop = asyncio.get_running_loop()
                fut: asyncio.Future[bool] = loop.create_future()
                pending_permissions[perm_id] = fut
                conn_perms.add(perm_id)
                step_entry["status"] = "awaiting_approval"
                step_entry["permission_id"] = perm_id
                await send({
                    "type": "permission_request",
                    "permission_id": perm_id,
                    "call_id": call_id,
                    "tool": tool_name,
                    "arguments": _safe_serialize(tool_args or {}),
                    "risk_level": risk_info.get("risk_level"),
                    "reason": risk_info.get("reason"),
                    "task_id": current_task_id,
                }, current_task_id)
                await send({
                    "type": "status",
                    "stage": f"Waiting for user approval to execute {tool_name}...",
                    "tool": tool_name,
                }, current_task_id)
                try:
                    approved_choice = bool(await asyncio.wait_for(fut, timeout=120.0))
                except asyncio.TimeoutError:
                    approved_choice = False
                finally:
                    pending_permissions.pop(perm_id, None)
                    conn_perms.discard(perm_id)
                if approved_choice:
                    step_entry["status"] = "running"
                    await send({"type": "status", "stage": stage_display, "tool": tool_name}, current_task_id)
                return approved_choice

            await send({"type": "status", "stage": stage_display, "tool": name}, current_task_id)
            try:
                result = await execution_gateway.execute(
                    name,
                    args,
                    approval_handler=ws_approval_handler,
                )
            except Exception as err:
                result = f"[TOOL_FAILED: {name}] {type(err).__name__}: {str(err)}"
            try:
                executed_tool_trace.append(_format_tool_trace_entry(name, args or {}, result))
            except Exception:
                pass

            duration_ms = int((time.time() - start_ts) * 1000)
            is_err = False
            err_text: Optional[str] = None
            if isinstance(result, str) and (
                result.startswith("[TOOL_FAILED")
                or result.startswith("[TOOL_DISABLED")
                or result.startswith("[TOOL_PERMISSION_DENIED")
                or result.startswith("[TOOL_APPROVAL_DENIED")
                or result.startswith("[GUARDRAIL_BLOCKED")
                or result.startswith("[IDEMPOTENCY_CONFLICT")
            ):
                is_err = True
                err_text = result[:120]
            elif isinstance(result, dict) and (result.get("success") is False or result.get("error")):
                is_err = True
                err_text = str(result.get("error") or "failed")[:120]

            step_entry["status"] = "failed" if is_err else "completed"
            step_entry["result"] = _safe_serialize(result)
            step_entry["durationMs"] = duration_ms
            if is_err:
                step_entry["error"] = err_text

            await send({"type": "tool_result", "id": call_id, "name": name, "result": result, "duration_ms": duration_ms}, current_task_id)
            if is_err:
                await send({
                    "type": "status",
                    "stage": f"⚠️ {name} failed — trying alternate approach...",
                    "tool": name,
                    "error": err_text,
                }, current_task_id)
            return result

        turn_emitted_status = False
        turn_has_streamed = False
        needs_turn_break = False

        async def ws_on_chunk(delta: str) -> None:
            nonlocal turn_emitted_status, turn_has_streamed, needs_turn_break
            if not delta:
                return
            out_delta = f"\n\n{delta}" if needs_turn_break else delta
            needs_turn_break = False
            turn_has_streamed = True
            if not turn_emitted_status:
                turn_emitted_status = True
                await send({"type": "status", "stage": "generating_response", "session_id": current_session_id}, current_task_id)
            await send({"type": "chunk", "delta": out_delta, "session_id": current_session_id}, current_task_id)

        async def on_turn_end(turn: int, response: ProviderResponse) -> None:
            nonlocal turn_emitted_status, turn_has_streamed, needs_turn_break
            if response.tool_calls and response.content and response.content.strip():
                content_text = response.content.strip()
                executed_steps.append({
                    "id": f"thought_{turn}_{int(time.time() * 1000)}",
                    "type": "thought",
                    "stage": content_text,
                    "status": "completed",
                    "timestamp": int(time.time() * 1000),
                })
                # Stream intermediate assistant thought / explanation so user sees it in real-time
                await send({
                    "type": "thought",
                    "content": content_text,
                    "turn": turn,
                    "session_id": current_session_id,
                }, current_task_id)
            if response.tool_calls and turn_has_streamed:
                needs_turn_break = True
            turn_emitted_status = False
            turn_has_streamed = False
            stage = "dispatching_tools" if response.tool_calls else "generating_response"
            await send({"type": "status", "stage": stage, "turn": turn}, current_task_id)

        try:
            thinking_mode = payload.get("thinking_mode") or ui_cfg.get("thinking_mode")
            resolved_temp = payload.get("temperature")
            if resolved_temp is None:
                try:
                    resolved_temp = float(ui_cfg.get("temperature", 0.2))
                except (ValueError, TypeError):
                    resolved_temp = 0.2
            result = await engine.run(
                prompt=content,
                messages=session_messages,
                system_prompt=payload.get("system_prompt") or ui_cfg.get("system_prompt") or None,
                tools=execution_gateway,
                tool_executor=ws_tool_executor,
                task=active_task,
                temperature=resolved_temp,
                max_turns=payload.get("max_turns"),
                preferred_backend=preferred_backend,
                on_turn_end=on_turn_end,
                on_chunk=ws_on_chunk,
                session_id=current_session_id or None,
                thinking_mode=thinking_mode,
                history_preloaded=bool(session_messages),
            )
            await send({
                "type": "message", "content": result.content, "model": result.model_used,
                "turn_count": result.turn_count, "completed": result.completed,
                "finish_reason": result.finish_reason, "latency_ms": result.latency_ms,
                "artifacts": getattr(result, "artifacts", None) or [],
                "suggestions": getattr(result, "suggestions", None) or [],
                "steps": executed_steps,
                "session_id": current_session_id,
                "message_id": f"assistant_{current_task_id}",
                "parent_message_id": user_message_id,
                "variant_id": str(payload.get("variant_id") or "default"),
            }, current_task_id)
            if session_store:
                session_store.add_message(
                    current_session_id,
                    f"assistant_{current_task_id}",
                    "assistant",
                    result.content,
                    parent_message_id=user_message_id,
                    variant_id=str(payload.get("variant_id") or "default"),
                    metadata={
                        "model": result.model_used,
                        "finish_reason": result.finish_reason,
                        "suggestions": getattr(result, "suggestions", None) or [],
                        "tool_trace": executed_tool_trace[:12],
                        "steps": executed_steps,
                    },
                )
            await send({"type": "status", "stage": "completed", "latency_ms": result.latency_ms}, current_task_id)
        except asyncio.CancelledError:
            if executed_steps and executed_steps[-1].get("status") in ("running", "awaiting_approval"):
                executed_steps[-1]["status"] = "failed"
                executed_steps[-1]["error"] = "Cancelled by client"
            try:
                if session_store:
                    session_store.add_message(
                        current_session_id,
                        f"assistant_{current_task_id}",
                        "assistant",
                        "Task cancelled.",
                        parent_message_id=user_message_id,
                        metadata={
                            "cancelled": True,
                            "tool_trace": executed_tool_trace[:12],
                            "steps": executed_steps,
                        },
                    )
                await send({"type": "task_cancelled", "reason": "cancelled_by_client", "steps": executed_steps}, current_task_id)
                await send({"type": "status", "stage": "cancelled"}, current_task_id)
            except Exception as e:
                logger.debug("Exception during cancel cleanup: %s", e)
            raise
        except Exception as run_exc:
            logger.error("Error during agent execution: %s", run_exc, exc_info=True)
            if executed_steps and executed_steps[-1].get("status") in ("running", "awaiting_approval"):
                executed_steps[-1]["status"] = "failed"
                executed_steps[-1]["error"] = str(run_exc)[:200]
            if session_store:
                session_store.add_message(
                    current_session_id,
                    f"assistant_{current_task_id}",
                    "assistant",
                    "NEURIX AI could not complete this task.",
                    parent_message_id=user_message_id,
                    metadata={
                        "error": type(run_exc).__name__,
                        "tool_trace": executed_tool_trace[:12],
                        "steps": executed_steps,
                    },
                )
            await send({"type": "error", "message": str(run_exc), "steps": executed_steps, "session_id": current_session_id, "message_id": f"assistant_{current_task_id}"}, current_task_id)
            await send({"type": "status", "stage": "error"}, current_task_id)
        finally:
            running.pop(current_task_id, None)
            active_set = getattr(websocket.app.state, "active_tasks", None)
            if active_set is not None:
                current_t = asyncio.current_task()
                if current_t:
                    active_set.discard(current_t)

    try:
        while True:
            try:
                raw_data = await websocket.receive_text()
            except WebSocketDisconnect:
                break
            except Exception as exc:
                logger.warning("Error receiving WebSocket frame: %s", exc)
                break

            try:
                payload = json.loads(raw_data)
            except Exception:
                await send({"type": "error", "message": "Malformed JSON payload received."})
                continue

            if not isinstance(payload, dict):
                await send({"type": "error", "message": "Expected JSON object dictionary payload."})
                continue

            msg_type = payload.get("type")
            if msg_type == "ping":
                await send({"type": "pong", "timestamp": time.time()})
            elif msg_type == "cancel_task":
                cancel_id = str(payload.get("task_id") or _nested_payload(payload).get("task_id") or "")
                task = running.get(cancel_id)
                if not task and len(running) == 1:
                    cancel_id, task = next(iter(running.items()))
                if task and not task.done():
                    task.cancel()
                else:
                    await send({"type": "task_cancelled", "reason": "task_not_running"}, cancel_id or None)
            elif msg_type == "permission_response":
                perm_id = str(payload.get("permission_id") or payload.get("id") or "").strip()
                if not perm_id or perm_id not in conn_perms:
                    await send({"type": "error", "message": "Unknown or unauthorized permission_id for this connection."})
                    continue
                raw_allowed = payload.get("allowed", False)
                allowed_choice = (
                    raw_allowed
                    if isinstance(raw_allowed, bool)
                    else str(raw_allowed).strip().lower() in {"1", "true", "yes"}
                )
                fut = pending_permissions.pop(perm_id, None)
                conn_perms.discard(perm_id)
                if fut and not fut.done():
                    fut.set_result(allowed_choice)
            elif msg_type == "user_message":
                current_task_id = _task_id(payload)
                previous = running.get(current_task_id)
                if previous and not previous.done():
                    await send({"type": "error", "message": "task_id is already running"}, current_task_id)
                    continue
                new_task = asyncio.create_task(run_message(payload, current_task_id))
                _background_tasks.add(new_task)
                new_task.add_done_callback(_background_tasks.discard)
                running[current_task_id] = new_task
                active_set = getattr(websocket.app.state, "active_tasks", None)
                if active_set is not None:
                    active_set.add(new_task)
            else:
                await send({
                    "type": "error",
                    "message": (
                        f"Unsupported message type '{msg_type}'. "
                        "Expected 'user_message', 'cancel_task', 'permission_response', or 'ping'."
                    ),
                })
    finally:
        for pid in list(conn_perms):
            fut = pending_permissions.pop(pid, None)
            if fut and not fut.done():
                fut.set_result(False)
        conn_perms.clear()
        # Note: In-flight agent tasks are decoupled from transient browser disconnects (e.g. back button / refresh).
        # They continue running in the background and persist their completed message to SessionStore.
        # Explicit cancel is handled via 'cancel_task' or lifespan shutdown.
        logger.info("WebSocket disconnected (%d task(s) continuing in background).", len(running))
