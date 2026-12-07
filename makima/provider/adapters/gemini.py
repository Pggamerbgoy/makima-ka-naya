"""
Makima v2 — Google GenAI SDK Adapter.
Architectural Pattern: Official google-genai SDK with streaming, function calling, and free-tier optimization.
Zero-Hardcoding Guarantee: Dynamically reads GEMINI_API_KEY and backend config.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import time
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional, Set, Tuple

from google import genai
from google.genai import types

from makima.config import BackendConfig
from makima.provider.adapters.base import (
    BaseProvider,
    Message,
    ProviderResponse,
    StreamChunk,
    ToolCall,
)
from makima.provider.cache import (
    CacheStrategy,
    canonicalize_tool_schemas,
    get_cache_manager,
)
from makima.provider.circuit_breaker import CircuitBreaker

logger = logging.getLogger(__name__)


def _encode_thought_signature(raw: Any) -> Optional[str]:
    """Serializes opaque Gemini thought_signature bytes into a JSON-safe string."""
    if not raw:
        return None
    if isinstance(raw, (bytes, bytearray)):
        return "b64:" + base64.b64encode(bytes(raw)).decode("ascii")
    if isinstance(raw, str):
        return raw
    return str(raw)


def _decode_thought_signature(sig: Any) -> Optional[bytes]:
    """Deserializes a stored thought_signature back into raw bytes for Google GenAI Part replay."""
    if not sig:
        return None
    if isinstance(sig, (bytes, bytearray)):
        return bytes(sig)
    if isinstance(sig, str):
        if sig.startswith("b64:"):
            try:
                return base64.b64decode(sig[4:].encode("ascii"))
            except Exception:
                return sig[4:].encode("utf-8")
        try:
            return base64.b64decode(sig.encode("ascii"), validate=True)
        except Exception:
            return sig.encode("utf-8")
    return None


class RollingTPMTracker:
    """Sliding-window token bucket preventing live WebSocket sessions from exceeding TPM limits."""

    def __init__(self, max_tpm: int = 55000, window_seconds: float = 60.0):
        self.max_tpm = max_tpm
        self.window_seconds = window_seconds
        self._history: List[Tuple[float, int]] = []
        self._lock = asyncio.Lock()

    async def acquire(self, estimated_tokens: int) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                self._history = [(t, tok) for t, tok in self._history if now - t < self.window_seconds]
                current_usage = sum(tok for _, tok in self._history)
                if current_usage + estimated_tokens <= self.max_tpm:
                    self._history.append((now, estimated_tokens))
                    return
                oldest_time = self._history[0][0]
                sleep_time = max(0.5, self.window_seconds - (now - oldest_time) + 0.1)
                logger.info(
                    "Live TPM clamp active: %d/%d tokens active in window. Pacing request for %.1fs.",
                    current_usage,
                    self.max_tpm,
                    sleep_time,
                )
                await asyncio.sleep(sleep_time)


_GLOBAL_LIVE_TPM_TRACKER = RollingTPMTracker(max_tpm=55000, window_seconds=60.0)


_ALLOWED_GEMINI_SCHEMA_KEYS = {
    "type",
    "format",
    "description",
    "nullable",
    "enum",
    "max_items",
    "maxItems",
    "min_items",
    "minItems",
    "properties",
    "required",
    "items",
    "min_length",
    "minLength",
    "max_length",
    "maxLength",
    "minimum",
    "maximum",
    "pattern",
    "default",
    "example",
    "any_of",
    "anyOf",
    "property_ordering",
    "propertyOrdering",
    "defs",
    "ref",
    "title",
}


def _sanitize_gemini_schema(raw: Any) -> Any:
    """
    Recursively purges JSON-schema meta keywords ($schema, $id, $comment, etc.)
    and unsupported attributes that violate Google GenAI's strict types.Schema
    (extra='forbid') constraints. Also unwraps single-type nullable anyOf unions
    so strict OpenAI-style schemas never break Gemini declarations.
    """
    if not isinstance(raw, dict):
        return raw

    cleaned: Dict[str, Any] = {}
    extra_hints: List[str] = []

    for k, v in raw.items():
        norm_k = k
        if k == "$ref":
            norm_k = "ref"
        elif k in ("$defs", "definitions"):
            norm_k = "defs"
        elif k in ("oneOf", "allOf"):
            norm_k = "anyOf"
        elif k == "const":
            if isinstance(v, str):
                if "enum" not in raw and "enum" not in cleaned:
                    cleaned["enum"] = [v]
                if "type" not in raw and "type" not in cleaned:
                    cleaned["type"] = "string"
            elif v is not None:
                if "type" not in raw and "type" not in cleaned:
                    if isinstance(v, bool):
                        cleaned["type"] = "boolean"
                    elif isinstance(v, int):
                        cleaned["type"] = "integer"
                    elif isinstance(v, float):
                        cleaned["type"] = "number"
                try:
                    extra_hints.append(f"[Constraint: must equal {json.dumps(v, ensure_ascii=False)}]")
                except Exception:
                    extra_hints.append(f"[Constraint: must equal {v!r}]")
            continue
        elif k.startswith("$"):
            # Purge all JSON-schema meta keywords ($schema, $id, $comment, etc.)
            continue

        if norm_k == "ref" and isinstance(v, str):
            if v.startswith("#/$defs/"):
                v = "#/defs/" + v[len("#/$defs/"):]
            elif v.startswith("#/definitions/"):
                v = "#/defs/" + v[len("#/definitions/"):]
            cleaned["ref"] = v
            continue

        if norm_k == "properties" and isinstance(v, dict):
            cleaned["properties"] = {
                str(p_name): _sanitize_gemini_schema(p_val) if isinstance(p_val, dict) else p_val
                for p_name, p_val in v.items()
            }
            continue

        if norm_k == "defs" and isinstance(v, dict):
            cleaned["defs"] = {
                str(d_name): _sanitize_gemini_schema(d_val) if isinstance(d_val, dict) else d_val
                for d_name, d_val in v.items()
            }
            continue

        if norm_k == "items":
            if isinstance(v, dict):
                cleaned["items"] = _sanitize_gemini_schema(v)
            elif isinstance(v, list):
                cleaned["items"] = [
                    _sanitize_gemini_schema(it) if isinstance(it, dict) else it for it in v
                ]
            continue

        if norm_k in ("anyOf", "any_of") and isinstance(v, list):
            non_null_items = [
                it for it in v if not (isinstance(it, dict) and it.get("type") == "null")
            ]
            has_null = len(non_null_items) < len(v)
            if has_null and len(non_null_items) == 1 and isinstance(non_null_items[0], dict):
                unwrapped = _sanitize_gemini_schema(non_null_items[0])
                if isinstance(unwrapped, dict):
                    for uk, uv in unwrapped.items():
                        cleaned.setdefault(uk, uv)
                    cleaned["nullable"] = True
                continue
            cleaned["anyOf"] = [
                _sanitize_gemini_schema(it) if isinstance(it, dict) else it for it in non_null_items
            ]
            if has_null:
                cleaned["nullable"] = True
            continue

        if norm_k == "enum" and isinstance(v, list):
            if all(isinstance(item, str) for item in v):
                cleaned["enum"] = list(v)
            else:
                non_null_vals = [item for item in v if item is not None]
                if len(non_null_vals) < len(v):
                    cleaned["nullable"] = True
                if non_null_vals and all(isinstance(item, str) for item in non_null_vals):
                    cleaned["enum"] = non_null_vals
                elif non_null_vals:
                    try:
                        vals_repr = ", ".join(json.dumps(item, ensure_ascii=False) for item in non_null_vals)
                    except Exception:
                        vals_repr = ", ".join(repr(item) for item in non_null_vals)
                    extra_hints.append(f"[Allowed values: {vals_repr}]")
            continue

        if norm_k not in _ALLOWED_GEMINI_SCHEMA_KEYS:
            continue

        if norm_k == "type" and isinstance(v, list):
            # Unpack JSON schema draft union types, e.g. ["string", "null"]
            types_list = [t for t in v if t != "null"]
            if "null" in v:
                cleaned["nullable"] = True
            cleaned["type"] = types_list[0] if types_list else "NULL"
            continue

        if isinstance(v, dict):
            cleaned[norm_k] = _sanitize_gemini_schema(v)
        else:
            cleaned[norm_k] = v

    if extra_hints:
        existing_desc = str(cleaned.get("description") or "").strip()
        hint_blob = " ".join(h for h in extra_hints if h not in existing_desc)
        if hint_blob:
            cleaned["description"] = f"{existing_desc} {hint_blob}".strip() if existing_desc else hint_blob

    if "properties" in cleaned and "type" not in cleaned:
        cleaned["type"] = "object"

    return cleaned


def _serialize_declaration_schema(val: Any) -> Any:
    """Safely converts types.Schema or dictionary to a JSON-serializable dictionary for stable hashing."""
    if val is None:
        return {}
    if hasattr(val, "to_json_dict") and callable(val.to_json_dict):
        try:
            return val.to_json_dict()
        except Exception:
            pass
    if hasattr(val, "model_dump") and callable(val.model_dump):
        try:
            return val.model_dump(mode="json", exclude_none=True)
        except Exception:
            pass
    if isinstance(val, dict):
        return {str(k): _serialize_declaration_schema(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_serialize_declaration_schema(x) for x in val]
    return str(val)


class GeminiProvider(BaseProvider):
    """
    Adapter for Google Gemini models (e.g. gemini-2.5-flash) using official google-genai SDK.
    Optimized for high-speed free tier quotas on Google AI Studio.
    Integrated with Unified Prompt & Context Cache Coordinator.
    """

    def __init__(
        self,
        config: BackendConfig,
        circuit_breaker: Optional[CircuitBreaker] = None,
    ):
        super().__init__(config=config, circuit_breaker=circuit_breaker)
        self._client: Optional[genai.Client] = None
        self._cached_tools_key: Optional[str] = None
        self._cached_tools_payload: Optional[List[types.Tool]] = None
        self._active_cache_key: Optional[str] = None
        self._active_cache_name: Optional[str] = None
        self._active_cache_expiry: float = 0.0
        self._last_cache_fallback_reason: Optional[str] = None
        self._context_cache_supported: bool = True
        self.cache_manager = get_cache_manager()
        self.cache_strategy = CacheStrategy.EXPLICIT_GENAI

    def _get_client(self) -> genai.Client:
        """Lazy initialization of genai.Client with active API key."""
        import os
        raw_key = self.config.api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if raw_key and "," in raw_key:
            keys = [k.strip() for k in raw_key.split(",") if k.strip()]
            api_key = keys[0] if keys else None
        else:
            api_key = raw_key.strip() if isinstance(raw_key, str) else raw_key
        if not api_key:
            raise ValueError(
                f"Missing API key for Gemini backend '{self.name}'. "
                f"Ensure environment variable '{self.config.api_key_env or 'GEMINI_API_KEY'}' or 'GOOGLE_API_KEY' is set."
            )
        if self._client is None:
            self._client = genai.Client(api_key=api_key)
        return self._client

    def _convert_tools(self, tools: Optional[List[Dict[str, Any]]]) -> Optional[List[types.Tool]]:
        """Converts standard JSON schema tool definitions into Gemini Tool format with canonical sorting & caching."""
        canonical_tools = canonicalize_tool_schemas(tools)
        if not canonical_tools:
            return None

        # Build stable hash from canonical schemas (including parameters, types, descriptions)
        schema_blob = json.dumps(canonical_tools, sort_keys=True, separators=(",", ":"))
        schema_hash = hashlib.sha256(schema_blob.encode("utf-8")).hexdigest()[:16]

        if self._cached_tools_key == schema_hash and self._cached_tools_payload is not None:
            return self._cached_tools_payload

        declarations = []
        for t in canonical_tools:
            fn = t.get("function", t)
            name = fn.get("name")
            description = fn.get("description", "")
            parameters = fn.get("parameters", {})
            if name:
                clean_params = _sanitize_gemini_schema(parameters)
                try:
                    declarations.append(
                        types.FunctionDeclaration(
                            name=name,
                            description=description,
                            parameters=clean_params,
                        )
                    )
                except Exception as decl_err:
                    logger.warning(
                        "Failed to convert schema for tool '%s' to Gemini FunctionDeclaration: %s. "
                        "Falling back to basic object parameters.",
                        name,
                        decl_err,
                    )
                    try:
                        declarations.append(
                            types.FunctionDeclaration(
                                name=name,
                                description=description,
                                parameters={"type": "object", "properties": {}},
                            )
                        )
                    except Exception:
                        pass

        if not declarations:
            return None
        result = [types.Tool(function_declarations=declarations)]
        self._cached_tools_key = schema_hash
        self._cached_tools_payload = result
        return result

    def _convert_messages(self, messages: List[Message]) -> List[types.Content]:
        """
        Translates canonical Message list into Gemini Content objects.
        Guarantees:
        1. Strict role alternation ('user' -> 'model' -> 'user' -> 'model').
        2. Merges contiguous tool execution responses (and parallel tool outputs)
           into a single user Content turn containing matching FunctionResponse parts.
        3. Never pollutes tool response turns with duplicate raw text parts.
        4. Parses JSON tool outputs into native dicts so Gemini sees structured data.
        5. Ensures the conversation sequence starts with a 'user' turn.
        """
        contents: List[types.Content] = []

        for msg in messages:
            if msg.role == "assistant":
                role = "model"
            else:
                # Both 'user' and 'tool' (and 'system' if present in messages) map to Gemini 'user'
                role = "user"

            parts: List[types.Part] = []

            if msg.role == "tool":
                # Tool execution response: strictly produce FunctionResponse part
                resp_payload: Dict[str, Any]
                if isinstance(msg.content, str):
                    try:
                        parsed = json.loads(msg.content)
                        if isinstance(parsed, dict):
                            resp_payload = parsed
                        else:
                            resp_payload = {"result": parsed}
                    except Exception:
                        resp_payload = {"result": msg.content or ""}
                elif isinstance(msg.content, dict):
                    resp_payload = msg.content
                else:
                    resp_payload = {"result": str(msg.content or "")}

                parts.append(
                    types.Part.from_function_response(
                        name=msg.name or "tool_result",
                        response=resp_payload,
                    )
                )
            else:
                replayed_non_thought_texts: List[str] = []
                deferred_non_thought_parts: List[types.Part] = []
                if msg.role == "assistant" and getattr(msg, "thought_parts", None):
                    for tp in msg.thought_parts or []:
                        if not isinstance(tp, dict):
                            continue
                        is_tp_thought = bool(tp.get("thought", True))
                        tp_kwargs: Dict[str, Any] = {}
                        if is_tp_thought:
                            tp_kwargs["thought"] = True
                        if tp.get("text") is not None:
                            tp_kwargs["text"] = str(tp["text"])
                        sig_bytes = _decode_thought_signature(tp.get("thought_signature"))
                        if sig_bytes is not None:
                            tp_kwargs["thought_signature"] = sig_bytes
                        if "text" in tp_kwargs or "thought_signature" in tp_kwargs:
                            part_obj = types.Part(**tp_kwargs)
                            if is_tp_thought:
                                parts.append(part_obj)
                            else:
                                if tp.get("text"):
                                    replayed_non_thought_texts.append(str(tp["text"]))
                                deferred_non_thought_parts.append(part_obj)

                replayed_text = "".join(replayed_non_thought_texts)
                if deferred_non_thought_parts:
                    if msg.content and replayed_text and msg.content != replayed_text:
                        if msg.content.startswith(replayed_text):
                            parts.extend(deferred_non_thought_parts)
                            remainder = msg.content[len(replayed_text):]
                            if remainder:
                                parts.append(types.Part.from_text(text=remainder))
                        elif msg.content.endswith(replayed_text):
                            prefix = msg.content[:-len(replayed_text)]
                            if prefix:
                                parts.append(types.Part.from_text(text=prefix))
                            parts.extend(deferred_non_thought_parts)
                        else:
                            for p_obj in deferred_non_thought_parts:
                                p_sig = getattr(p_obj, "thought_signature", None)
                                if p_sig is not None:
                                    parts.append(types.Part(thought_signature=p_sig))
                            parts.append(types.Part.from_text(text=msg.content))
                    else:
                        parts.extend(deferred_non_thought_parts)
                        if msg.content and not replayed_text:
                            parts.append(types.Part.from_text(text=msg.content))
                elif msg.content:
                    parts.append(types.Part.from_text(text=msg.content))

                if msg.tool_calls:
                    for tc in msg.tool_calls:
                        sig_bytes = _decode_thought_signature(getattr(tc, "thought_signature", None))
                        if sig_bytes is not None:
                            parts.append(
                                types.Part(
                                    function_call=types.FunctionCall(
                                        name=tc.name,
                                        args=tc.arguments or {},
                                    ),
                                    thought_signature=sig_bytes,
                                )
                            )
                        else:
                            parts.append(
                                types.Part.from_function_call(
                                    name=tc.name,
                                    args=tc.arguments or {},
                                )
                            )

            if not parts:
                continue

            # Maintain strict turn alternation by merging contiguous parts of the same role
            if contents and contents[-1].role == role:
                contents[-1].parts.extend(parts)
            else:
                contents.append(types.Content(role=role, parts=parts))

        # Gemini requires that the first turn is always 'user'
        if contents and contents[0].role == "model":
            contents.insert(
                0,
                types.Content(role="user", parts=[types.Part.from_text(text="Hello")]),
            )

        return contents

    async def _get_or_create_context_cache(
        self,
        system_prompt: Optional[str],
        gemini_tools: Optional[List[types.Tool]],
    ) -> Optional[str]:
        """
        Retrieves or creates an explicit Google Gemini Context Cache (KV Cache)
        containing the heavy system prompt and all registered tool declarations.
        Returns the cached_content identifier (e.g. 'cachedContents/abc123xyz')
        or None if caching is not applicable, below minimum token floor, or fails.
        """
        if not gemini_tools and not system_prompt:
            return None

        # Build stable JSON canonical representation for function declarations
        tools_summary = []
        if gemini_tools:
            for t in gemini_tools:
                for fd in (getattr(t, "function_declarations", None) or []):
                    params = getattr(fd, "parameters", None)
                    tools_summary.append({
                        "name": getattr(fd, "name", ""),
                        "description": getattr(fd, "description", "") or "",
                        "parameters": _serialize_declaration_schema(params),
                    })

        tools_blob = json.dumps(tools_summary, sort_keys=True, separators=(",", ":"))
        cache_seed = f"{self.config.model}:{system_prompt or ''}:{tools_blob}"
        if not self._context_cache_supported:
            recovery_chars = getattr(self, "_cache_recovery_seed_chars", 0)
            if recovery_chars > 0 and len(cache_seed) >= recovery_chars:
                self._context_cache_supported = True
            else:
                return None

        cache_key = hashlib.sha256(cache_seed.encode("utf-8")).hexdigest()

        now = time.monotonic()
        if self._active_cache_key == cache_key and self._active_cache_name:
            if now < self._active_cache_expiry:
                return self._active_cache_name

        try:
            client = self._get_client()
            cache_config = types.CreateCachedContentConfig(
                display_name=f"makima_kv_{cache_key[:8]}",
                system_instruction=system_prompt,
                tools=gemini_tools,
                ttl="3600s",
            )
            cache_obj = await client.aio.caches.create(
                model=self.config.model,
                config=cache_config,
            )
            cache_name = getattr(cache_obj, "name", None)
            if cache_name:
                self._active_cache_key = cache_key
                self._active_cache_name = cache_name
                self._active_cache_expiry = now + 3500.0
                logger.info("Created Gemini KV Context Cache '%s' for model %s (saving ~11k+ tokens/turn)", cache_name, self.config.model)
                return cache_name
        except Exception as exc:
            err_msg = str(exc)
            err_lower = err_msg.lower()
            self._last_cache_fallback_reason = err_msg
            if any(w in err_lower for w in ("minimum", "token", "insufficient", "32768", "too small", "min_total", "freetier", "limit=0", "resource_exhausted", "quota", "not supported", "unsupported")):
                self._context_cache_supported = False
                is_permanent = any(
                    w in err_lower for w in ("freetier", "limit=0", "resource_exhausted", "quota", "not supported", "unsupported")
                )
                if not is_permanent and any(
                    w in err_lower for w in ("minimum", "token", "insufficient", "32768", "too small", "min_total")
                ):
                    m_req = re.search(r"(?:min_total_token_count[=:\s]+|requires\s+)(\d+)", err_lower)
                    min_toks = int(m_req.group(1)) if m_req else 32768
                    self._cache_recovery_seed_chars = max(len(cache_seed) * 2, min_toks * 4)
                else:
                    self._cache_recovery_seed_chars = 0
                logger.warning(
                    "Disabling Gemini KV Context Caching for model %s due to threshold/support error: %s",
                    self.config.model,
                    err_msg,
                )
            else:
                logger.info("Gemini KV Context Caching fallback to standard prompt for model %s: %s", self.config.model, exc)

        return None

    @staticmethod
    def _resolve_thinking_config(kwargs: Dict[str, Any]) -> Optional[types.ThinkingConfig]:
        """Resolves thinking_budget for Gemini thinking models (-1 for on, 0 for off)."""
        enable_thinking = kwargs.get("enable_thinking")
        if enable_thinking is not None:
            return types.ThinkingConfig(thinking_budget=-1 if enable_thinking else 0)
        return None

    @staticmethod
    def _build_generate_config(
        cached_content_name: Optional[str] = None,
        system_prompt: Optional[str] = None,
        gemini_tools: Optional[List[types.Tool]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        tool_config: Optional[types.ToolConfig] = None,
        thinking_config: Optional[types.ThinkingConfig] = None,
    ) -> types.GenerateContentConfig:
        """
        Unified helper to construct types.GenerateContentConfig for both
        generate() and stream() pathways, ensuring parity for context caching,
        tool configuration, and thinking/CoT reasoning controls.
        """
        if cached_content_name:
            return types.GenerateContentConfig(
                cached_content=cached_content_name,
                temperature=temperature,
                max_output_tokens=max_tokens,
                tool_config=tool_config,
                thinking_config=thinking_config,
            )
        return types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=temperature,
            max_output_tokens=max_tokens,
            tools=gemini_tools,
            tool_config=tool_config,
            thinking_config=thinking_config,
        )

    def _is_live_model(self) -> bool:
        """Determines if target model requires bidiGenerateContent WebSocket connection."""
        model_name = str(self.config.model or "").lower()
        return "live" in model_name or "bidi" in model_name

    def _clean_live_schema(self, d: Any) -> Any:
        """Sanitizes schema specifically for Gemini Live WebSocket API constraints."""
        if not isinstance(d, dict):
            return d
        out = {}
        for k, v in d.items():
            if k in ("additionalProperties", "additional_properties", "$schema", "$id", "$comment", "$defs", "definitions"):
                continue
            if k == "title" and isinstance(v, str):
                continue
            if k == "properties" and isinstance(v, dict):
                out["properties"] = {pk: self._clean_live_schema(pv) for pk, pv in v.items()}
                continue
            if isinstance(v, dict):
                out[k] = self._clean_live_schema(v)
            elif isinstance(v, list):
                out[k] = [self._clean_live_schema(x) if isinstance(x, dict) else x for x in v]
            else:
                out[k] = v
        if "properties" in out and "type" not in out:
            out["type"] = "object"
        return out

    @staticmethod
    def _compact_live_system_instruction(system_prompt: Optional[str]) -> str:
        """
        Compresses heavy desktop/code instructions into a lean voice prompt for Gemini 3.8 Live,
        protecting the strict 65,000 TPM free-tier quota while leaving tool definitions untouched.
        """
        base_instruction = (
            "You are NEURIX AI, a concise and proactive voice AI in Jarvis Mode. "
            "Speak directly and conversationally without markdown, code blocks, or verbose preambles. "
            "Invoke tools directly for media, browser, and OS actions.\n"
            "RULES:\n"
            "1. For '[SYSTEM_EVENT]' prompts: take action or give a 1-sentence spoken update if useful; remain completely silent if trivial or non-actionable.\n"
            "2. Spoken output must be natural and brief; never recite long URLs, code, or file paths aloud.\n"
            "3. For songs/audio use play_song. For anime/video viewing use browser_interact (never play_song); use user's preferred streaming site or requested URL."
        )
        if not system_prompt:
            return base_instruction
        if len(system_prompt.strip()) < 500:
            return system_prompt

        # Preserve core memory, recalled memory, and bound recent conversation blocks if present
        memory_blocks = re.findall(
            r"(?:<core_memory>.*?</core_memory>|<memory>.*?</memory>|<recent_conversation>.*?</recent_conversation>)",
            system_prompt,
            flags=re.DOTALL,
        )
        memory_part = ("\n" + "\n".join(memory_blocks)) if memory_blocks else ""
        return f"{base_instruction}{memory_part}"

    def _build_live_function_declarations(
        self,
        tools: Optional[List[Dict[str, Any]]],
    ) -> List[Dict[str, Any]]:
        """Convert canonical tool schemas into sanitized Gemini Live declarations."""
        if not tools:
            return []
        declarations: List[Dict[str, Any]] = []
        for t in canonicalize_tool_schemas(tools) or []:
            fn = t.get("function", t)
            name = fn.get("name")
            if name:
                clean_params = self._clean_live_schema(_sanitize_gemini_schema(fn.get("parameters", {})))
                declarations.append({
                    "name": name,
                    "description": fn.get("description", ""),
                    "parameters": clean_params,
                })
        return declarations

    @staticmethod
    def _format_live_message(msg: Message) -> Optional[str]:
        """Format a single Message into a compact line for live prompt context."""
        if msg.role == "user" and msg.content:
            return f"User: {msg.content}"
        if msg.role == "assistant":
            if msg.content:
                return f"Assistant: {msg.content}"
            if msg.tool_calls:
                calls = ", ".join(f"{c.name}({json.dumps(c.arguments or {})})" for c in msg.tool_calls)
                return f"Assistant invoked tool: {calls}"
        elif msg.role == "tool":
            tool_desc = f"Tool Result ({msg.name or getattr(msg, 'tool_call_id', 'tool')})"
            return f"{tool_desc}: {(msg.content or '')[:1500]}"
        return None

    @classmethod
    def _serialize_live_prompt(cls, messages: List[Message]) -> str:
        """Render recent multi-turn conversation and tool outputs into a compact live prompt."""
        recent_context = [line for m in messages if (line := cls._format_live_message(m))]
        last_msg = messages[-1] if messages else None
        if last_msg and last_msg.role == "tool":
            return (
                "Here is the ongoing conversation and latest tool execution results:\n"
                + "\n".join(recent_context[-8:])
                + "\n\nPlease provide your response or next tool call based on these results."
            )
        if len(recent_context) > 1:
            history_str = "\n".join(recent_context[:-1][-6:])
            curr_req = (last_msg.content if last_msg else "") or ""
            return f"Previous conversation:\n{history_str}\n\nCurrent user request: {curr_req}"
        return (last_msg.content if last_msg else "") or "Hello"

    def _prepare_live_turn(
        self,
        messages: List[Message],
        tools: Optional[List[Dict[str, Any]]],
        system_prompt: Optional[str],
    ) -> Tuple[genai.Client, types.LiveConnectConfig, int, str]:
        """Build LiveConnectConfig, TPM token estimate, and serialized prompt for bidi live turns."""
        client = self._get_client()
        function_declarations = self._build_live_function_declarations(tools)

        thinking_cfg = None
        if "extended-thinking" in str(self.config.model or "").lower():
            thinking_cfg = types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW)

        lean_instruction = self._compact_live_system_instruction(system_prompt)
        tools_config = [types.Tool(function_declarations=function_declarations)] if function_declarations else None
        live_config = types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            output_audio_transcription=types.AudioTranscriptionConfig(),
            tools=tools_config,
            system_instruction=lean_instruction,
            thinking_config=thinking_cfg,
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Aoede"))
            ),
        )
        est_tokens = len(lean_instruction) // 3 + len(function_declarations) * 90 + 200
        return client, live_config, est_tokens, self._serialize_live_prompt(messages)

    async def _generate_live(
        self,
        messages: List[Message],
        tools: Optional[List[Dict[str, Any]]] = None,
        system_prompt: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        **kwargs,
    ) -> ProviderResponse:
        """Executes full-duplex WebSocket Live turn for models that require bidiGenerateContent."""
        start_time = time.monotonic()
        client, live_config, est_tokens, full_prompt = self._prepare_live_turn(
            messages=messages,
            tools=tools,
            system_prompt=system_prompt,
        )

        # Apply sliding window TPM protection before opening WebSocket
        await _GLOBAL_LIVE_TPM_TRACKER.acquire(est_tokens)

        cm = client.aio.live.connect(model=self.config.model, config=live_config)
        session = await cm.__aenter__()
        try:
            await session.send(input=full_prompt, end_of_turn=True)

            content_pieces: List[str] = []
            tool_calls: List[ToolCall] = []

            async for resp in session.receive():
                sc = getattr(resp, "server_content", None)
                if sc:
                    ot = getattr(sc, "output_transcription", None)
                    if ot and getattr(ot, "text", None):
                        content_pieces.append(ot.text)
                tc = getattr(resp, "tool_call", None)
                if tc:
                    for fc in getattr(tc, "function_calls", []):
                        call_id = getattr(fc, "id", None) or f"call_{uuid.uuid4().hex[:8]}"
                        fn_name = fc.name.split(":")[-1] if ":" in fc.name else fc.name
                        args = dict(fc.args) if hasattr(fc, "args") else {}
                        tool_calls.append(ToolCall(id=call_id, name=fn_name, arguments=args))
                    break
                if sc and getattr(sc, "turn_complete", False):
                    break

            elapsed_ms = (time.monotonic() - start_time) * 1000.0
            return ProviderResponse(
                content="".join(content_pieces).strip(),
                tool_calls=tool_calls,
                finish_reason="tool_calls" if tool_calls else "stop",
                model=self.config.model,
                latency_ms=elapsed_ms,
            )
        finally:
            await cm.__aexit__(None, None, None)

    async def _stream_live(
        self,
        messages: List[Message],
        tools: Optional[List[Dict[str, Any]]] = None,
        system_prompt: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        **kwargs,
    ) -> AsyncIterator[StreamChunk]:
        """Streams text chunks in real-time from bidi WebSocket live session."""
        client, live_config, est_tokens, full_prompt = self._prepare_live_turn(
            messages=messages,
            tools=tools,
            system_prompt=system_prompt,
        )

        # Apply sliding window TPM protection before opening WebSocket
        await _GLOBAL_LIVE_TPM_TRACKER.acquire(est_tokens)

        cm = client.aio.live.connect(model=self.config.model, config=live_config)
        session = await cm.__aenter__()
        try:
            await session.send(input=full_prompt, end_of_turn=True)

            async for resp in session.receive():
                sc = getattr(resp, "server_content", None)
                if sc:
                    ot = getattr(sc, "output_transcription", None)
                    if ot and getattr(ot, "text", None):
                        yield StreamChunk(delta=ot.text, model=self.config.model)
                tc = getattr(resp, "tool_call", None)
                if tc:
                    tool_calls: List[ToolCall] = []
                    for fc in getattr(tc, "function_calls", []):
                        call_id = getattr(fc, "id", None) or f"call_{uuid.uuid4().hex[:8]}"
                        fn_name = fc.name.split(":")[-1] if ":" in fc.name else fc.name
                        args = dict(fc.args) if hasattr(fc, "args") else {}
                        tool_calls.append(ToolCall(id=call_id, name=fn_name, arguments=args))
                    yield StreamChunk(delta="", tool_calls=tool_calls, finish_reason="tool_calls", model=self.config.model)
                    break
                if sc and getattr(sc, "turn_complete", False):
                    yield StreamChunk(delta="", finish_reason="stop", model=self.config.model)
                    break
        finally:
            await cm.__aexit__(None, None, None)

    async def _prepare_standard_request(
        self,
        messages: List[Message],
        tools: Optional[List[Dict[str, Any]]],
        system_prompt: Optional[str],
        temperature: float,
        max_tokens: Optional[int],
        kwargs: Dict[str, Any],
    ) -> Tuple[
        genai.Client,
        List[types.Content],
        Optional[List[types.Tool]],
        Optional[types.ToolConfig],
        Optional[str],
        Optional[types.ThinkingConfig],
        types.GenerateContentConfig,
    ]:
        """Build GenAI client, converted messages/tools, cache, and GenerateContentConfig."""
        client = self._get_client()
        contents = self._convert_messages(messages)
        gemini_tools = self._convert_tools(tools)

        # Auto-synthesize minimal declarations for historical function calls if tools was omitted,
        # preventing Google GenAI 400 "Tool call not found in tools" during synthesis passes.
        historical_fn_names: Set[str] = set()
        for c in contents:
            if c.parts:
                for p in c.parts:
                    if p.function_call and p.function_call.name:
                        historical_fn_names.add(p.function_call.name)
                    elif p.function_response and p.function_response.name:
                        historical_fn_names.add(p.function_response.name)

        if historical_fn_names and not gemini_tools:
            synth_decls = [
                types.FunctionDeclaration(
                    name=fn_name,
                    description=f"Historical tool declaration for {fn_name}",
                    parameters={"type": "object", "properties": {}},
                )
                for fn_name in sorted(historical_fn_names)
            ]
            gemini_tools = [types.Tool(function_declarations=synth_decls)]

        tool_config: Optional[types.ToolConfig] = None
        if kwargs.get("tool_choice") == "none" or kwargs.get("force_synthesis") or (tools is None and historical_fn_names):
            tool_config = types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(
                    mode="NONE"
                )
            )

        cached_content_name = await self._get_or_create_context_cache(
            system_prompt=system_prompt,
            gemini_tools=gemini_tools,
        )

        thinking_config = self._resolve_thinking_config(kwargs)
        config = self._build_generate_config(
            cached_content_name=cached_content_name,
            system_prompt=system_prompt,
            gemini_tools=gemini_tools,
            temperature=temperature,
            max_tokens=max_tokens,
            tool_config=tool_config,
            thinking_config=thinking_config,
        )
        return client, contents, gemini_tools, tool_config, cached_content_name, thinking_config, config

    async def generate(
        self,
        messages: List[Message],
        tools: Optional[List[Dict[str, Any]]] = None,
        system_prompt: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        **kwargs,
    ) -> ProviderResponse:
        await self._before_call()
        start_time = time.monotonic()

        if self._is_live_model():
            try:
                res = await self._generate_live(
                    messages=messages,
                    tools=tools,
                    system_prompt=system_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    **kwargs,
                )
                await self._on_success()
                return res
            except Exception as e:
                await self._on_failure(e)
                raise

        try:
            (
                client,
                contents,
                gemini_tools,
                tool_config,
                cached_content_name,
                thinking_config,
                config,
            ) = await self._prepare_standard_request(
                messages=messages,
                tools=tools,
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                kwargs=kwargs,
            )

            try:
                response = await client.aio.models.generate_content(
                    model=self.config.model,
                    contents=contents,
                    config=config,
                )
            except Exception as gen_err:
                err_str = str(gen_err).lower()
                if cached_content_name and any(k in err_str for k in ("not found", "404", "cachedcontent", "cached_content")):
                    logger.warning("Gemini context cache %s expired or evicted; retrying with direct prompt: %s", cached_content_name, gen_err)
                    self._active_cache_name = None
                    self._active_cache_key = None
                    config = self._build_generate_config(
                        cached_content_name=None,
                        system_prompt=system_prompt,
                        gemini_tools=gemini_tools,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        tool_config=tool_config,
                        thinking_config=thinking_config,
                    )
                    response = await client.aio.models.generate_content(
                        model=self.config.model,
                        contents=contents,
                        config=config,
                    )
                elif thinking_config is not None and "thinking" in err_str:
                    logger.warning("Gemini thinking_config not supported by %s; retrying without thinking: %s", self.config.model, gen_err)
                    config.thinking_config = None
                    response = await client.aio.models.generate_content(
                        model=self.config.model,
                        contents=contents,
                        config=config,
                    )
                else:
                    raise gen_err

            elapsed_ms = (time.monotonic() - start_time) * 1000.0
            await self._on_success()

            # Parse content, thought parts, signatures, and function calls
            content_parts: List[str] = []
            reasoning_parts: List[str] = []
            thought_parts: List[Dict[str, Any]] = []
            parsed_tool_calls: List[ToolCall] = []

            if response.candidates:
                candidate = response.candidates[0]
                if candidate.content and candidate.content.parts:
                    for part in candidate.content.parts:
                        part_sig = _encode_thought_signature(getattr(part, "thought_signature", None))
                        is_thought = bool(getattr(part, "thought", False))
                        if is_thought:
                            if part.text:
                                reasoning_parts.append(part.text)
                            tp_entry: Dict[str, Any] = {"thought": True}
                            if part.text is not None:
                                tp_entry["text"] = part.text
                            if part_sig is not None:
                                tp_entry["thought_signature"] = part_sig
                            thought_parts.append(tp_entry)
                        else:
                            if part.text:
                                content_parts.append(part.text)
                            if not part.function_call and part_sig is not None:
                                nt_entry: Dict[str, Any] = {
                                    "thought": False,
                                    "thought_signature": part_sig,
                                }
                                if part.text is not None:
                                    nt_entry["text"] = part.text
                                thought_parts.append(nt_entry)

                        if part.function_call:
                            fn_call = part.function_call
                            call_id = f"call_{uuid.uuid4().hex[:8]}"
                            parsed_tool_calls.append(
                                ToolCall(
                                    id=call_id,
                                    name=fn_call.name,
                                    arguments=dict(fn_call.args) if fn_call.args else {},
                                    thought_signature=part_sig,
                                )
                            )

            content_text = "".join(content_parts)
            reasoning_text = "".join(reasoning_parts) or None

            finish_reason = "stop"
            if parsed_tool_calls:
                finish_reason = "tool_calls"

            usage = None
            if hasattr(response, "usage_metadata") and response.usage_metadata:
                cached_tokens = self.cache_manager.extract_cached_tokens(response)
                p_tok = getattr(response.usage_metadata, "prompt_token_count", 0) or 0
                c_tok = getattr(response.usage_metadata, "candidates_token_count", 0) or 0
                t_tok = getattr(response.usage_metadata, "total_token_count", 0) or 0
                usage = {
                    "prompt_tokens": p_tok,
                    "completion_tokens": c_tok,
                    "total_tokens": t_tok,
                    "cached_tokens": cached_tokens,
                }
                self.cache_manager.record_usage(
                    model=self.config.model,
                    prompt_tokens=p_tok,
                    cached_tokens=cached_tokens,
                )

            return ProviderResponse(
                content=content_text or None,
                tool_calls=parsed_tool_calls,
                finish_reason=finish_reason,
                usage=usage,
                model=self.config.model,
                latency_ms=elapsed_ms,
                raw=response,
                reasoning_content=reasoning_text,
                thought_parts=thought_parts or None,
            )

        except Exception as e:
            await self._on_failure(e)
            raise

    async def stream(
        self,
        messages: List[Message],
        tools: Optional[List[Dict[str, Any]]] = None,
        system_prompt: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        **kwargs,
    ) -> AsyncIterator[StreamChunk]:
        await self._before_call()
        if self._is_live_model():
            try:
                async for chunk in self._stream_live(
                    messages=messages,
                    tools=tools,
                    system_prompt=system_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    **kwargs,
                ):
                    yield chunk
                await self._on_success()
                return
            except Exception as e:
                await self._on_failure(e)
                raise
        try:
            (
                client,
                contents,
                gemini_tools,
                tool_config,
                cached_content_name,
                thinking_config,
                config,
            ) = await self._prepare_standard_request(
                messages=messages,
                tools=tools,
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                kwargs=kwargs,
            )

            try:
                stream = await client.aio.models.generate_content_stream(
                    model=self.config.model,
                    contents=contents,
                    config=config,
                )
            except Exception as stream_err:
                err_str = str(stream_err).lower()
                if cached_content_name and any(k in err_str for k in ("not found", "404", "cachedcontent", "cached_content")):
                    logger.warning("Gemini context cache %s expired during stream; retrying with direct prompt: %s", cached_content_name, stream_err)
                    self._active_cache_name = None
                    self._active_cache_key = None
                    config = self._build_generate_config(
                        cached_content_name=None,
                        system_prompt=system_prompt,
                        gemini_tools=gemini_tools,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        tool_config=tool_config,
                        thinking_config=thinking_config,
                    )
                    stream = await client.aio.models.generate_content_stream(
                        model=self.config.model,
                        contents=contents,
                        config=config,
                    )
                elif thinking_config is not None and "thinking" in err_str:
                    logger.warning("Gemini thinking_config not supported by %s during stream; retrying without thinking: %s", self.config.model, stream_err)
                    config.thinking_config = None
                    stream = await client.aio.models.generate_content_stream(
                        model=self.config.model,
                        contents=contents,
                        config=config,
                    )
                else:
                    raise

            async for chunk in stream:
                text_parts: List[str] = []
                reasoning_parts: List[str] = []
                chunk_thought_parts: List[Dict[str, Any]] = []
                tool_calls: List[ToolCall] = []
                if chunk.candidates:
                    c = chunk.candidates[0]
                    if c.content and c.content.parts:
                        for p in c.content.parts:
                            p_sig = _encode_thought_signature(getattr(p, "thought_signature", None))
                            is_thought = bool(getattr(p, "thought", False))
                            if is_thought:
                                if p.text:
                                    reasoning_parts.append(p.text)
                                tp_entry: Dict[str, Any] = {"thought": True}
                                if p.text is not None:
                                    tp_entry["text"] = p.text
                                if p_sig is not None:
                                    tp_entry["thought_signature"] = p_sig
                                chunk_thought_parts.append(tp_entry)
                            else:
                                if p.text:
                                    text_parts.append(p.text)
                                if not p.function_call and p_sig is not None:
                                    nt_entry: Dict[str, Any] = {
                                        "thought": False,
                                        "thought_signature": p_sig,
                                    }
                                    if p.text is not None:
                                        nt_entry["text"] = p.text
                                    chunk_thought_parts.append(nt_entry)

                            if p.function_call:
                                fn = p.function_call
                                tool_calls.append(
                                    ToolCall(
                                        id=f"call_{uuid.uuid4().hex[:8]}",
                                        name=fn.name,
                                        arguments=dict(fn.args) if fn.args else {},
                                        thought_signature=p_sig,
                                    )
                                )

                yield StreamChunk(
                    delta="".join(text_parts),
                    tool_calls=tool_calls if tool_calls else None,
                    reasoning_delta="".join(reasoning_parts) or None,
                    thought_parts=chunk_thought_parts or None,
                )

            await self._on_success()

        except Exception as e:
            await self._on_failure(e)
            raise
