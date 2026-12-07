"""
Makima v2 — Gemini Live Bidirectional Multimodal Audio Stream.
Architectural Pattern: Full-duplex WebSocket stream using google-genai SDK.
Zero-Hardcoding Guarantee: Dynamic credential resolution and live tool registration.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, AsyncIterator, Dict, List, Optional

import google.genai as genai
from google.genai import types

from makima.config import get_settings
from makima.tools.registry import get_registry
from makima.tools.selection import ToolExecutionGateway
from makima.core.prompts import DEFAULT_HERMES_SYSTEM_PROMPT

logger = logging.getLogger(__name__)


def sanitize_gemini_live_schema(raw: Any) -> Any:
    """
    Sanitizes JSON schemas specifically for strict Gemini Live WebSocket API.
    Reuses core Gemini schema normalization (union/nullable unwrapping, $ref/$defs
    handling) and strips Live bidiGenerateContent unsupported meta fields.
    """
    from makima.provider.adapters.gemini import _sanitize_gemini_schema

    def _strip_live_disallowed(node: Any) -> Any:
        if not isinstance(node, dict):
            return node
        cleaned: Dict[str, Any] = {}
        for k, v in node.items():
            if k in (
                "additionalProperties",
                "additional_properties",
                "$schema",
                "$id",
                "$comment",
                "$defs",
                "definitions",
                "defs",
                "title",
            ):
                continue
            if k == "properties" and isinstance(v, dict):
                cleaned["properties"] = {
                    p_name: _strip_live_disallowed(p_val)
                    for p_name, p_val in v.items()
                }
                continue
            if isinstance(v, dict):
                cleaned[k] = _strip_live_disallowed(v)
            elif isinstance(v, list):
                cleaned[k] = [
                    _strip_live_disallowed(x) if isinstance(x, dict) else x
                    for x in v
                ]
            else:
                cleaned[k] = v
        if "properties" in cleaned and "type" not in cleaned:
            cleaned["type"] = "object"
        return cleaned

    return _strip_live_disallowed(_sanitize_gemini_schema(raw))


DEFAULT_LIVE_MODEL = "gemini-3.8-live"

FALLBACK_LIVE_MODELS: List[str] = [
    DEFAULT_LIVE_MODEL,
    "gemini-2.5-flash-native-audio-latest",
    "gemini-3.1-flash-live-preview",
    "gemini-3.8-live-extended-thinking",
    "gemini-2.5-flash-native-audio-preview-12-2025",
]

_cached_live_catalog: Optional[List[Dict[str, Any]]] = None
_cached_live_catalog_time: float = 0.0


def get_fallback_live_catalog() -> List[Dict[str, Any]]:
    """Returns curated fallback live models catalog if API is offline."""
    return [
        {
            "id": DEFAULT_LIVE_MODEL,
            "name": "Gemini 3.8 Live (Recommended)",
            "description": "Native multimodal real-time voice streaming with ultra-low latency.",
            "input_token_limit": 131072,
            "output_token_limit": 65536,
        },
        {
            "id": "gemini-2.5-flash-native-audio-latest",
            "name": "Gemini 2.5 Flash Native Audio",
            "description": "Fast native bidirectional audio streaming model.",
            "input_token_limit": 131072,
            "output_token_limit": 65536,
        },
        {
            "id": "gemini-3.1-flash-live-preview",
            "name": "Gemini 3.1 Flash Live Preview",
            "description": "Experimental low-latency streaming preview.",
            "input_token_limit": 131072,
            "output_token_limit": 65536,
        },
        {
            "id": "gemini-3.8-live-extended-thinking",
            "name": "Gemini 3.8 Live Extended Thinking",
            "description": "Live bidirectional audio with extended internal reasoning.",
            "input_token_limit": 131072,
            "output_token_limit": 65536,
        },
        {
            "id": "gemini-2.5-flash-native-audio-preview-12-2025",
            "name": "Gemini 2.5 Flash Native Audio Preview (12-2025)",
            "description": "Preview native bidirectional audio streaming model.",
            "input_token_limit": 131072,
            "output_token_limit": 65536,
        },
    ]


async def get_live_models_catalog(
    api_key: Optional[str] = None,
    force_refresh: bool = False,
) -> List[Dict[str, Any]]:
    """
    Dynamically queries Google Gemini API models.list() and filters for models
    that support bidirectional live audio streaming ('bidiGenerateContent').
    Caches result for 10 minutes to avoid redundant API requests.
    """
    global _cached_live_catalog, _cached_live_catalog_time
    now = time.monotonic()
    if not force_refresh and _cached_live_catalog is not None and (now - _cached_live_catalog_time) < 600.0:
        return _cached_live_catalog

    resolved_key = (
        api_key
        or os.getenv("GEMINI_API_KEY")
        or os.getenv("GOOGLE_API_KEY")
    )
    if not resolved_key:
        try:
            settings = get_settings()
            if hasattr(settings, "providers") and hasattr(settings.providers, "backends"):
                g_backend = settings.providers.backends.get("gemini")
                if g_backend:
                    resolved_key = getattr(g_backend, "api_key", None)
        except Exception:
            pass

    if not resolved_key:
        return get_fallback_live_catalog()

    def _fetch_from_api() -> List[Dict[str, Any]]:
        client = genai.Client(api_key=resolved_key)
        bidi_models: List[Dict[str, Any]] = []
        for m in client.models.list():
            actions = getattr(m, "supported_actions", []) or []
            if "bidiGenerateContent" in actions:
                clean_name = m.name.replace("models/", "")
                bidi_models.append({
                    "id": clean_name,
                    "name": getattr(m, "display_name", None) or clean_name,
                    "description": getattr(m, "description", "") or "",
                    "input_token_limit": getattr(m, "input_token_limit", 0),
                    "output_token_limit": getattr(m, "output_token_limit", 0),
                })
        return bidi_models

    try:
        catalog = await asyncio.to_thread(_fetch_from_api)
        if catalog:
            _cached_live_catalog = catalog
            _cached_live_catalog_time = now
            return catalog
    except Exception as exc:
        logger.warning("Failed to fetch live models catalog from Gemini API: %s", exc)

    return get_fallback_live_catalog()


def get_live_model() -> str:
    """
    Dynamically resolves the Live API model without hardcoding.
    Priority:
    1. Environment variable (MAKIMA_LIVE_MODEL / GEMINI_LIVE_MODEL / MAKIMA_VOICE__MODEL)
    2. settings.yaml (voice.model)
    3. Fallback default (DEFAULT_LIVE_MODEL)
    """
    for env_key in ("MAKIMA_LIVE_MODEL", "GEMINI_LIVE_MODEL", "MAKIMA_VOICE__MODEL"):
        env_val = (os.getenv(env_key) or "").strip()
        if env_val:
            return env_val

    try:
        settings = get_settings()
        voice_cfg = getattr(settings, "voice", None)
        cfg_model = str(getattr(voice_cfg, "model", "") or "").strip() if voice_cfg else ""
        if cfg_model:
            return cfg_model
    except Exception:
        pass

    return DEFAULT_LIVE_MODEL


def get_voice_name() -> str:
    """
    Dynamically resolves the Live voice persona without hardcoding.
    Options: Aoede, Charon, Fenrir, Kore, Puck.
    """
    for env_key in ("MAKIMA_VOICE_NAME", "MAKIMA_VOICE__VOICE_NAME"):
        env_val = (os.getenv(env_key) or "").strip()
        if env_val:
            return env_val

    try:
        settings = get_settings()
        voice_cfg = getattr(settings, "voice", None)
        cfg_voice = str(getattr(voice_cfg, "voice_name", "") or "").strip() if voice_cfg else ""
        if cfg_voice:
            return cfg_voice
    except Exception:
        pass

    return "Aoede"


DEFAULT_VOICE_SYSTEM_INSTRUCTION = (
    DEFAULT_HERMES_SYSTEM_PROMPT
    + "\n\nVOICE RESPONSE RULES:\n"
    + "Speak naturally and concisely. Do not speak markdown, code blocks, or long file paths aloud. "
    + "Use the available voice tools for immediate media actions. Start multi-step requests with "
    + "run_background_task and report the result when it completes.\n"
    + "SEMANTIC PROACTIVITY RULES: For [SYSTEM_EVENT] prompts, act or give one brief spoken update when useful; REMAIN COMPLETELY SILENT for trivial or non-actionable events."
)


class GeminiLiveSession:
    """
    Manages a real-time full-duplex WebSocket session with Gemini Live API.
    Supports continuous 16kHz PCM audio streaming, barge-in detection,
    and in-stream tool execution via Makima's ToolRegistry.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        voice_name: Optional[str] = None,
        system_instruction: Optional[str] = None,
        execution_gateway: Optional[ToolExecutionGateway] = None,
        enable_google_search: bool = True,
        voice_tool_names: Optional[set[str]] = None,
    ) -> None:
        self.settings = get_settings()
        backend_key = None
        if hasattr(self.settings, "providers") and hasattr(self.settings.providers, "backends"):
            g_backend = self.settings.providers.backends.get("gemini")
            if g_backend:
                backend_key = getattr(g_backend, "api_key", None)
        self.api_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or backend_key
        self.model = model or get_live_model()
        self.voice_name = voice_name or get_voice_name()
        self.system_instruction = system_instruction
        self.execution_gateway = execution_gateway
        self.enable_google_search = enable_google_search
        self.voice_tool_names = set(voice_tool_names or ())
        self._available_tool_names: set[str] = set()
        self._client: Optional[genai.Client] = None
        self._cm: Optional[Any] = None
        self._session: Optional[Any] = None
        self._is_active = False
        self._send_lock = asyncio.Lock()
        self._resume_handle: Optional[str] = None
        self._inflight_tools: Dict[str, asyncio.Task[Any]] = {}

    @property
    def is_active(self) -> bool:
        return self._is_active

    def _get_client(self) -> genai.Client:
        if self._client is None:
            if not self.api_key:
                raise ValueError("GEMINI_API_KEY is required to establish a Gemini Live session.")
            self._client = genai.Client(api_key=self.api_key)
        return self._client

    def _build_live_config(self, include_google_search: Optional[bool] = None) -> types.LiveConnectConfig:
        """Constructs LiveConnectConfig with audio modality, prompt, and registered tools."""
        if self.execution_gateway is None:
            self.execution_gateway = ToolExecutionGateway(get_registry(), approval_policy="fail_closed")
        reg = self.execution_gateway.registry
        if not self.voice_tool_names:
            reg.discover()
        schemas = self.execution_gateway.get_schemas(format="openai")
        if self.voice_tool_names:
            schemas = [
                schema for schema in schemas
                if str(schema.get("function", {}).get("name", "")) in self.voice_tool_names
            ]
        self._available_tool_names = {
            str(s.get("function", {}).get("name"))
            for s in schemas
            if isinstance(s.get("function"), dict) and s.get("function", {}).get("name")
        }

        function_declarations = []
        for s in schemas:
            fn = s.get("function", {})
            params = sanitize_gemini_live_schema(fn.get("parameters", {}))
            function_declarations.append({
                "name": fn.get("name"),
                "description": fn.get("description", ""),
                "parameters": params,
            })

        speech_config = types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(
                    voice_name=self.voice_name,
                )
            )
        )

        tool_kwargs = {}
        should_ground = self.enable_google_search if include_google_search is None else include_google_search
        if should_ground:
            tool_kwargs['google_search'] = types.GoogleSearch()
        if function_declarations:
            tool_kwargs['function_declarations'] = function_declarations
        tools_config = [types.Tool(**tool_kwargs)] if tool_kwargs else None

        realtime_input_config = types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                disabled=False,
                start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW,
                silence_duration_ms=1000,
                prefix_padding_ms=300,
            )
        )

        context_window_compression = types.ContextWindowCompressionConfig(
            trigger_tokens=32768,
            sliding_window=types.SlidingWindow(target_tokens=16384),
        ) if hasattr(types, "ContextWindowCompressionConfig") else None

        config_values: Dict[str, Any] = dict(
            response_modalities=[types.Modality.AUDIO],
            speech_config=speech_config,
            tools=tools_config,
            realtime_input_config=realtime_input_config,
            system_instruction=self.system_instruction or DEFAULT_VOICE_SYSTEM_INSTRUCTION,
            context_window_compression=context_window_compression,
        )
        live_fields = getattr(types.LiveConnectConfig, "model_fields", {})
        if not live_fields or "input_audio_transcription" in live_fields:
            config_values["input_audio_transcription"] = types.AudioTranscriptionConfig()
        if not live_fields or "output_audio_transcription" in live_fields:
            config_values["output_audio_transcription"] = types.AudioTranscriptionConfig()
        if hasattr(types, "SessionResumptionConfig") and (not live_fields or "session_resumption" in live_fields):
            config_values["session_resumption"] = types.SessionResumptionConfig(handle=self._resume_handle)
        return types.LiveConnectConfig(**config_values)

    async def connect(self) -> Any:
        """Establishes full-duplex session connection with auto-fallback."""
        client = self._get_client()
        current_config = self._build_live_config()
        try:
            self._cm = client.aio.live.connect(model=self.model, config=current_config)
            self._session = await self._cm.__aenter__()
            self._is_active = True
            logger.info("Connected to Gemini Live session (model: %s, voice: %s, search_grounding: %s)", self.model, self.voice_name, self.enable_google_search)
            return self._session
        except Exception as exc:
            self._cm = None
            self._session = None
            self._is_active = False
            err_str = str(exc).lower()
            if self.enable_google_search and any(t in err_str for t in ("1011", "grounding", "quota")):
                logger.info("Google Search Grounding not supported or quota exceeded for %s (%s); retrying with local tools...", self.model, exc)
                try:
                    current_config = self._build_live_config(include_google_search=False)
                    self._cm = client.aio.live.connect(model=self.model, config=current_config)
                    self._session = await self._cm.__aenter__()
                    self._is_active = True
                    logger.info("Connected to Gemini Live session with local tools (model: %s, voice: %s)", self.model, self.voice_name)
                    return self._session
                except Exception as fb_search_exc:
                    self._cm = None
                    self._session = None
                    self._is_active = False
                    err_str = str(fb_search_exc).lower()
                    exc = fb_search_exc
            err_str = str(exc).lower()
            if any(term in err_str for term in ("quota", "429", "resourceexhausted", "not found", "404", "1011")):
                catalog = await get_live_models_catalog(api_key=self.api_key)
                available_live_models = [str(item.get("id")) for item in catalog if item.get("id")]
                for fallback_m in available_live_models:
                    if fallback_m != self.model:
                        logger.warning("Gemini Live model '%s' failed (%s); trying fallback '%s'...", self.model, exc, fallback_m)
                        try:
                            self._cm = client.aio.live.connect(model=fallback_m, config=current_config)
                            self._session = await self._cm.__aenter__()
                            self.model = fallback_m
                            self._is_active = True
                            logger.info("Connected to fallback Gemini Live session (model: %s, voice: %s)", self.model, self.voice_name)
                            return self._session
                        except Exception as fb_exc:
                            self._cm = None
                            self._session = None
                            self._is_active = False
                            logger.debug("Fallback model %s also failed: %s", fallback_m, fb_exc)
            raise

    async def send_audio_chunk(self, pcm_bytes: bytes) -> None:
        """Sends raw 16kHz PCM audio frame into the live session."""
        if not self._is_active or self._session is None:
            raise RuntimeError("Live session is not active. Call connect() first.")

        async with self._send_lock:
            if self._session is not None and self._is_active:
                await self._session.send_realtime_input(
                    audio=types.Blob(data=pcm_bytes, mime_type="audio/pcm;rate=16000")
                )

    async def send_text_prompt(self, text: str, end_of_turn: bool = True) -> None:
        """Sends a text message into the live stream."""
        if not self._is_active or self._session is None:
            raise RuntimeError("Live session is not active.")

        async with self._send_lock:
            if self._session is not None and self._is_active:
                await self._session.send_client_content(
                    turns=[types.Content(role="user", parts=[types.Part(text=text)])],
                    turn_complete=end_of_turn,
                )

    async def _send_tool_responses(self, responses: List[Any]) -> None:
        async with self._send_lock:
            if self._session is not None and self._is_active:
                send_tool_response = getattr(self._session, "send_tool_response", None)
                if callable(send_tool_response):
                    await send_tool_response(function_responses=responses)
                else:
                    await self._session.send(
                        input=types.LiveClientToolResponse(function_responses=responses)
                    )

    async def reconnect(self) -> Any:
        """Reconnect using the latest Live API session-resumption handle."""
        await self.close()
        return await self.connect()

    async def _execute_live_tool(
        self,
        function_call: Any,
        gateway: ToolExecutionGateway,
        event_queue: asyncio.Queue[Dict[str, Any]],
    ) -> None:
        call_id = str(getattr(function_call, "id", "") or "")
        raw_name = str(getattr(function_call, "name", "") or "")
        name = raw_name.split(":")[-1]
        args = dict(getattr(function_call, "args", None) or {})
        result: Any
        try:
            result = await gateway.execute(name, args, allowed_tool_names=self._available_tool_names)
            await self._send_tool_responses([
                types.FunctionResponse(name=name, id=call_id or None, response={"result": result})
            ])
            await event_queue.put({"type": "tool_result", "name": name, "call_id": call_id, "result": result})
        except asyncio.CancelledError:
            logger.info("Live tool call %s was cancelled.", call_id or name)
            raise
        except Exception as exc:
            logger.exception("Live tool call %s failed", call_id or name)
            result = f"[TOOL_FAILED: {name}] {type(exc).__name__}: {exc}"
            try:
                await self._send_tool_responses([
                    types.FunctionResponse(name=name, id=call_id or None, response={"result": result})
                ])
            except Exception:
                logger.debug("Could not return failed tool response to Live session.", exc_info=True)
            await event_queue.put({"type": "tool_result", "name": name, "call_id": call_id, "result": result})
        finally:
            if call_id:
                self._inflight_tools.pop(call_id, None)

    async def receive_events(self) -> AsyncIterator[Dict[str, Any]]:
        """
        Listens to downstream live server events, yielding audio bytes,
        text transcripts, or executing and returning tool calls.
        """
        if not self._is_active or self._session is None:
            raise RuntimeError("Live session is not active.")

        # Execute with the same gateway that supplied this session's schemas;
        # direct registry execution would bypass disabled-tool and guardrail checks.
        if self.execution_gateway is None:
            self.execution_gateway = ToolExecutionGateway(get_registry(), approval_policy="fail_closed")
        gateway = self.execution_gateway

        inbound = self._session.receive().__aiter__()
        pending_events: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        recv_task: Optional[asyncio.Task[Any]] = asyncio.create_task(anext(inbound))
        event_task: Optional[asyncio.Task[Dict[str, Any]]] = None
        reconnect_needed = False
        try:
          while recv_task is not None or self._inflight_tools or not pending_events.empty():
            if event_task is None and (self._inflight_tools or not pending_events.empty()):
                event_task = asyncio.create_task(pending_events.get())
            waiters = [task for task in (recv_task, event_task) if task is not None]
            if not waiters:
                break
            done, _ = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
            if event_task is not None and event_task in done:
                yield event_task.result()
                event_task = None
            if recv_task is not None and recv_task in done:
                try:
                    response = recv_task.result()
                except StopAsyncIteration:
                    recv_task = None
                    continue
                recv_task = asyncio.create_task(anext(inbound))
            else:
                continue
            server_content = getattr(response, "server_content", None)
            if server_content is not None:
                model_turn = getattr(server_content, "model_turn", None)
                if model_turn:
                    for part in model_turn.parts:
                        # Audio chunk received
                        if getattr(part, "inline_data", None):
                            yield {
                                "type": "audio",
                                "data": part.inline_data.data,
                                "mime_type": part.inline_data.mime_type,
                            }
                        # Text transcript chunk received
                        elif getattr(part, "text", None):
                            yield {
                                "type": "text",
                                "text": part.text,
                            }

                if getattr(server_content, "turn_complete", False):
                    yield {"type": "turn_complete"}
                if getattr(server_content, "interrupted", False):
                    yield {"type": "interrupted"}

                for attr, role in (("input_transcription", "user"), ("output_transcription", "assistant")):
                    transcription = getattr(server_content, attr, None)
                    transcript_text = getattr(transcription, "text", None) if transcription is not None else None
                    if transcript_text:
                        yield {
                            "type": "transcription", "role": role, "text": str(transcript_text),
                            "finished": bool(getattr(transcription, "finished", True)),
                        }

            resume_update = getattr(response, "session_resumption_update", None)
            if resume_update is not None:
                new_handle = getattr(resume_update, "new_handle", None)
                is_resumable = bool(getattr(resume_update, "resumable", True))
                if new_handle and is_resumable:
                    self._resume_handle = str(new_handle)
                yield {"type": "session_resumption_update", "resumable": is_resumable}

            go_away = getattr(response, "go_away", None)
            if go_away is not None:
                reconnect_needed = True
                yield {"type": "reconnect_needed", "time_left": getattr(go_away, "time_left", None)}
                break

            cancellation = getattr(response, "tool_call_cancellation", None)
            if cancellation is not None:
                call_ids = getattr(cancellation, "ids", None) or []
                for call_id in call_ids:
                    task = self._inflight_tools.get(str(call_id))
                    if task is not None:
                        task.cancel()
                yield {"type": "tool_call_cancellation", "call_ids": list(call_ids)}

            # In-stream tool call handling
            tool_call = getattr(response, "tool_call", None)
            if tool_call is not None:
                function_calls = getattr(tool_call, "function_calls", [])
                for fc in function_calls:
                    raw_fn_name = str(fc.name or "")
                    # Match the canonical schema name even if a provider adds a namespace prefix.
                    fn_name = raw_fn_name.split(":")[-1] if ":" in raw_fn_name else raw_fn_name
                    yield {
                        "type": "tool_call",
                        "name": fn_name,
                        "args": dict(getattr(fc, "args", None) or {}),
                        "call_id": getattr(fc, "id", None),
                    }
                    call_id = str(getattr(fc, "id", "") or "")
                    worker = asyncio.create_task(self._execute_live_tool(fc, gateway, pending_events))
                    if call_id:
                        self._inflight_tools[call_id] = worker
        finally:
            for task in (recv_task, event_task):
                if task is not None and not task.done():
                    task.cancel()
            if reconnect_needed:
                # Active tool calls belong to the old connection and cannot safely
                # send their responses after reconnect.
                for task in list(self._inflight_tools.values()):
                    task.cancel()
            if recv_task is not None or event_task is not None:
                await asyncio.gather(*(t for t in (recv_task, event_task) if t is not None), return_exceptions=True)

    async def close(self) -> None:
        """Closes the live audio session cleanly."""
        for task in list(self._inflight_tools.values()):
            task.cancel()
        if self._inflight_tools:
            await asyncio.gather(*self._inflight_tools.values(), return_exceptions=True)
            self._inflight_tools.clear()
        if self._cm is not None:
            try:
                await self._cm.__aexit__(None, None, None)
            except Exception as exc:
                logger.debug("Live session exit notice: %s", exc)
        self._cm = None
        self._session = None
        self._is_active = False
