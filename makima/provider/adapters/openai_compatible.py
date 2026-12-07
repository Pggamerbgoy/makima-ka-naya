"""
Makima v2 — OpenAI-Compatible Provider Adapter.
Drives Groq (Free tier Llama 3.3 70B), OpenRouter (Free models), and local Ollama (100% offline).
Zero-Cost Guarantee: Zero mandatory paid keys. Operates natively with free tiers and local daemon.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, AsyncIterator, Dict, List, Optional

from openai import AsyncOpenAI

from makima.config import BackendConfig
from makima.provider.adapters.base import (
    BaseProvider,
    Message,
    ProviderResponse,
    StreamChunk,
    ToolCall,
)
from makima.provider.cache import CacheStrategy, get_cache_manager
from makima.provider.circuit_breaker import CircuitBreaker


class OpenAICompatibleProvider(BaseProvider):
    """
    Adapter for standard OpenAI Chat Completions API format.
    Fully compatible with Groq, OpenRouter, Cerebras, and Ollama localhost.
    Integrated with Unified Prompt & KV Cache Manager.
    """

    def __init__(
        self,
        config: BackendConfig,
        circuit_breaker: Optional[CircuitBreaker] = None,
    ):
        super().__init__(config=config, circuit_breaker=circuit_breaker)
        self._client: Optional[AsyncOpenAI] = None
        self._cached_tools_key: Optional[str] = None
        self._cached_tools_payload: Optional[List[Dict[str, Any]]] = None
        self.cache_manager = get_cache_manager()
        self.cache_strategy = self.cache_manager.get_strategy(
            adapter=config.adapter,
            base_url=config.base_url,
            model=config.model,
        )

    def _supports_explicit_cache_control(self) -> bool:
        """
        Checks if the target endpoint supports Anthropic/OpenRouter explicit
        `cache_control: {"type": "ephemeral"}` content blocks.
        """
        return self.cache_strategy == CacheStrategy.EXPLICIT_CACHE_CONTROL

    def _get_client(self) -> AsyncOpenAI:
        """Initializes AsyncOpenAI client with target base_url and API key."""
        if self._client is None:
            # Ollama does not require real API key; default to dummy string
            api_key = self.config.api_key or ("ollama" if self.config.adapter == "ollama" else None)
            if not api_key:
                raise ValueError(
                    f"Missing API key for provider '{self.name}'. "
                    f"Please configure '{self.config.api_key_env}' in environment or .env."
                )

            self._client = AsyncOpenAI(
                api_key=api_key,
                base_url=self.config.base_url,
                timeout=60.0,
            )
        return self._client

    def _supports_reasoning_replay(self) -> bool:
        """
        Determines whether the target OpenAI-compatible endpoint accepts `reasoning_content`
        in assistant message history during multi-step tool calling (DeepSeek, DashScope, etc.).
        Strict endpoints (api.openai.com, api.groq.com standard) reject unknown assistant keys.
        """
        base_l = (self.config.base_url or "").lower()
        model_l = (self.config.model or "").lower()
        if any(k in base_l for k in ("deepseek", "dashscope", "openrouter", "localhost", "127.0.0.1")) or self.config.adapter == "ollama":
            return True
        if any(k in model_l for k in ("reasoner", "r1", "qwq", "thinking", "nemotron")):
            return True
        return False

    def _supports_strict_tool_schemas(self) -> bool:
        """
        Returns True only when the target backend natively supports OpenAI Strict
        Structured Outputs (`strict: True` and nullable `type: [T, "null"]`).
        """
        adapter_l = (self.config.adapter or "").lower()
        if adapter_l == "ollama":
            return False
        base_l = (self.config.base_url or "").lower()
        model_l = (self.config.model or "").lower()
        if not base_l or any(
            host in base_l
            for host in ("api.openai.com", "openai.azure.com", ".cognitiveservices.azure.com")
        ):
            return adapter_l == "openai"
        if "openrouter" in base_l:
            return model_l.startswith("openai/") or bool(
                re.search(r"(?:^|[/:-])(?:gpt-4o|gpt-4\.1|gpt-5|o[134])(?:$|[-:])", model_l)
            )
        return False

    @staticmethod
    def _is_reasoning_effort_model(model_name: str) -> bool:
        model_l = (model_name or "").lower()
        if any(
            token in model_l
            for token in (
                "gpt-oss",
                "qwen3",
                "qwq",
                "deepseek-r1",
                "reasoner",
                "thinking",
                "nemotron",
            )
        ):
            return True
        return bool(re.search(r"(?:^|[/:-])o[134](?:$|[-:])", model_l))

    REASONING_MIN_MAX_TOKENS: int = 4096

    def _is_reasoning_model(self, extra_kwargs: Optional[Dict[str, Any]] = None) -> bool:
        """Determines whether the model or current invocation has reasoning enabled."""
        if extra_kwargs and extra_kwargs.get("enable_thinking"):
            return True
        model_name = self.config.model or ""
        if self._is_reasoning_effort_model(model_name):
            return True
        model_l = model_name.lower()
        if any(token in model_l for token in ("reasoner", "r1", "qwq", "thinking", "gpt-oss", "qwen3", "nemotron")):
            return True
        return False

    def _resolve_effective_max_tokens(
        self,
        max_tokens: Optional[int],
        extra_kwargs: Optional[Dict[str, Any]] = None,
    ) -> Optional[int]:
        """
        Ensures reasoning-enabled models receive an effective completion token floor of at least
        4096 tokens when max_tokens is unspecified or set too low, preventing completion starvation
        (finish_reason='length').
        """
        if self._is_reasoning_model(extra_kwargs):
            if max_tokens is None or max_tokens < self.REASONING_MIN_MAX_TOKENS:
                return self.REASONING_MIN_MAX_TOKENS
        return max_tokens

    @staticmethod
    def _extract_reasoning(obj: Any) -> Optional[str]:
        """Extracts reasoning_content or reasoning string from OpenAI SDK message/delta objects."""
        if obj is None:
            return None
        for attr in ("reasoning_content", "reasoning"):
            val = getattr(obj, attr, None)
            if isinstance(val, str) and val:
                return val
        extra = getattr(obj, "model_extra", None)
        if isinstance(extra, dict):
            for attr in ("reasoning_content", "reasoning"):
                val = extra.get(attr)
                if isinstance(val, str) and val:
                    return val
        return None

    def _format_messages(
        self,
        messages: List[Message],
        system_prompt: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Formats canonical messages into OpenAI chat payload format with prompt-cache alignment."""
        return self.cache_manager.format_messages(
            messages=messages,
            system_prompt=system_prompt,
            strategy=self.cache_strategy,
            include_reasoning=self._supports_reasoning_replay(),
        )

    def _format_tools(self, tools: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
        """Ensures tools comply with standard OpenAI function schema structure with canonical sorting & caching."""
        return self.cache_manager.format_tools(
            tools=tools,
            strategy=self.cache_strategy,
        )

    def _apply_thinking_kwargs(self, call_kwargs: Dict[str, Any], extra_kwargs: Dict[str, Any]) -> None:
        """Propagates optional enable_thinking controls consistently across generate() and stream()."""
        enable_thinking = extra_kwargs.pop("enable_thinking", None)
        if enable_thinking is None:
            return
        base_lower = (self.config.base_url or "").lower()
        existing_extra = call_kwargs.get("extra_body")
        extra_body: Dict[str, Any] = dict(existing_extra) if isinstance(existing_extra, dict) else {}
        if any(host in base_lower for host in ("dashscope", "aliyuncs.com")):
            extra_body["enable_thinking"] = bool(enable_thinking)
        elif any(host in base_lower for host in ("nvidia.com", "integrate.api.nvidia")):
            raw_ctk = extra_body.get("chat_template_kwargs")
            ctk = dict(raw_ctk) if isinstance(raw_ctk, dict) else {}
            ctk["enable_thinking"] = bool(enable_thinking)
            extra_body["chat_template_kwargs"] = ctk
        elif self._is_reasoning_effort_model(self.config.model):
            self._apply_reasoning_effort_thinking(extra_body, base_lower, bool(enable_thinking))
        if extra_body:
            call_kwargs["extra_body"] = extra_body

    @staticmethod
    def _apply_reasoning_effort_thinking(
        extra_body: Dict[str, Any],
        base_lower: str,
        enable_thinking: bool,
    ) -> None:
        """Apply OpenRouter/Groq reasoning effort toggles without mixing conflicting fields."""
        if "openrouter" in base_lower:
            if enable_thinking:
                extra_body.pop("reasoning", None)
                extra_body["reasoning_effort"] = "medium"
            else:
                extra_body.pop("reasoning_effort", None)
                extra_body["reasoning"] = {"effort": "none"}
        elif "groq" in base_lower:
            extra_body["reasoning_effort"] = "medium" if enable_thinking else "low"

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

        try:
            client = self._get_client()
            formatted_messages = self._format_messages(messages, system_prompt=system_prompt)
            formatted_tools = self._format_tools(tools)

            call_kwargs: Dict[str, Any] = {
                "model": self.config.model,
                "messages": formatted_messages,
                "temperature": temperature,
            }
            effective_max_tokens = self._resolve_effective_max_tokens(max_tokens, kwargs)
            if effective_max_tokens is not None:
                call_kwargs["max_tokens"] = effective_max_tokens
            if formatted_tools:
                call_kwargs["tools"] = formatted_tools
                if kwargs.get("tool_choice"):
                    call_kwargs["tool_choice"] = kwargs["tool_choice"]
                elif kwargs.get("force_synthesis"):
                    call_kwargs["tool_choice"] = "none"

            self._apply_thinking_kwargs(call_kwargs, kwargs)

            response = await client.chat.completions.create(**call_kwargs)
            elapsed_ms = (time.monotonic() - start_time) * 1000.0
            choices = getattr(response, "choices", None)
            if not choices:
                raise ValueError(
                    f"Provider '{self.name}' ({self.config.model}) returned empty choices."
                )
            await self._on_success()

            choice = choices[0]
            message = getattr(choice, "message", None)
            content = getattr(message, "content", None) if message is not None else None
            reasoning = self._extract_reasoning(message)
            tool_calls: List[ToolCall] = []

            if message is not None and getattr(message, "tool_calls", None):
                for tc in message.tool_calls:
                    fn = getattr(tc, "function", None)
                    raw_args = getattr(fn, "arguments", None) if fn is not None else None
                    args: Dict[str, Any] = {}
                    if raw_args:
                        try:
                            args = json.loads(raw_args)
                        except json.JSONDecodeError:
                            args = {"raw_arguments": raw_args}
                    tool_calls.append(
                        ToolCall(
                            id=getattr(tc, "id", None) or f"call_{len(tool_calls)}",
                            name=getattr(fn, "name", "") or "",
                            arguments=args,
                        )
                    )

            usage = None
            if getattr(response, "usage", None):
                cached_tokens = self.cache_manager.extract_cached_tokens(response)
                p_tok = getattr(response.usage, "prompt_tokens", 0) or 0
                c_tok = getattr(response.usage, "completion_tokens", 0) or 0
                t_tok = getattr(response.usage, "total_tokens", 0) or 0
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
                content=content if (isinstance(content, str) and content.strip()) else None,
                tool_calls=tool_calls,
                finish_reason=getattr(choice, "finish_reason", None) or "stop",
                usage=usage,
                model=self.config.model,
                latency_ms=elapsed_ms,
                raw=response,
                reasoning_content=reasoning,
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
        try:
            client = self._get_client()
            formatted_messages = self._format_messages(messages, system_prompt=system_prompt)
            formatted_tools = self._format_tools(tools)

            call_kwargs: Dict[str, Any] = {
                "model": self.config.model,
                "messages": formatted_messages,
                "temperature": temperature,
                "stream": True,
            }
            effective_max_tokens = self._resolve_effective_max_tokens(max_tokens, kwargs)
            if effective_max_tokens is not None:
                call_kwargs["max_tokens"] = effective_max_tokens
            if formatted_tools:
                call_kwargs["tools"] = formatted_tools
                if kwargs.get("tool_choice"):
                    call_kwargs["tool_choice"] = kwargs["tool_choice"]
                elif kwargs.get("force_synthesis"):
                    call_kwargs["tool_choice"] = "none"

            self._apply_thinking_kwargs(call_kwargs, kwargs)

            base_l = (self.config.base_url or "").lower()
            if any(k in base_l for k in ("openai.com", "openrouter.ai", "groq.com", "deepseek.com")):
                call_kwargs["stream_options"] = {"include_usage": True}

            stream_resp = await client.chat.completions.create(**call_kwargs)
            # Function call IDs, names, and JSON arguments arrive across multiple
            # delta chunks. Accumulate them instead of silently dropping tool calls.
            pending_tool_calls: Dict[int, Dict[str, str]] = {}

            async for chunk in stream_resp:
                usage_obj = getattr(chunk, "usage", None)
                if usage_obj:
                    c_tok = self.cache_manager.extract_cached_tokens(usage_obj)
                    p_tok = getattr(usage_obj, "prompt_tokens", 0) or 0
                    self.cache_manager.record_usage(
                        model=self.config.model,
                        prompt_tokens=p_tok,
                        cached_tokens=c_tok,
                    )

                choices = getattr(chunk, "choices", None)
                if not choices:
                    continue
                choice = choices[0]
                delta = getattr(choice, "delta", None)
                delta_text = getattr(delta, "content", None) or ""
                delta_reasoning = self._extract_reasoning(delta)
                finish_reason = getattr(choice, "finish_reason", None)

                for tool_delta in (getattr(delta, "tool_calls", None) or []):
                    raw_index = getattr(tool_delta, "index", None)
                    try:
                        tool_index = int(raw_index)
                    except (TypeError, ValueError):
                        tool_index = len(pending_tool_calls)
                    entry = pending_tool_calls.setdefault(
                        tool_index,
                        {"id": "", "name": "", "arguments": ""},
                    )
                    call_id = getattr(tool_delta, "id", None)
                    if call_id:
                        entry["id"] = str(call_id)
                    function_delta = getattr(tool_delta, "function", None)
                    fn_name = getattr(function_delta, "name", None)
                    if fn_name:
                        entry["name"] += str(fn_name)
                    arguments_fragment = getattr(function_delta, "arguments", None)
                    if arguments_fragment:
                        entry["arguments"] += str(arguments_fragment)

                yield StreamChunk(
                    delta=delta_text,
                    finish_reason=finish_reason,
                    reasoning_delta=delta_reasoning,
                )

            if pending_tool_calls:
                completed_calls: List[ToolCall] = []
                for tool_index in sorted(pending_tool_calls):
                    parts = pending_tool_calls[tool_index]
                    raw_arguments = parts["arguments"] or "{}"
                    try:
                        parsed_arguments = json.loads(raw_arguments)
                        if not isinstance(parsed_arguments, dict):
                            parsed_arguments = {"raw_arguments": raw_arguments}
                    except json.JSONDecodeError:
                        parsed_arguments = {"raw_arguments": raw_arguments}
                    completed_calls.append(
                        ToolCall(
                            id=parts["id"] or f"stream_call_{tool_index}",
                            name=parts["name"],
                            arguments=parsed_arguments,
                        )
                    )
                yield StreamChunk(
                    delta="",
                    tool_calls=completed_calls,
                    finish_reason="tool_calls",
                )

            await self._on_success()

        except Exception as e:
            await self._on_failure(e)
            raise
