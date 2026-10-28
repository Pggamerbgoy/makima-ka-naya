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
from makima.core.tool_selection_policy import TOOL_SELECTION_GUIDANCE

logger = logging.getLogger(__name__)


def sanitize_gemini_live_schema(raw: Any) -> Any:
    """
    Sanitizes JSON schemas specifically for strict Gemini Live WebSocket API.
    Purges additionalProperties, $schema, and unneeded meta attributes that
    cause Gemini Live bidiGenerateContent setup errors.
    """
    if not isinstance(raw, dict):
        return raw

    cleaned: Dict[str, Any] = {}
    for k, v in raw.items():
        if k in ("additionalProperties", "additional_properties", "$schema", "$id", "$comment", "$defs", "definitions"):
            continue
        if k == "title" and isinstance(v, str):
            continue
        if k == "properties" and isinstance(v, dict):
            cleaned["properties"] = {
                p_name: sanitize_gemini_live_schema(p_val)
                for p_name, p_val in v.items()
            }
            continue
        if isinstance(v, dict):
            cleaned[k] = sanitize_gemini_live_schema(v)
        elif isinstance(v, list):
            cleaned[k] = [sanitize_gemini_live_schema(x) if isinstance(x, dict) else x for x in v]
        else:
            cleaned[k] = v

    if "properties" in cleaned and "type" not in cleaned:
        cleaned["type"] = "object"

    return cleaned


FALLBACK_LIVE_MODELS: List[str] = [
    "gemini-3.8-live",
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
            "id": "gemini-3.8-live",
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
    3. Fallback default ('gemini-3.8-live')
    """
    try:
        settings = get_settings()
        voice_cfg = getattr(settings, "voice", None)
        cfg_model = getattr(voice_cfg, "model", None) if voice_cfg else None
    except Exception:
        cfg_model = None

    return (
        os.getenv("MAKIMA_LIVE_MODEL")
        or os.getenv("GEMINI_LIVE_MODEL")
        or os.getenv("MAKIMA_VOICE__MODEL")
        or cfg_model
        or "gemini-3.8-live"
    )


def get_voice_name() -> str:
    """
    Dynamically resolves the Live voice persona without hardcoding.
    Options: Aoede, Charon, Fenrir, Kore, Puck.
    """
    try:
        settings = get_settings()
        voice_cfg = getattr(settings, "voice", None)
        cfg_voice = getattr(voice_cfg, "voice_name", None) if voice_cfg else None
    except Exception:
        cfg_voice = None

    return (
        os.getenv("MAKIMA_VOICE_NAME")
        or os.getenv("MAKIMA_VOICE__VOICE_NAME")
        or cfg_voice
        or "Aoede"
    )


DEFAULT_LIVE_MODEL = "gemini-3.8-live"


DEFAULT_VOICE_SYSTEM_INSTRUCTION = (
    "You are Makima, a concise and proactive voice AI in Jarvis Mode. "
    "Speak directly and conversationally without markdown, code blocks, or verbose preambles. "
    "Invoke tools directly for media, browser, and OS actions.\n"
    "RULES:\n"
    "1. For '[SYSTEM_EVENT]' prompts: take action or give a 1-sentence spoken update if useful; remain completely silent if trivial or non-actionable.\n"
    "2. Spoken output must be natural and brief; never recite long URLs, code, or file paths aloud.\n"
    "3. For songs/audio use play_song. For anime/video viewing use browser_interact (never play_song); use user's preferred streaming site or requested URL."
)

# Keep voice tool-selection behavior aligned with regular chat.
DEFAULT_VOICE_SYSTEM_INSTRUCTION = DEFAULT_VOICE_SYSTEM_INSTRUCTION + "\n\n" + TOOL_SELECTION_GUIDANCE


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
        self._available_tool_names: set[str] = set()
        self._client: Optional[genai.Client] = None
        self._cm: Optional[Any] = None
        self._session: Optional[Any] = None
        self._is_active = False

    @property
    def is_active(self) -> bool:
        return self._is_active

    def _get_client(self) -> genai.Client:
        if self._client is None:
            if not self.api_key:
                raise ValueError("GEMINI_API_KEY is required to establish a Gemini Live session.")
            self._client = genai.Client(api_key=self.api_key)
        return self._client

    def _build_live_config(self) -> types.LiveConnectConfig:
        """Constructs LiveConnectConfig with audio modality, prompt, and registered tools."""
        if self.execution_gateway is None:
            self.execution_gateway = ToolExecutionGateway(get_registry())
        reg = self.execution_gateway.registry
        reg.discover()
        schemas = self.execution_gateway.get_schemas(format="openai")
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

        tools_config = [types.Tool(function_declarations=function_declarations)] if function_declarations else None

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
            trigger_tokens=8192,
            sliding_window=types.SlidingWindow(target_tokens=4096),
        ) if hasattr(types, "ContextWindowCompressionConfig") else None

        return types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            speech_config=speech_config,
            tools=tools_config,
            realtime_input_config=realtime_input_config,
            system_instruction=self.system_instruction or DEFAULT_VOICE_SYSTEM_INSTRUCTION,
            context_window_compression=context_window_compression,
        )

    async def connect(self) -> Any:
        """Establishes full-duplex session connection with auto-fallback."""
        client = self._get_client()
        config = self._build_live_config()
        try:
            self._cm = client.aio.live.connect(model=self.model, config=config)
            self._session = await self._cm.__aenter__()
            self._is_active = True
            logger.info("Connected to Gemini Live session (model: %s, voice: %s)", self.model, self.voice_name)
            return self._session
        except Exception as exc:
            err_str = str(exc).lower()
            if any(term in err_str for term in ("quota", "429", "resourceexhausted", "not found", "404")):
                for fallback_m in FALLBACK_LIVE_MODELS:
                    if fallback_m != self.model:
                        logger.warning("Gemini Live model '%s' failed (%s); trying fallback '%s'...", self.model, exc, fallback_m)
                        try:
                            self.model = fallback_m
                            self._cm = client.aio.live.connect(model=self.model, config=config)
                            self._session = await self._cm.__aenter__()
                            self._is_active = True
                            logger.info("Connected to fallback Gemini Live session (model: %s, voice: %s)", self.model, self.voice_name)
                            return self._session
                        except Exception as fb_exc:
                            logger.debug("Fallback model %s also failed: %s", fallback_m, fb_exc)
            raise

    async def send_audio_chunk(self, pcm_bytes: bytes) -> None:
        """Sends raw 16kHz PCM audio frame into the live session."""
        if not self._is_active or self._session is None:
            raise RuntimeError("Live session is not active. Call connect() first.")

        await self._session.send(
            input=types.LiveClientRealtimeInput(
                media_chunks=[
                    types.Blob(
                        data=pcm_bytes,
                        mime_type="audio/pcm;rate=16000",
                    )
                ]
            )
        )

    async def send_text_prompt(self, text: str, end_of_turn: bool = True) -> None:
        """Sends a text message into the live stream."""
        if not self._is_active or self._session is None:
            raise RuntimeError("Live session is not active.")

        await self._session.send(
            input=types.Content(
                parts=[types.Part.from_text(text=text)],
            ),
            end_of_turn=end_of_turn,
        )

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
            self.execution_gateway = ToolExecutionGateway(get_registry())
        gateway = self.execution_gateway

        async for response in self._session.receive():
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

            # In-stream tool call handling
            tool_call = getattr(response, "tool_call", None)
            if tool_call is not None:
                function_calls = getattr(tool_call, "function_calls", [])
                function_responses = []

                for fc in function_calls:
                    raw_fn_name = str(fc.name or "")
                    # Match the canonical schema name even if a provider adds a namespace prefix.
                    fn_name = raw_fn_name.split(":")[-1] if ":" in raw_fn_name else raw_fn_name
                    fn_args = dict(fc.args) if hasattr(fc, "args") else {}
                    yield {
                        "type": "tool_call",
                        "name": fn_name,
                        "args": fn_args,
                        "call_id": getattr(fc, "id", None),
                    }

                    # Enforce the exact schema allowlist for this live session.
                    result = await gateway.execute(
                        fn_name,
                        fn_args,
                        allowed_tool_names=self._available_tool_names,
                    )
                    yield {
                        "type": "tool_result",
                        "name": fn_name,
                        "result": result,
                    }

                    function_responses.append(
                        types.FunctionResponse(
                            name=fn_name,
                            id=getattr(fc, "id", None),
                            response={"result": result},
                        )
                    )

                # Return tool output to the live session
                if function_responses:
                    await self._session.send(
                        input=types.LiveClientToolResponse(
                            function_responses=function_responses,
                        )
                    )

    async def close(self) -> None:
        """Closes the live audio session cleanly."""
        if self._cm is not None:
            try:
                await self._cm.__aexit__(None, None, None)
            except Exception as exc:
                logger.debug("Live session exit notice: %s", exc)
        self._cm = None
        self._session = None
        self._is_active = False
