"""
Makima v2 — Dynamic Zero-Cost ParetoRouter.
Architectural Pattern: Multi-criteria Pareto Frontier Selection with Task Cascades and Jittered Fallback.
Zero-Hardcoding Guarantee: Dynamically probes env keys and local Ollama daemon (/api/tags).
Zero-Cost Policy: Exclusively routes through free-tier quotas and 100% offline local models.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from typing import Any, Callable, Dict, List, Optional, Tuple


from makima.config import BackendConfig, MakimaSettings, get_settings
from makima.provider.adapters.base import BaseProvider, Message, ProviderResponse, ToolCall
from makima.provider.adapters.gemini import GeminiProvider
from makima.provider.adapters.openai_compatible import OpenAICompatibleProvider
from makima.provider.circuit_breaker import CircuitBreaker, CircuitBreakerOpenError

logger = logging.getLogger("makima.provider.router")


class ProviderMetrics:
    """Tracks runtime performance metrics including Exponentially Weighted Moving Average (EWMA) latency."""

    def __init__(self, default_latency_ms: float = 300.0, alpha: float = 0.25):
        self.ewma_latency_ms: float = default_latency_ms
        self.alpha: float = alpha
        self.total_requests: int = 0
        self.successful_requests: int = 0
        self.failed_requests: int = 0
        self.last_used: float = 0.0

    def update_success(self, latency_ms: float) -> None:
        self.total_requests += 1
        self.successful_requests += 1
        self.last_used = time.monotonic()
        # EWMA latency update: S_t = alpha * Y_t + (1 - alpha) * S_{t-1}
        self.ewma_latency_ms = (self.alpha * latency_ms) + ((1.0 - self.alpha) * self.ewma_latency_ms)

    def update_failure(self) -> None:
        self.total_requests += 1
        self.failed_requests += 1
        self.last_used = time.monotonic()
        # Penalty multiplier on failure
        self.ewma_latency_ms *= 1.5


class ParetoCandidate:
    """Represents a candidate provider evaluated along multi-dimensional Pareto criteria."""

    def __init__(
        self,
        name: str,
        provider: BaseProvider,
        cascade_rank: int,
        latency_tier_score: int,
        ewma_ms: float,
        failure_count: int,
        is_available: bool,
    ):
        self.name = name
        self.provider = provider
        self.cascade_rank = cascade_rank
        self.latency_tier_score = latency_tier_score
        self.ewma_ms = ewma_ms
        self.failure_count = failure_count
        self.is_available = is_available

    @property
    def sort_key(self) -> Tuple[int, int, int, int, int]:
        """
        Pareto Sort Tuple:
          1. Availability: 0 (Available) < 1 (Unavailable / Circuit Open)
          2. Health Penalty: 0 (0 consecutive failures) < 1 (active failures demoted)
          3. Cascade Preference: Configured task cascade rank for healthy models
          4. EWMA Latency: Bucketed latency
          5. Failure Count: Total consecutive failures
        """
        return (
            0 if self.is_available else 1,
            1 if self.failure_count > 0 else 0,
            self.cascade_rank,
            int(round(self.ewma_ms / 50.0)),
            self.failure_count,
        )


class ParetoRouter:
    """
    Intelligent zero-cost model router for Makima v2.
    Routes tasks (fast_chat, code, deep_reasoning, vision, offline) to optimal free backends.
    """

    LATENCY_SCORES = {
        "fast": 1,
        "standard": 2,
        "slow": 3,
    }

    def __init__(
        self,
        settings: Optional[MakimaSettings] = None,
        *,
        strict_local_availability: bool = False,
    ):
        self.settings = settings or get_settings()
        self.strict_local_availability = strict_local_availability
        self._providers: Dict[str, BaseProvider] = {}
        self._metrics: Dict[str, ProviderMetrics] = {}
        self._ollama_probed_models: List[str] = []
        self._initialized = False
        self._lock = asyncio.Lock()
        self._register_backends()

    @property
    def ollama_probed_models(self) -> List[str]:
        """Returns discovered models from local Ollama daemon."""
        return self._ollama_probed_models

    def _register_backends(self) -> None:
        """Dynamically registers configured backends and baseline metrics."""
        for name, config in self.settings.providers.backends.items():
            if name not in self._providers:
                provider = self._create_provider(name, config)
                self._providers[name] = provider

                default_latency = 100.0 if config.latency_tier == "fast" else 400.0
                self._metrics[name] = ProviderMetrics(default_latency_ms=default_latency)

    def _create_provider(self, name: str, config: BackendConfig) -> BaseProvider:
        """Instantiates the appropriate strategy adapter for a configured backend."""
        cb_conf = self.settings.providers.circuit_breaker
        circuit_breaker = CircuitBreaker(
            name=name,
            max_failures=cb_conf.max_failures,
            cooldown_seconds=cb_conf.cooldown_seconds,
            jitter=cb_conf.jitter,
        )

        if config.adapter == "gemini":
            return GeminiProvider(config=config, circuit_breaker=circuit_breaker)
        elif config.adapter in ("openai", "ollama"):
            return OpenAICompatibleProvider(config=config, circuit_breaker=circuit_breaker)
        else:
            raise ValueError(f"Unsupported adapter type '{config.adapter}' for backend '{name}'")

    async def initialize(self) -> None:
        """Dynamically registers configured backends and probes the local Ollama daemon."""
        async with self._lock:
            if self._initialized:
                return

            self._register_backends()
            # Probe local Ollama if available
            await self.probe_ollama()
            self._initialized = True

    async def probe_ollama(self) -> List[str]:
        """Probes Ollama daemon on localhost:11434 to discover active offline models."""
        ollama_cfg = self.settings.get_backend("ollama")
        base_url = ollama_cfg.base_url if ollama_cfg and ollama_cfg.base_url else "http://localhost:11434"
        tags_url = f"{base_url.rstrip('/')}/api/tags"

        try:
            from makima.core.http_pool import get_shared_client
            client = await get_shared_client()
            resp = await client.get(tags_url, timeout=1.5)
            if resp.status_code == 200:
                data = resp.json()
                models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
                self._ollama_probed_models = models
                logger.info(f"Discovered local Ollama models: {models}")
                return models
        except Exception as e:
            logger.debug(f"Ollama daemon not reachable at {tags_url}: {e}")

        self._ollama_probed_models = []
        return []

    def _backend_allowed_for_task(self, backend_name: str, task: str) -> bool:
        """Enforce optional backend task scopes across cascades, preferences, and fallback."""
        config = self.settings.providers.backends.get(backend_name)
        if config is None:
            provider = self._providers.get(backend_name)
            config = getattr(provider, "config", None)
        allowed_tasks = getattr(config, "allowed_tasks", None)
        if allowed_tasks is None:
            return True
        allowed = {str(item).strip().lower() for item in allowed_tasks}
        return str(task).strip().lower() in allowed

    def _is_candidate_available(self, name: str, provider: BaseProvider) -> bool:
        """
        Evaluates availability for routing and fallback.
        BackendConfig treats Ollama as keyless/available, while benchmark runs
        require an active daemon probe when strict_local_availability=True.
        """
        if (
            self.strict_local_availability
            and name == "ollama"
            and not self._ollama_probed_models
        ):
            return False
        return provider.is_available

    def get_ranked_candidates(self, task: str = "fast_chat") -> List[ParetoCandidate]:
        """
        Evaluates and ranks candidates compatible with a task cascade using Pareto criteria.
        """
        cascade = self.settings.providers.cascades.get(task, [])
        if not cascade:
            # Fallback to all configured backends
            cascade = list(self.settings.providers.backends.keys())

        candidates: List[ParetoCandidate] = []
        for rank, name in enumerate(cascade):
            provider = self._providers.get(name)
            if not provider or not self._backend_allowed_for_task(name, task):
                continue

            config = provider.config
            metrics = self._metrics.get(name, ProviderMetrics())
            tier_score = self.LATENCY_SCORES.get(config.latency_tier, 2)
            is_avail = self._is_candidate_available(name, provider)

            candidate = ParetoCandidate(
                name=name,
                provider=provider,
                cascade_rank=rank,
                latency_tier_score=tier_score,
                ewma_ms=metrics.ewma_latency_ms,
                failure_count=provider.circuit_breaker.consecutive_failures,
                is_available=is_avail,
            )
            candidates.append(candidate)

        # Sort candidates along Pareto frontier
        candidates.sort(key=lambda c: c.sort_key)
        return candidates

    def select_provider(self, task: str = "fast_chat") -> BaseProvider:
        """Returns the optimal available provider for the given task."""
        candidates = self.get_ranked_candidates(task)
        for c in candidates:
            if c.is_available:
                return c.provider

        # If all candidates in cascade are unavailable, pick the first configured provider as last resort
        if candidates:
            return candidates[0].provider

        raise RuntimeError(f"No providers configured or available for task '{task}'.")

    @staticmethod
    def _history_has_unsigned_tool_calls(messages: List[Message]) -> bool:
        """Return True if prior assistant messages contain tool calls lacking Gemini thought_signature."""
        for msg in messages:
            if msg.role == "assistant" and getattr(msg, "tool_calls", None):
                for tc in msg.tool_calls:
                    if not getattr(tc, "thought_signature", None):
                        return True
        return False

    @staticmethod
    def _prepare_provider_kwargs(
        provider: BaseProvider,
        candidate_tools: Optional[List[Dict[str, Any]]],
        resumed_messages: List[Message],
        base_kwargs: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Strip tool_choice/force_synthesis for Gemini when no tools or tool history exist."""
        provider_kwargs = dict(base_kwargs)
        adapter_name = str(getattr(getattr(provider, "config", None), "adapter", "") or "").strip().lower()
        if (
            not candidate_tools
            and adapter_name == "gemini"
            and not any(
                m.role == "tool" or bool(getattr(m, "tool_calls", None))
                for m in resumed_messages
            )
        ):
            provider_kwargs.pop("tool_choice", None)
            provider_kwargs.pop("force_synthesis", None)
        return provider_kwargs

    @staticmethod
    def _adapt_tools_for_provider(
        provider: BaseProvider,
        tools: Optional[List[Dict[str, Any]]],
        tool_metadata: Optional[Dict[str, Any]],
    ) -> Optional[List[Dict[str, Any]]]:
        """Adapts active tool schemas per candidate provider (OpenAI strict vs Gemini canonical)."""
        if not tools or not tool_metadata:
            return tools
        adapter_name = str(getattr(getattr(provider, "config", None), "adapter", "") or "").lower()
        is_gemini = adapter_name == "gemini" or provider.__class__.__name__.lower().startswith("gemini")
        if hasattr(provider, "_supports_strict_tool_schemas") and callable(provider._supports_strict_tool_schemas):
            use_strict = bool(provider._supports_strict_tool_schemas())
        else:
            base_url = str(getattr(getattr(provider, "config", None), "base_url", "") or "").lower()
            use_strict = adapter_name == "openai" and (
                not base_url or "api.openai.com" in base_url or "azure.com" in base_url
            )
        adapted: List[Dict[str, Any]] = []
        for schema in tools:
            if not isinstance(schema, dict):
                adapted.append(schema)
                continue
            fn = schema.get("function")
            t_name = fn.get("name") if isinstance(fn, dict) else schema.get("name")
            meta_obj = tool_metadata.get(str(t_name or "")) if t_name else None
            if is_gemini and meta_obj is not None and hasattr(meta_obj, "to_gemini_dict"):
                adapted.append(meta_obj.to_gemini_dict())
            elif not is_gemini and meta_obj is not None and hasattr(meta_obj, "to_dict"):
                adapted.append(meta_obj.to_dict(strict=use_strict))
            else:
                adapted.append(schema)
        return adapted

    @staticmethod
    async def _emit_stream_text(on_chunk: Callable[[str], Any], text: str) -> None:
        cb = on_chunk(text)
        if inspect.isawaitable(cb):
            await cb

    @classmethod
    async def _buffer_or_emit_delta(
        cls,
        delta: str,
        *,
        has_non_ws: bool,
        pending_leading_ws: List[str],
        accumulated_parts: List[str],
        on_chunk: Callable[[str], Any],
    ) -> bool:
        if not has_non_ws and not delta.strip():
            pending_leading_ws.append(delta)
            return False
        if not has_non_ws and pending_leading_ws:
            ws_prefix = "".join(pending_leading_ws)
            pending_leading_ws.clear()
            accumulated_parts.append(ws_prefix)
            await cls._emit_stream_text(on_chunk, ws_prefix)
        accumulated_parts.append(delta)
        await cls._emit_stream_text(on_chunk, delta)
        return True

    async def _consume_provider_stream(
        self,
        *,
        provider: BaseProvider,
        backend_name: str,
        resumed_messages: List[Message],
        system_prompt: Optional[str],
        candidate_tools: Optional[List[Dict[str, Any]]],
        temperature: float,
        max_tokens: Optional[int],
        provider_kwargs: Dict[str, Any],
        on_chunk: Callable[[str], Any],
        prefix_text: str,
        accumulated_parts: List[str],
        metrics: Optional[ProviderMetrics],
        start_time: float,
    ) -> ProviderResponse:
        accumulated_reasoning: List[str] = []
        accumulated_thought_parts: List[Dict[str, Any]] = []
        accumulated_tool_calls: List[ToolCall] = []
        pending_leading_ws: List[str] = []
        has_non_ws = bool(prefix_text.strip())
        last_finish = "stop"
        stream_iter = provider.stream(
            messages=resumed_messages,
            system_prompt=system_prompt,
            tools=candidate_tools,
            temperature=temperature,
            max_tokens=max_tokens,
            **provider_kwargs,
        )
        if inspect.isawaitable(stream_iter):
            stream_iter = await stream_iter
        async for chunk in stream_iter:
            if chunk.delta:
                has_non_ws = await self._buffer_or_emit_delta(
                    chunk.delta,
                    has_non_ws=has_non_ws,
                    pending_leading_ws=pending_leading_ws,
                    accumulated_parts=accumulated_parts,
                    on_chunk=on_chunk,
                )
            if getattr(chunk, "reasoning_delta", None):
                accumulated_reasoning.append(chunk.reasoning_delta)
            if getattr(chunk, "thought_parts", None):
                accumulated_thought_parts.extend(chunk.thought_parts)
            if chunk.tool_calls:
                accumulated_tool_calls.extend(chunk.tool_calls)
            if chunk.finish_reason:
                last_finish = chunk.finish_reason
        elapsed_ms = (time.monotonic() - start_time) * 1000.0
        if metrics:
            metrics.update_success(elapsed_ms)
        full_content = prefix_text + "".join(accumulated_parts)
        reasoning_joined = "".join(accumulated_reasoning)
        return ProviderResponse(
            content=full_content if full_content.strip() else None,
            tool_calls=accumulated_tool_calls,
            finish_reason="tool_calls" if accumulated_tool_calls else last_finish,
            model=getattr(provider.config, "model", backend_name),
            latency_ms=elapsed_ms,
            reasoning_content=reasoning_joined or None,
            thought_parts=accumulated_thought_parts or None,
        )

    async def execute_with_fallback(
        self,
        task: str,
        messages: List[Message],
        system_prompt: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        preferred_backend: Optional[str] = None,
        on_chunk: Optional[Callable[[str], Any]] = None,
        tool_metadata: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> ProviderResponse:
        """
        Dispatches request along the Pareto frontier cascade with automatic failover.
        If a provider encounters a rate limit (429) or connection error, the circuit breaker trips
        and the router seamlessly falls back to the next free backend.
        """
        if not self._initialized:
            await self.initialize()

        candidates = self.get_ranked_candidates(task)
        if not candidates:
            raise RuntimeError(f"No provider candidates found for task '{task}'.")

        # A UI-selected backend is a preference, not a bypass of availability
        # and fallback policy. Move it to the front when it belongs to the
        # configured cascade; the normal circuit-breaker fallback remains intact.
        if preferred_backend:
            preferred = next((c for c in candidates if c.name == preferred_backend), None)
            if preferred is not None:
                candidates = [preferred] + [c for c in candidates if c is not preferred]
            elif (
                preferred_backend in self._providers
                and self._backend_allowed_for_task(preferred_backend, task)
            ):
                prov = self._providers[preferred_backend]
                if self._is_candidate_available(preferred_backend, prov):
                    pref_cand = ParetoCandidate(
                        name=preferred_backend,
                        provider=prov,
                        cascade_rank=-1,
                        latency_tier_score=self.LATENCY_SCORES.get(prov.config.latency_tier, 2),
                        ewma_ms=self._metrics.get(preferred_backend, ProviderMetrics()).ewma_latency_ms,
                        failure_count=prov.circuit_breaker.consecutive_failures,
                        is_available=True,
                    )
                    candidates = [pref_cand] + candidates

        # Append any additional available configured backends not already in the task cascade
        # so 403 FreeTierOnly / 429 on one model seamlessly fails over to other active free models.
        seen_names = {c.name for c in candidates}
        extra_available: List[ParetoCandidate] = []
        for rank_idx, (b_name, b_prov) in enumerate(self._providers.items(), start=len(candidates)):
            if (
                b_name not in seen_names
                and self._is_candidate_available(b_name, b_prov)
                and self._backend_allowed_for_task(b_name, task)
            ):
                extra_available.append(
                    ParetoCandidate(
                        name=b_name,
                        provider=b_prov,
                        cascade_rank=rank_idx,
                        latency_tier_score=self.LATENCY_SCORES.get(b_prov.config.latency_tier, 2),
                        ewma_ms=self._metrics.get(b_name, ProviderMetrics()).ewma_latency_ms,
                        failure_count=b_prov.circuit_breaker.consecutive_failures,
                        is_available=True,
                    )
                )
                seen_names.add(b_name)

        extra_available.sort(
            key=lambda c: (
                1 if c.failure_count > 0 else 0,
                c.latency_tier_score,
                int(round(c.ewma_ms / 50.0)),
                c.cascade_rank,
            )
        )

        # If local Ollama was probed during initialize() and is offline (no local models found),
        # place extra available cloud backends BEFORE offline ollama so requests don't hit a closed port first.
        if self._initialized and not self._ollama_probed_models and task != "offline" and preferred_backend != "ollama":
            non_ollama = [c for c in candidates if c.name != "ollama"]
            ollama_only = [c for c in candidates if c.name == "ollama"]
            candidates = non_ollama + extra_available + ollama_only
        else:
            candidates = candidates + extra_available

        # Re-apply preferred_backend pin to the very front if requested
        if preferred_backend:
            preferred = next((c for c in candidates if c.name == preferred_backend), None)
            if preferred is not None:
                candidates = [preferred] + [c for c in candidates if c is not preferred]

        last_error: Optional[Exception] = None
        cloud_error: Optional[Exception] = None
        prefix_text: str = ""
        has_unsigned_tc = self._history_has_unsigned_tool_calls(messages)
        has_non_gemini_fallback = any(
            c.is_available
            and c.provider.is_available
            and str(getattr(getattr(c.provider, "config", None), "adapter", "") or "").strip().lower() != "gemini"
            for c in candidates
        )

        for candidate in candidates:
            provider = candidate.provider
            backend_name = candidate.name
            metrics = self._metrics.get(backend_name)

            if not candidate.is_available or not provider.is_available:
                continue

            # Prevent 400 thought_signature rejections when an OpenAI-compatible model
            # generated unsigned tool calls on earlier turns and another non-Gemini fallback exists.
            if (
                has_unsigned_tc
                and has_non_gemini_fallback
                and str(getattr(getattr(provider, "config", None), "adapter", "") or "").strip().lower() == "gemini"
                and preferred_backend != backend_name
            ):
                logger.debug(
                    "Skipping Gemini backend '%s' on mid-run fallback because prior tool_calls lack thought_signature.",
                    backend_name,
                )
                continue

            # If local Ollama was already probed during initialize() and found offline (0 models),
            # skip hitting localhost:11434 when we already have other candidates or cloud errors.
            if (
                backend_name == "ollama"
                and self._initialized
                and not self._ollama_probed_models
                and len(candidates) > 1
                and cloud_error is not None
            ):
                logger.debug("Skipping unprobed/offline local Ollama daemon after cloud error.")
                continue

            # If a previous candidate suffered mid-stream failure, construct continuation prompt
            if prefix_text:
                continuation_msg = Message(role="assistant", content=prefix_text)
                continuation_directive = Message(
                    role="user",
                    content=(
                        "[SYSTEM DIRECTIVE: The previous model stream disconnected mid-sentence. "
                        "Continue generating the remaining response starting immediately from the exact "
                        f"last word of the text above. Do NOT repeat or restart: '{prefix_text[-80:]}']"
                    ),
                )
                resumed_messages = list(messages) + [continuation_msg, continuation_directive]
            else:
                resumed_messages = messages

            candidate_tools = self._adapt_tools_for_provider(provider, tools, tool_metadata)
            provider_kwargs = self._prepare_provider_kwargs(
                provider, candidate_tools, resumed_messages, kwargs
            )

            try:
                start_time = time.monotonic()
                if on_chunk and hasattr(provider, "stream"):
                    accumulated_parts: List[str] = []
                    try:
                        return await self._consume_provider_stream(
                            provider=provider,
                            backend_name=backend_name,
                            resumed_messages=resumed_messages,
                            system_prompt=system_prompt,
                            candidate_tools=candidate_tools,
                            temperature=temperature,
                            max_tokens=max_tokens,
                            provider_kwargs=provider_kwargs,
                            on_chunk=on_chunk,
                            prefix_text=prefix_text,
                            accumulated_parts=accumulated_parts,
                            metrics=metrics,
                            start_time=start_time,
                        )
                    except NotImplementedError:
                        pass
                    except Exception as stream_err:
                        if len(accumulated_parts) > 0:
                            prefix_text += "".join(accumulated_parts)
                            if metrics:
                                metrics.update_failure()
                            logger.warning(
                                f"Mid-stream failure on '{backend_name}' after {len(accumulated_parts)} chunks. Cascading with suffix continuation to next provider."
                            )
                            last_error = stream_err
                            if backend_name != "ollama":
                                cloud_error = stream_err
                            continue
                        raise stream_err

                response = await provider.generate(
                    messages=resumed_messages,
                    system_prompt=system_prompt,
                    tools=candidate_tools,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    **provider_kwargs,
                )
                elapsed_ms = (time.monotonic() - start_time) * 1000.0

                if metrics:
                    metrics.update_success(elapsed_ms)

                if prefix_text:
                    continuation_text = response.content or ""
                    if on_chunk and continuation_text:
                        await self._emit_stream_text(on_chunk, continuation_text)
                    response.content = prefix_text + continuation_text
                elif isinstance(response.content, str) and not response.content.strip():
                    response.content = None

                return response

            except CircuitBreakerOpenError as cbe:
                logger.warning(f"Provider '{backend_name}' circuit breaker is open: {cbe}. Cascading to next candidate.")
                last_error = cbe
                if backend_name != "ollama":
                    cloud_error = cbe
                continue
            except Exception as e:
                logger.warning(f"Provider '{backend_name}' failed with {type(e).__name__}: {e}. Cascading.")
                if metrics:
                    metrics.update_failure()
                last_error = e
                if backend_name != "ollama":
                    cloud_error = e
                continue

        effective_error = cloud_error or last_error
        raise RuntimeError(
            f"All providers exhausted for task cascade '{task}'. Last error: {effective_error}"
        )

    async def close(self) -> None:
        """Gracefully closes underlying provider clients and resources."""
        for name, provider in self._providers.items():
            try:
                if hasattr(provider, "close"):
                    res = provider.close()
                    if asyncio.iscoroutine(res):
                        await res
                elif hasattr(provider, "_client") and provider._client is not None:
                    if hasattr(provider._client, "close"):
                        res = provider._client.close()
                        if asyncio.iscoroutine(res):
                            await res
            except Exception as e:
                logger.debug(f"Error closing provider '{name}': {e}")
