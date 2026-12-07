"""
Makima v2 — Hermes Core Agent Engine.
Architectural Pattern: Autonomous Hermes While-Loop with Pareto Fallback Routing, 
Dynamic Middle-Turn Context Compression, Dual-Layer Guardrail Interception,
and Dual-Tier Memory Integration (EpisodicMemory + VectorSearch + StateMemory).
Zero-Hardcoding Guarantee: Fully decoupled from model vendors, tool registries, and static prompt budgets.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import sys
import time
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence, Set, Tuple, Union

from pydantic import BaseModel, Field

from makima.core.context import ContextCompressor, filter_poisoned_history
from makima.core.guardrails import DangerousCommandError, Guardrails
from makima.core.prompts import DEFAULT_HERMES_SYSTEM_PROMPT
from makima.provider.adapters.base import Message, ProviderResponse, ToolCall
from makima.tools.contracts import failure_result, normalize_tool_result
from makima.provider.router import ParetoRouter
from makima.tools.discovery import reset_discovery_scope, set_discovery_scope
from makima.tools.selection import (
    ToolSelectionService,
    _is_live_pareto_router,
    build_compact_tool_directory,
)

# Memory subsystems — optional, graceful degradation if not injected
try:
    from makima.memory.episodic import EpisodicMemory
    from makima.memory.state import StateMemory
    from makima.memory.vector_search import VectorSearchEngine
    from makima.memory.reflection import ImplicitPreferenceLearner
except ImportError:
    EpisodicMemory = None  # type: ignore
    StateMemory = None  # type: ignore
    VectorSearchEngine = None  # type: ignore
    ImplicitPreferenceLearner = None  # type: ignore

# Telemetry & Skills subsystems — optional, graceful fallback
try:
    from makima.core.telemetry import StructuredTelemetry, get_telemetry
except ImportError:
    StructuredTelemetry = None  # type: ignore
    get_telemetry = None  # type: ignore

try:
    from makima.skills.loader import SkillsLoader
except ImportError:
    SkillsLoader = None  # type: ignore

logger = logging.getLogger("makima.core.engine")

REASONING_MIN_MAX_TOKENS: int = 4096

UNTRUSTED_EXTERNAL_DATA_TOOLS: Set[str] = {
    "web_search",
    "fetch_page",
    "fetch_web_page",
    "browser_interact",
    "read_email",
    "fetch_email",
    "read_document",
    "read_pdf",
}


def reconfigure_standard_streams() -> None:
    """Ensure standard output and error streams use UTF-8 safely on Windows."""
    import sys
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception as exc:
                logger.debug("Failed to reconfigure %s: %s", stream_name, exc)


reconfigure_standard_streams()


class EngineResult(BaseModel):
    """Encapsulates the final outcome of an autonomous agent execution run."""
    content: str
    messages: List[Message]
    turn_count: int
    tool_calls_executed: int
    completed: bool
    finish_reason: str = "stop"
    model_used: str = ""
    latency_ms: float = 0.0
    cached_tokens: int = 0
    error: Optional[str] = None
    suggestions: List[str] = Field(default_factory=list)


class HermesAgentEngine:
    """
    Autonomous Hermes agent while-loop execution engine.
    Orchestrates:
      1. User prompt ingestion and message history formatting.
      2. StateMemory + VectorSearch memory context injection into system prompt.
      3. Dynamic context compression when token budget is exceeded.
      4. ParetoRouter cascade dispatch with automatic circuit breaker fallback.
      5. Structured tool call parsing, guardrail verification, and dispatch.
      6. Recursive result collation until final answer or max_turns guard reached.
      7. EpisodicMemory persistence of all turns post-run (background task).
    """

    DEFAULT_SYSTEM_PROMPT: str = DEFAULT_HERMES_SYSTEM_PROMPT

    def _compose_system_prompt(
        self,
        system_prompt: Optional[str] = None,
        *,
        system_prompt_mode: Literal["append", "replace"] = "replace",
        custom_instructions: Optional[str] = None,
        replace_system_prompt: bool = False,
    ) -> str:
        """
        Preserve DEFAULT_SYSTEM_PROMPT at Byte 0 for append/custom_instructions paths
        while supporting explicit replacement for benchmark and internal callers.
        """
        sys_text = system_prompt.strip() if isinstance(system_prompt, str) else ""
        custom_text = custom_instructions.strip() if isinstance(custom_instructions, str) else ""
        mode = "replace" if replace_system_prompt else (system_prompt_mode or "replace").strip().lower()

        if mode == "append":
            extra_parts: List[str] = []
            if sys_text:
                extra_parts.append(sys_text)
            if custom_text and custom_text != sys_text:
                extra_parts.append(custom_text)
            extra = "\n\n".join(extra_parts).strip()
            if not extra:
                return self.DEFAULT_SYSTEM_PROMPT
            return (
                f"{self.DEFAULT_SYSTEM_PROMPT}\n\n---\n\n"
                f"<dynamic_context>\n<user_custom_instructions>\n{extra}\n</user_custom_instructions>\n</dynamic_context>"
            )

        base_prompt = (
            system_prompt
            if (replace_system_prompt and isinstance(system_prompt, str) and sys_text)
            else (sys_text if sys_text else self.DEFAULT_SYSTEM_PROMPT)
        )
        if not custom_text:
            return base_prompt
        return (
            f"{base_prompt}\n\n---\n\n"
            f"<dynamic_context>\n<user_custom_instructions>\n{custom_text}\n</user_custom_instructions>\n</dynamic_context>"
        )

    compose_system_prompt = _compose_system_prompt

    @staticmethod
    def _extract_suggestions(text: str) -> tuple[str, list[str]]:
        """Extracts JSON suggestions block from model response and returns clean text and suggestions list."""
        if not text:
            return "", []
        pattern = r"```(?:suggestions|json)?\s*(\[[\s\S]*?\])\s*```"
        match = re.search(pattern, text)
        if not match:
            return text.strip(), []
        try:
            parsed = json.loads(match.group(1))
            suggestions = [str(s).strip() for s in parsed if s][:3] if isinstance(parsed, list) else []
            clean = (text[:match.start()] + text[match.end():]).strip()
            return clean, suggestions
        except Exception:
            return text.strip(), []

    @staticmethod
    def _get_runtime_context_block() -> str:
        """
        Generates dynamic runtime context (ISO-8601 timestamp, local timezone, platform,
        and workspace path) for transient attachment to LLM messages, giving the agent
        an authoritative clock and calendar anchor without invalidating KV-cache prefixes.
        """
        from datetime import datetime
        now = datetime.now().astimezone()
        tz_name = getattr(now.tzinfo, "key", None) or str(now.tzinfo or "UTC")
        try:
            from makima.tools.filesystem.safe_io import get_workspace_dir
            ws_path = str(get_workspace_dir()).replace("\\", "/")
        except Exception:
            ws_path = "."
        return (
            f"\n\n<runtime_context>\n"
            f"Current Time: {now.isoformat()}\n"
            f"Timezone: {tz_name}\n"
            f"Platform: {sys.platform}\n"
            f"Workspace: {ws_path}\n"
            f"</runtime_context>"
        )

    @staticmethod
    def _sanitize_unicode(text: Optional[str]) -> str:
        """
        Applies Unicode NFKD normalization to convert typographic non-breaking hyphens
        (\u2011) and related incompatible glyphs into safe ASCII/UTF-8 forms.
        """
        if not text:
            return ""
        import unicodedata
        normalized = unicodedata.normalize("NFKD", text)
        normalized = re.sub(r"[\u2010-\u2015\u2212\ufe58\ufe63\uff0d]", "-", normalized)
        normalized = re.sub(r"[\u200b\ufeff]", "", normalized)
        return normalized

    @staticmethod
    def _resolve_effective_max_tokens(
        max_tokens: Optional[int],
        model_name: Optional[str] = None,
        enable_thinking: bool = False,
        **kwargs: Any,
    ) -> Optional[int]:
        """
        Ensures reasoning-enabled models receive an effective completion token floor of at least
        4096 tokens when max_tokens is unspecified or set too low, preventing completion starvation.
        """
        is_reasoning = bool(enable_thinking) or bool(kwargs.get("enable_thinking"))
        extra_kwargs = kwargs.get("extra_kwargs")
        if isinstance(extra_kwargs, dict) and extra_kwargs.get("enable_thinking"):
            is_reasoning = True

        effective_model = (model_name or kwargs.get("model") or "").lower()
        if any(term in effective_model for term in ("r1", "reason", "o1", "o3", "nemotron")):
            is_reasoning = True

        if is_reasoning:
            if max_tokens is None or max_tokens < REASONING_MIN_MAX_TOKENS:
                return REASONING_MIN_MAX_TOKENS
            return max_tokens

        return max_tokens

    @staticmethod
    def _extract_schema_name(schema: Dict[str, Any]) -> str:
        """Extract canonical tool name from either OpenAI or Gemini schema dicts."""
        fn_schema = schema.get("function") if isinstance(schema, dict) else None
        source = fn_schema if isinstance(fn_schema, dict) else schema
        return str(source.get("name") or "") if isinstance(source, dict) else ""

    @classmethod
    def _ensure_discover_meta_tool(
        cls,
        active_tools: Optional[List[Dict[str, Any]]],
        catalog_schemas: Optional[List[Dict[str, Any]]],
    ) -> Optional[List[Dict[str, Any]]]:
        """Keep `discover_tools` attached when present in `catalog_schemas` without hardcoding domain tools."""
        if active_tools is None or not catalog_schemas:
            return active_tools
        discover_schema = next(
            (s for s in catalog_schemas if isinstance(s, dict) and cls._extract_schema_name(s) == "discover_tools"),
            None,
        )
        if discover_schema is None:
            return active_tools
        active_names = {cls._extract_schema_name(s) for s in active_tools if isinstance(s, dict)}
        if "discover_tools" in active_names:
            return active_tools
        return sorted(list(active_tools) + [discover_schema], key=cls._extract_schema_name)

    @classmethod
    def _hydrate_requested_schemas(
        cls,
        active_tools: Optional[List[Dict[str, Any]]],
        full_catalog: Optional[List[Dict[str, Any]]],
        requested_names: Set[str],
    ) -> Optional[List[Dict[str, Any]]]:
        """Merge omitted/discovered schemas from `full_catalog` into `active_tools` sorted stably."""
        if not requested_names or not full_catalog:
            return active_tools
        known = {cls._extract_schema_name(s) for s in (active_tools or []) if isinstance(s, dict)}
        additions = [
            s
            for s in full_catalog
            if isinstance(s, dict)
            and cls._extract_schema_name(s) in requested_names
            and cls._extract_schema_name(s) not in known
        ]
        if not additions:
            return active_tools
        logger.info("Hydrated schemas for tools: %s", [cls._extract_schema_name(s) for s in additions])
        return sorted(list(active_tools or []) + additions, key=cls._extract_schema_name)

    @staticmethod
    def _parse_discovery_output_names(output: Any) -> List[str]:
        """Parse `discovered_tools` from a raw dict or serialized ToolResult string."""
        payload = output if isinstance(output, dict) else None
        if payload is None and isinstance(output, str) and "discovered_tools" in output:
            try:
                parsed = json.loads(output)
                payload = parsed if isinstance(parsed, dict) else None
            except Exception:
                payload = None
        if payload is None:
            return []
        data_obj = payload.get("data")
        items = payload.get("discovered_tools") or (
            data_obj.get("discovered_tools") if isinstance(data_obj, dict) else None
        )
        return [str(item) for item in items if item] if isinstance(items, (list, tuple, set)) else []

    @classmethod
    def _collect_discovered_tool_names(
        cls,
        tool_calls: Sequence[ToolCall],
        ordered_outputs: Sequence[Optional[str]],
    ) -> Set[str]:
        """Extract `discovered_tools` returned by `discover_tools` executions."""
        found: Set[str] = set()
        for call, output in zip(tool_calls, ordered_outputs):
            base_name = call.name.split(":")[-1] if ":" in call.name else call.name
            if base_name == "discover_tools" and output:
                found.update(cls._parse_discovery_output_names(output))
        return found

    @staticmethod
    def _attach_transient_turn_suffixes(
        working_messages: Sequence[Message],
        *,
        runtime_block: str = "",
        directory_block: str = "",
        browser_state_block: str = "",
    ) -> List[Message]:
        """Attach ephemeral per-turn context suffixes to shallow copies of messages for LLM dispatch."""
        messages_for_llm = list(working_messages)
        if not messages_for_llm:
            return messages_for_llm
        tail_idx = len(messages_for_llm) - 1
        last_user_idx = next(
            (idx for idx in range(tail_idx, -1, -1) if messages_for_llm[idx].role == "user"),
            None,
        )
        suffix_by_idx: Dict[int, str] = {}
        if runtime_block and messages_for_llm[tail_idx].role == "user":
            suffix_by_idx[tail_idx] = suffix_by_idx.get(tail_idx, "") + runtime_block
        if directory_block and last_user_idx is not None:
            suffix_by_idx[last_user_idx] = suffix_by_idx.get(last_user_idx, "") + directory_block
        if browser_state_block:
            suffix_by_idx[tail_idx] = suffix_by_idx.get(tail_idx, "") + browser_state_block

        for idx, suffix in suffix_by_idx.items():
            if not suffix:
                continue
            msg = messages_for_llm[idx]
            messages_for_llm[idx] = Message(
                role=msg.role,
                content=(msg.content or "") + suffix,
                name=getattr(msg, "name", None),
                tool_call_id=getattr(msg, "tool_call_id", None),
                tool_calls=getattr(msg, "tool_calls", None),
                reasoning_content=getattr(msg, "reasoning_content", None),
                thought_parts=getattr(msg, "thought_parts", None),
            )
        return messages_for_llm

    def __init__(
        self,
        router: Optional[ParetoRouter] = None,
        compressor: Optional[ContextCompressor] = None,
        guardrails: Optional[Guardrails] = None,
        default_task: str = "fast_chat",
        max_turns: int = 30,
        # Memory subsystems — all optional, engine degrades gracefully without them
        episodic_memory: Optional[Any] = None,
        vector_search: Optional[Any] = None,
        state_memory: Optional[Any] = None,
        memory_top_k: int = 5,
        preference_learner: Optional[Any] = None,
        enable_implicit_learning: bool = False,
        # Skills & Telemetry subsystems — optional
        skills_loader: Optional[Any] = None,
        telemetry: Optional[Any] = None,
        tool_selector: Optional[Any] = None,
        core_store: Optional[Any] = None,
        memory_retriever: Optional[Any] = None,
        sleep_consolidator: Optional[Any] = None,
        memory_idle_seconds: int = 60,
    ):
        self.router = router or ParetoRouter()
        self.compressor = compressor or ContextCompressor(min_tail_user_turns=4)
        self.guardrails = guardrails or Guardrails()
        self.default_task = default_task
        self.max_turns = max_turns

        # Memory subsystems
        self.episodic_memory = episodic_memory
        self.vector_search = vector_search
        self.state_memory = state_memory
        self.core_store = core_store
        self.memory_retriever = memory_retriever
        self.sleep_consolidator = sleep_consolidator
        self.memory_idle_seconds = max(1, int(memory_idle_seconds))
        self._memory_idle_events: Dict[str, asyncio.Event] = {}
        self._memory_idle_workers: Dict[str, asyncio.Task] = {}
        self.memory_top_k = memory_top_k
        self.enable_implicit_learning = enable_implicit_learning

        if core_store is not None:
            # Consolidation owns persistent writes for this runtime; do not let
            # the legacy learner mutate generated Markdown views directly.
            self.preference_learner = None
        elif preference_learner is not None:
            self.preference_learner = preference_learner
        elif enable_implicit_learning and self.state_memory is not None and ImplicitPreferenceLearner is not None:
            self.preference_learner = ImplicitPreferenceLearner(
                state_memory=self.state_memory,
                router=self.router,
            )
        else:
            self.preference_learner = None

        # Skills & Telemetry subsystems
        self.skills_loader = skills_loader
        self.telemetry = telemetry if telemetry is not None else (get_telemetry() if get_telemetry else None)
        self.tool_selector = tool_selector or ToolSelectionService.from_settings()

        # Background task registry — strong references prevent GC mid-execution
        self._background_tasks: Set[asyncio.Task] = set()
        self._persist_tasks_by_session: Dict[str, Set[asyncio.Task]] = {}

    def create_background_task(self, coro: Any, name: Optional[str] = None) -> asyncio.Task:
        """Schedules a coroutine as a background task, holding a strong reference to prevent GC."""
        task = asyncio.create_task(coro, name=name)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    def _schedule_persist_turns(
        self,
        session_id: str,
        messages: List[Message],
        turn_offset: int,
        execution_meta: Optional[Dict[str, Any]] = None,
        task_name: str = "persist_turns",
    ) -> None:
        """Track per-session episodic write tasks so subsequent reads can flush pending writes."""
        task = self.create_background_task(
            self._persist_turns_background(
                session_id, messages, turn_offset, execution_meta=execution_meta
            ),
            name=task_name,
        )
        session_tasks = self._persist_tasks_by_session.setdefault(session_id, set())
        session_tasks.add(task)

        def _cleanup(done_task: asyncio.Task) -> None:
            bucket = self._persist_tasks_by_session.get(session_id)
            if bucket is not None:
                bucket.discard(done_task)
                if not bucket:
                    self._persist_tasks_by_session.pop(session_id, None)

        task.add_done_callback(_cleanup)

    async def flush_session_persistence(
        self, session_id: Optional[str], timeout: float = 10.0
    ) -> None:
        """Wait for any in-flight episodic persistence tasks for a session before reading history."""
        if not session_id:
            return
        pending = [t for t in self._persist_tasks_by_session.get(session_id, ()) if not t.done()]
        if not pending:
            return
        try:
            await asyncio.wait_for(
                asyncio.gather(*pending, return_exceptions=True),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            logger.warning(
                "Timed out after %.1fs flushing %d episodic persist task(s) for session '%s'",
                timeout,
                len(pending),
                session_id,
            )
        except Exception as exc:
            logger.debug("Flush persistence warning for session '%s': %s", session_id, exc)

    async def _persist_turns_now(
        self,
        session_id: str,
        messages: List[Message],
        turn_offset: int,
        execution_meta: Optional[Dict[str, Any]] = None,
        timeout: float = 10.0,
    ) -> None:
        """Await episodic turn persistence before returning so immediate follow-ups see all turns."""
        if not session_id or self.episodic_memory is None:
            return
        try:
            await asyncio.wait_for(
                self._persist_turns_background(
                    session_id, messages, turn_offset, execution_meta=execution_meta
                ),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            logger.warning(
                "Timed out after %.1fs persisting %d turn(s) for session '%s'",
                timeout,
                len(messages),
                session_id,
            )
        except Exception as exc:
            logger.warning("EpisodicMemory inline persistence failed for session '%s': %s", session_id, exc)

    async def wait_background_tasks(self, timeout: Optional[float] = None) -> None:
        """Awaits all currently tracked active background tasks."""
        if not self._background_tasks:
            return
        tasks = [t for t in list(self._background_tasks) if not t.done()]
        if tasks:
            await asyncio.wait(tasks, timeout=timeout)

    @property
    def episodic(self) -> Optional[Any]:
        return self.episodic_memory

    @property
    def state(self) -> Optional[Any]:
        return self.state_memory

    @property
    def vector(self) -> Optional[Any]:
        return self.vector_search

    @staticmethod
    def _tool_selection_context(prompt: Optional[str], messages: List[Message]) -> str:
        """Build current-request-first retrieval context for bounded embedding models."""
        current_request = (prompt or "").strip()
        if not current_request:
            current_request = next(
                ((message.content or "").strip() for message in reversed(messages) if message.role == "user" and (message.content or "").strip()),
                "",
            )

        parts: List[str] = []
        if current_request:
            parts.append(f"Current user request: {current_request[:700]}")

        # Recent actions and outcomes follow the current request, not precede it.
        # This makes the latest correction more likely to survive embedding token limits.
        seen_current = False
        recent = list(reversed(messages[-12:]))
        for message in recent:
            role = message.role
            if role not in {"user", "assistant", "tool"}:
                continue

            content = (message.content or "").strip()
            if role == "user" and content:
                if not seen_current and current_request and content == current_request:
                    seen_current = True
                    continue
                parts.append(f"Recent user context: {content[:260]}")
            elif role == "assistant":
                if content:
                    parts.append(f"Recent assistant response: {content[:220]}")
                for call in getattr(message, "tool_calls", None) or []:
                    call_name = getattr(call, "name", "") or ""
                    call_arguments = getattr(call, "arguments", {}) or {}
                    if call_name:
                        parts.append(
                            "Recent structured action: "
                            + json.dumps(
                                {"tool": call_name, "arguments": call_arguments},
                                ensure_ascii=False,
                                default=str,
                            )[:320]
                        )
            elif role == "tool" and content:
                tool_name = getattr(message, "name", None) or "tool"
                parts.append(f"Recent observed result ({tool_name}): {content[:320]}")

            if sum(len(part) for part in parts) >= 2400:
                break

        context = "\n".join(parts)
        return context[:3000]

    @staticmethod
    def _extract_provider_model_and_limit(
        provider_obj: Any, fallback_model: str = ""
    ) -> Tuple[str, Optional[int]]:
        if provider_obj is None:
            return fallback_model, None
        p_cfg = getattr(provider_obj, "config", None)
        if not p_cfg:
            return fallback_model, None
        model_name = getattr(p_cfg, "model", None) or fallback_model
        raw_lim = getattr(p_cfg, "context_limit", None)
        configured_limit = raw_lim if (isinstance(raw_lim, int) and raw_lim > 0) else None
        return model_name, configured_limit

    def _resolve_model_and_context_limit(
        self,
        active_task: str = "fast_chat",
        preferred_backend: Optional[str] = None,
    ) -> Tuple[str, int]:
        """
        Resolves the target model identifier and effective context window token limit.
        Checks candidate BackendConfig.context_limit (including direct _providers lookup for
        preferred_backend), then known model patterns, then ContextCompressor.max_tokens.
        """
        model_name = preferred_backend or ""
        configured_limit: Optional[int] = None
        candidates = []

        if self.router is not None:
            try:
                candidates = self.router.get_ranked_candidates(active_task) or []
                candidate_provider = None
                if preferred_backend:
                    matched = [c for c in candidates if c.name == preferred_backend]
                    providers = getattr(self.router, "_providers", None)
                    candidate_provider = (
                        matched[0].provider
                        if matched
                        else (providers.get(preferred_backend) if isinstance(providers, dict) else None)
                    )
                elif candidates:
                    candidate_provider = candidates[0].provider
                model_name, configured_limit = self._extract_provider_model_and_limit(
                    candidate_provider, model_name
                )
            except Exception as exc:
                logger.debug("Router candidate resolution in _resolve_model_and_context_limit: %s", exc)

        if configured_limit is None:
            configured_limit = ContextCompressor.get_model_context_limit(model_name)

        if configured_limit is None and preferred_backend and candidates:
            top_prov = getattr(candidates[0], "provider", None)
            model_name, configured_limit = self._extract_provider_model_and_limit(top_prov, model_name)

        if configured_limit is None:
            configured_limit = getattr(self.compressor, "max_tokens", 286_000)

        return model_name, configured_limit

    def _calculate_history_token_budget(
        self,
        system_prompt: Optional[str] = None,
        current_prompt: Optional[str] = None,
        tool_schemas: Optional[List[Dict[str, Any]]] = None,
        active_task: str = "fast_chat",
        preferred_backend: Optional[str] = None,
        max_output_tokens: int = 4096,
        max_allowed_history: Optional[int] = None,
    ) -> int:
        """
        Computes the history budget from the selected model's real context limit.

        The budget reserves space for the system prompt, current user prompt, tools,
        completion, and safety headroom. By default there is no arbitrary history
        ceiling: the remaining context is available for history. Callers may supply
        max_allowed_history as an explicit operational cap.
        """
        _, context_limit = self._resolve_model_and_context_limit(active_task, preferred_backend)

        counter = getattr(self.compressor, "counter", None)
        count_text = getattr(counter, "count_text", None)
        effective_sys = system_prompt if system_prompt is not None else getattr(self, "DEFAULT_SYSTEM_PROMPT", "")
        sys_tokens = count_text(effective_sys) if callable(count_text) else (len(effective_sys) // 4)
        prompt_tokens = (
            count_text(current_prompt) if callable(count_text) else (len(current_prompt) // 4)
        ) if current_prompt else 0

        tool_tokens = 0
        if tool_schemas:
            try:
                serialized_schemas = json.dumps(
                    tool_schemas,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                    default=str,
                )
                tool_tokens = count_text(serialized_schemas) if callable(count_text) else (len(serialized_schemas) // 4)
            except Exception:
                tool_tokens = len(tool_schemas) * 120

        reserved_output = max(0, int(max_output_tokens))
        headroom = max(2048, int(context_limit * 0.10))
        available = max(
            0,
            context_limit - (sys_tokens + prompt_tokens + tool_tokens + reserved_output + headroom),
        )
        if max_allowed_history is not None:
            available = min(available, max(0, int(max_allowed_history)))
        return available

    @classmethod
    def _strip_spoofed_tool_traces(cls, text: str) -> str:
        """Strips faked '[Executed Tools in Turn: ...]' mock logs from assistant text response."""
        if not text:
            return ""
        return re.sub(r"\[Executed Tools in Turn:.*?\]", "", text, flags=re.DOTALL).strip()

    @classmethod
    def _resolve_allowed_tool_name(cls, raw_name: str, allowed: Set[str]) -> Optional[str]:
        """Resolves tool names across casing, namespace prefixes, and canonical aliases."""
        if not raw_name or not allowed:
            return None
        # 1. Direct exact match
        if raw_name in allowed:
            return raw_name
        # 2. Case-insensitive exact match on full raw_name (takes precedence over prefix-stripped match)
        lower_map = {n.lower(): n for n in allowed}
        if raw_name.lower() in lower_map:
            return lower_map[raw_name.lower()]
        # 3. Strip namespace prefix (e.g. default_api:Launch_App -> Launch_App)
        unprefixed = raw_name.split(":")[-1] if ":" in raw_name else raw_name
        if unprefixed in allowed:
            return unprefixed
        if unprefixed.lower() in lower_map:
            return lower_map[unprefixed.lower()]
        # 4. Canonical alias resolution
        try:
            from makima.tools.registry import CANONICAL_TOOL_ALIASES
            alias_target = (
                CANONICAL_TOOL_ALIASES.get(raw_name)
                or CANONICAL_TOOL_ALIASES.get(raw_name.lower())
                or CANONICAL_TOOL_ALIASES.get(unprefixed)
                or CANONICAL_TOOL_ALIASES.get(unprefixed.lower())
            )
            if alias_target and alias_target in allowed:
                return alias_target
            if alias_target and alias_target.lower() in lower_map:
                return lower_map[alias_target.lower()]
        except Exception:
            pass
        return None

    _resolve_tool_name_against_allowed = _resolve_allowed_tool_name

    async def _execute_tool_call(
        self,
        call: ToolCall,
        tool_executor: Optional[Callable[..., Any]],
        allowed_tool_names: Optional[Set[str]] = None,
        structured_result: bool = False,
        idempotency_key: Optional[str] = None,
        staged_for_next_turn: bool = False,
    ) -> str:
        """
        Validates safety guardrails and dispatches an individual tool call.
        Implements resilient error formatting to allow agent self-correction.
        """
        # A structured call may execute only when its schema was exposed this turn.
        if allowed_tool_names is not None:
            resolved_tool_name = self._resolve_tool_name_against_allowed(call.name, allowed_tool_names)
            if resolved_tool_name is not None:
                call.name = resolved_tool_name
            else:
                logger.warning(
                    "Rejected tool call not present in the active schema set: %s (staged=%s)",
                    call.name,
                    staged_for_next_turn,
                )
                unavailable_msg = (
                    "The tool schema was not loaded on this turn, so its full schema has been staged for your very next turn "
                    "— retry calling this tool on the next turn (or compose with currently loaded tools)."
                    if staged_for_next_turn
                    else "The tool was not exposed for this turn; choose an available tool."
                )
                result = failure_result(
                    call.name,
                    status="unavailable",
                    message=unavailable_msg,
                    error_code="TOOL_NOT_AVAILABLE",
                    retryable=staged_for_next_turn,
                    legacy_prefix=f"[TOOL_NOT_AVAILABLE: {call.name}]",
                )
                return result.to_model_text(legacy_prefix=result.message) if structured_result else result.message

        # 1. Guardrail safety check (e.g. dangerous terminal / SQL commands)
        try:
            self.guardrails.validate_tool_call(call.name, call.arguments)
        except DangerousCommandError as dce:
            logger.warning(f"Guardrail intercepted dangerous tool execution for '{call.name}': {dce}")
            result = failure_result(
                call.name,
                status="blocked",
                message=str(dce),
                error_code="GUARDRAIL_BLOCKED",
                retryable=False,
                legacy_prefix=f"[GUARDRAIL_BLOCKED: {call.name}]",
            )
            return result.to_model_text(legacy_prefix=result.message) if structured_result else result.message

        # 2. Verify tool executor availability
        if tool_executor is None:
            result = failure_result(
                call.name,
                status="unavailable",
                message="No tool executor available to handle this tool.",
                error_code="EXECUTOR_UNAVAILABLE",
                retryable=True,
                legacy_prefix=f"[TOOL_FAILED: {call.name}]",
            )
            return result.to_model_text(legacy_prefix=result.message) if structured_result else result.message

        # 3. Execute tool call safely with timeout protection
        t0 = time.monotonic()
        timeout_s = getattr(self, "tool_timeout", None)
        if timeout_s is None:
            try:
                from makima.config import get_settings
                timeout_s = float(get_settings().tool_timeout or 45.0)
            except Exception:
                timeout_s = 45.0

        try:
            async def _run_tool():
                try:
                    executor_params = inspect.signature(tool_executor).parameters
                    supports_idempotency = "idempotency_key" in executor_params or any(
                        parameter.kind == inspect.Parameter.VAR_KEYWORD
                        for parameter in executor_params.values()
                    )
                except (TypeError, ValueError):
                    supports_idempotency = False
                kwargs = {"idempotency_key": idempotency_key} if supports_idempotency and idempotency_key else {}
                res = tool_executor(call.name, call.arguments, **kwargs)
                return await res if inspect.isawaitable(res) else res

            raw_result = await asyncio.wait_for(_run_tool(), timeout=timeout_s)

            # Format tool result
            normalized_result = normalize_tool_result(call.name, raw_result)
            result_str = (
                normalized_result.to_model_text()
                if structured_result and isinstance(raw_result, (dict, list))
                else (json.dumps(raw_result, ensure_ascii=False) if isinstance(raw_result, (dict, list)) else str(raw_result))
            )

            lat_ms = (time.monotonic() - t0) * 1000.0
            if self.telemetry:
                self.telemetry.emit_sync(
                    "tool.execute",
                    {
                        "tool": call.name,
                        "latency_ms": round(lat_ms, 2),
                        "result_status": normalized_result.status,
                        "success": normalized_result.success,
                        "retryable": normalized_result.retryable,
                    },
                )

        except Exception as e:
            lat_ms = (time.monotonic() - t0) * 1000.0
            logger.error(f"Error executing tool '{call.name}': {e}", exc_info=True)
            if self.telemetry:
                self.telemetry.emit_sync(
                    "tool.error",
                    {
                        "tool": call.name,
                        "error": self.guardrails.filter_secrets(str(e)),
                        "latency_ms": round(lat_ms, 2),
                        "retryable": isinstance(e, (TimeoutError, asyncio.TimeoutError, ConnectionError)),
                    },
                )
            # Self-healing signal conforming to Master Plan spec: [TOOL_FAILED: name]
            timed_out = isinstance(e, (TimeoutError, asyncio.TimeoutError))
            normalized_result = failure_result(
                call.name,
                status="outcome_unknown" if timed_out else "failed",
                message=(
                    "Execution timed out; the action may have completed. Check the current state before retrying."
                    if timed_out else f"{type(e).__name__}: {str(e)}"
                ),
                error_code="TOOL_OUTCOME_UNKNOWN" if timed_out else type(e).__name__.upper(),
                retryable=isinstance(e, ConnectionError),
                legacy_prefix=(
                    f"[TOOL_OUTCOME_UNKNOWN: {call.name}]"
                    if timed_out else f"[TOOL_FAILED: {call.name}]"
                ),
            )
            result_str = (
                normalized_result.to_model_text(legacy_prefix=normalized_result.message)
                if structured_result
                else normalized_result.message
            )

        # 4. Cap oversized tool output dynamically with head/tail preservation (F1.3)
        max_tool_chars = 16000
        try:
            from makima.config import get_settings
            max_tool_chars = int(get_settings().max_tool_output_chars or 16000)
        except Exception:
            pass

        head_chars = int(max_tool_chars * 0.68)
        tail_chars = max_tool_chars - head_chars
        if len(result_str) > max_tool_chars:
            omitted = len(result_str) - (head_chars + tail_chars)
            result_str = (
                f"{result_str[:head_chars]}\n"
                f"[... truncated {omitted} characters ...]\n"
                f"{result_str[-tail_chars:]}"
            )

        # 5. Redact potential secret leaks from tool output before feeding back to model
        filtered = self.guardrails.filter_secrets(result_str)

        # 6. Untrusted external data fencing
        actual_name = call.name.split(":")[-1] if ":" in call.name else call.name
        if actual_name in UNTRUSTED_EXTERNAL_DATA_TOOLS and not filtered.startswith("[TOOL_FAILED:"):
            return f'<external_untrusted_data source="{actual_name}">\n{filtered}\n</external_untrusted_data>'

        return filtered

    def _sanitize_degenerate_post_tool_greeting(
        self,
        content: str,
        working_messages: List[Message],
        total_tool_calls: int,
    ) -> str:
        """
        Intercepts hallucinated/degenerate conversational resets (e.g. 'Hello, pg. Kya kaam hai aaj?')
        that some models emit after finishing concrete tool actions, replacing it with an accurate
        factual summary of what actions were performed.
        """
        if total_tool_calls <= 0 or not content:
            return content

        norm = content.strip().lower()
        prefixes = (
            "hello", "hi there", "hey there", "hi pg", "hello pg", "kya kaam", "aaj kya", "namaste",
            "how can i help", "how may i help", "what can i do", "boliye", "bolo", "haan pg"
        )
        is_greeting = (
            any(norm.startswith(prefix) for prefix in prefixes)
            and (
                (len(norm) < 140 and any(kw in norm for kw in ("kaam", "help", "assist", "today", "aaj", "karein", "bataiye", "batao")))
                or len(norm) < 40
            )
        )

        if not is_greeting:
            return content

        tools_executed = [
            f"{m.name}" for m in working_messages if m.role == "tool" and m.name
        ]
        last_tool_msg = next((m.content for m in reversed(working_messages) if m.role == "tool"), "")
        summary_str = ", ".join(tools_executed[-4:]) if tools_executed else "desktop actions"

        detail_msg = ""
        if last_tool_msg:
            try:
                parsed = json.loads(last_tool_msg)
                if isinstance(parsed, dict):
                    if "active_window" in parsed:
                        detail_msg = f" Target window: {parsed['active_window']}."
                    elif "track" in parsed or "title" in parsed:
                        detail_msg = f" Current track: {parsed.get('title') or parsed.get('track')}."
                    elif "text" in parsed:
                        detail_msg = f" Extracted text: {str(parsed['text'])[:120]}..."
                    elif "url" in parsed:
                        detail_msg = f" Page: {parsed.get('url')}."
                    elif "status" in parsed:
                        detail_msg = f" Status: {parsed.get('status')}."
            except Exception:
                detail_msg = f" Result: {last_tool_msg[:160]}..."

        return f"Executed desktop actions ({summary_str}) successfully.{detail_msg}"

    async def _build_memory_context(self, prompt: str, session_id: Optional[str]) -> str:
        """
        Injects only stable, bounded core blocks. Historical recall stays callable
        through search_memory and is not re-ranked into every turn's prompt.
        """
        if self.core_store is not None:
            try:
                return await self.core_store.format_prompt_injection()
            except Exception as e:
                logger.debug("Core memory injection skipped: %s", e)
        if self.state_memory is not None:
            try:
                return await asyncio.to_thread(self.state_memory.format_prompt_injection)
            except Exception as e:
                logger.debug("State memory injection skipped: %s", e)
        return ""

    def _schedule_memory_consolidation(self, session_id: str) -> None:
        """Start or reset one idle-debounce worker for this session."""
        if self.sleep_consolidator is None or not session_id:
            return
        event = self._memory_idle_events.setdefault(session_id, asyncio.Event())
        event.set()
        worker = self._memory_idle_workers.get(session_id)
        if worker is None or worker.done():
            task = self.create_background_task(
                self._memory_idle_worker(session_id, event),
                name=f"memory-idle-{session_id[:32]}",
            )
            self._memory_idle_workers[session_id] = task
            task.add_done_callback(lambda done, sid=session_id: self._clear_memory_idle_worker(sid, done))

    def _clear_memory_idle_worker(self, session_id: str, task: asyncio.Task) -> None:
        if self._memory_idle_workers.get(session_id) is task:
            self._memory_idle_workers.pop(session_id, None)

    async def _memory_idle_worker(self, session_id: str, event: asyncio.Event) -> None:
        while True:
            event.clear()
            try:
                await asyncio.wait_for(event.wait(), timeout=self.memory_idle_seconds)
                continue
            except asyncio.TimeoutError:
                if event.is_set():
                    continue
            try:
                await self.sleep_consolidator.consolidate_session(session_id)
            except Exception:
                logger.exception("Idle memory consolidation failed for session %s", session_id)
            if event.is_set():
                continue
            return

    async def stop_memory_consolidation(self) -> None:
        """Cancel debounce workers during orderly runtime shutdown."""
        tasks = list(self._memory_idle_workers.values())
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._memory_idle_workers.clear()
        self._memory_idle_events.clear()

    async def _build_skills_context(self, prompt: str) -> str:
        """
        Builds a skills markdown section matching user prompt keywords or active skills.
        """
        if self.skills_loader is None or not prompt:
            return ""
        try:
            matching = await asyncio.to_thread(self.skills_loader.search_skills, prompt)
            if not matching:
                # If full prompt sentence didn't match, check individual meaningful keywords
                matching = []
                words = [w.strip() for w in re.findall(r"\b\w+\b", prompt.lower()) if len(w.strip()) > 3]
                stop_words = {"what", "when", "where", "which", "with", "from", "that", "this", "then", "have", "make", "does", "right", "know", "please"}
                keywords = [w for w in words if w not in stop_words]
                for kw in keywords:
                    kw_matches = await asyncio.to_thread(self.skills_loader.search_skills, kw)
                    if kw_matches:
                        for m in kw_matches:
                            if m not in matching:
                                matching.append(m)
            # F1.1: Only inject skills that genuinely match the prompt; avoid injecting arbitrary fallback skills
            if matching:
                raw_skills = await asyncio.to_thread(
                    self.skills_loader.build_system_prompt_section, matching, 1000
                )
                if raw_skills:
                    return f"<skills>\n{raw_skills}\n</skills>"
        except Exception as e:
            logger.debug(f"SkillsLoader injection skipped: {e}")
        return ""

    async def _persist_turns_background(
        self,
        session_id: str,
        messages: List[Message],
        turn_offset: int,
        execution_meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Stores raw conversation turns in EpisodicMemory, then schedules idle
        consolidation. Only generated episode digests and durable facts are embedded.
        Only called when episodic_memory is configured. Errors are caught and logged.
        """
        if self.episodic_memory is None:
            return
        try:
            for idx, msg in enumerate(messages):
                tool_calls_data = None
                if msg.tool_calls:
                    tool_calls_data = [
                        tc.model_dump() if hasattr(tc, "model_dump") else str(tc)
                        for tc in msg.tool_calls
                    ]
                msg_meta: Dict[str, Any] = {}
                if getattr(msg, "tool_call_id", None):
                    msg_meta["tool_call_id"] = msg.tool_call_id
                if getattr(msg, "name", None):
                    msg_meta["name"] = msg.name
                if getattr(msg, "reasoning_content", None):
                    msg_meta["reasoning_content"] = msg.reasoning_content
                if getattr(msg, "thought_parts", None):
                    msg_meta["thought_parts"] = msg.thought_parts
                if msg.role == "assistant":
                    if execution_meta:
                        msg_meta.update(execution_meta)
                    else:
                        msg_meta.setdefault("tool_calls_count", len(msg.tool_calls or []))
                        msg_meta.setdefault("model_used", getattr(self, "model", getattr(self.router, "default_model", "hermes-agent")))
                        msg_meta.setdefault("latency_ms", 0.0)
                await self.episodic_memory.store_turn(
                    session_id=session_id,
                    turn_index=None,
                    role=msg.role,
                    content=msg.content or "",
                    tool_calls=tool_calls_data,
                    metadata=msg_meta if msg_meta else None,
                )
            self._schedule_memory_consolidation(session_id)
        except Exception as e:
            logger.warning(f"EpisodicMemory persistence failed for session '{session_id}': {e}")

    async def _learn_preferences_background(
        self, user_message: str, assistant_response: Optional[str] = None
    ) -> None:
        """
        Background fire-and-forget task to extract and persist implicit user preferences post-turn.
        Only runs if preference_learner is active. Zero latency impact on main loop.
        """
        if self.preference_learner is None:
            return
        try:
            learned = await self.preference_learner.learn_from_turn(
                user_message=user_message,
                assistant_response=assistant_response,
            )
            if learned and self.telemetry:
                self.telemetry.emit_sync(
                    "preference.learned",
                    {"preference": learned, "source": "implicit_reflection"},
                )
        except Exception as e:
            logger.debug(f"Implicit preference learning skipped: {e}")

    async def _synthesize_skill_background(
        self,
        *,
        prompt: str,
        messages: List[Message],
        final_response: str,
        preferred_backend: Optional[str] = None,
    ) -> None:
        if self.skills_loader is None:
            return
        fn = getattr(self.skills_loader, "synthesize_skill_from_run", None)
        if not callable(fn):
            return
        try:
            if inspect.iscoroutinefunction(fn):
                await fn(
                    prompt=prompt,
                    messages=messages,
                    final_response=final_response,
                    router=self.router,
                    preferred_backend=preferred_backend,
                )
            else:
                res = await asyncio.to_thread(
                    fn,
                    prompt=prompt,
                    messages=messages,
                    final_response=final_response,
                    router=self.router,
                    preferred_backend=preferred_backend,
                )
                if inspect.isawaitable(res):
                    await res
        except Exception as exc:
            logger.debug("Background skill synthesis skipped: %s", exc)

    def _maybe_schedule_skill_synthesis(
        self,
        *,
        prompt: Optional[str],
        run_messages: Sequence[Message],
        result: EngineResult,
        persist_to_memory: bool,
        preferred_backend: Optional[str] = None,
    ) -> None:
        if not persist_to_memory or not result.completed or result.tool_calls_executed < 3:
            return
        if self.skills_loader is None or not callable(
            getattr(self.skills_loader, "synthesize_skill_from_run", None)
        ):
            return
        try:
            from makima.config import get_settings

            if not bool(getattr(getattr(get_settings(), "skills", None), "auto_synthesize", False)):
                return
        except Exception:
            return
        self.create_background_task(
            self._synthesize_skill_background(
                prompt=prompt or "",
                messages=list(run_messages),
                final_response=result.content,
                preferred_backend=preferred_backend,
            ),
            name="skill_synthesis",
        )

    async def _retry_empty_completion(
        self,
        *,
        active_task: str,
        working_messages: Sequence[Message],
        effective_system_prompt: str,
        browser_state_block: str,
        effective_max_tokens: Optional[int],
        preferred_backend: Optional[str],
        on_chunk: Optional[Callable[[str], Any]],
    ) -> Tuple[Optional[ProviderResponse], Optional[str]]:
        """Perform one bounded tool-free synthesis retry when a no-tool turn returns empty text."""
        retry_system_prompt = (
            f"{effective_system_prompt}\n\n"
            "[SYSTEM DIRECTIVE: Your previous response produced no visible answer. "
            "Do NOT call any tools and do NOT emit hidden reasoning. "
            "Provide a concise, complete final answer directly for the user now.]"
        )
        messages_for_retry = self._attach_transient_turn_suffixes(
            working_messages,
            runtime_block=self._get_runtime_context_block(),
            browser_state_block=browser_state_block,
        )
        retry_kwargs: Dict[str, Any] = {
            "task": active_task,
            "messages": messages_for_retry,
            "system_prompt": retry_system_prompt,
            "tools": None,
            "tool_choice": "none",
            "force_synthesis": True,
            "enable_thinking": False,
            "temperature": 0.0,
            "max_tokens": effective_max_tokens,
        }
        if preferred_backend:
            retry_kwargs["preferred_backend"] = preferred_backend
        if on_chunk is not None:
            retry_kwargs["on_chunk"] = on_chunk
        try:
            resp = await self.router.execute_with_fallback(**retry_kwargs)
            return resp, None
        except Exception as exc:
            logger.warning("Bounded empty-completion synthesis retry failed: %s", exc)
            return None, f"{type(exc).__name__}: {exc}"

    async def run(
        self,
        prompt: Optional[str] = None,
        messages: Optional[List[Message]] = None,
        system_prompt: Optional[str] = None,
        tools: Optional[Union[List[Dict[str, Any]], Any]] = None,
        tool_executor: Optional[Callable[..., Any]] = None,
        task: Optional[str] = None,
        max_turns: Optional[int] = None,
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
        preferred_backend: Optional[str] = None,
        on_turn_end: Optional[Callable[[int, ProviderResponse], Any]] = None,
        on_chunk: Optional[Callable[[str], Any]] = None,
        session_id: Optional[str] = None,
        tool_tags: Optional[List[str]] = None,
        thinking_mode: Optional[str] = "auto",
        history_preloaded: bool = False,
        replace_system_prompt: bool = False,
        system_prompt_mode: Literal["append", "replace"] = "replace",
        custom_instructions: Optional[str] = None,
        persist_user_message: bool = True,
        persist_to_memory: bool = True,
        **kwargs: Any,
    ) -> EngineResult:
        """
        Runs the autonomous Hermes execution while-loop.

        Args:
            prompt: Optional user query string.
            messages: Optional existing conversation history.
            system_prompt: Custom system prompt instructions (appended to DEFAULT_SYSTEM_PROMPT
                unless replace_system_prompt=True).
            tools: Tool declarations list or ToolRegistry duck-type with get_schemas().
            tool_executor: Tool dispatch function (name, args) -> result.
            task: Task cascade identifier for ParetoRouter (e.g. 'fast_chat', 'code').
            max_turns: Maximum allowed turns before triggering guardrail cutoff.
            temperature: Model sampling temperature.
            max_tokens: Maximum tokens for response generation.
            preferred_backend: Optional configured backend to try first while
                retaining normal availability and fallback behavior.
            on_turn_end: Optional callback invoked after each model turn.
            on_chunk: Optional streaming callback invoked with incremental response text deltas.
            session_id: Optional session identifier for EpisodicMemory grouping.
            tool_tags: Optional tag filter to dynamically scope schemas from ToolRegistry.
            thinking_mode: Optional thinking control ('off', 'auto', 'on'). Defaults to 'auto'.
            history_preloaded: Set True when the caller already loaded/filtered session history.
            replace_system_prompt: Set True to fully replace DEFAULT_SYSTEM_PROMPT with system_prompt.
        """
        start_time = time.monotonic()
        active_task = task or self.default_task
        limit_turns = max_turns if max_turns is not None else self.max_turns
        effective_system_prompt = self._compose_system_prompt(
            system_prompt,
            system_prompt_mode=system_prompt_mode,
            custom_instructions=custom_instructions,
            replace_system_prompt=replace_system_prompt,
        )

        # Resolve whether extended model thinking (Chain-of-Thought) should be enabled
        thinking_mode = thinking_mode or "auto"
        mode_norm = thinking_mode.strip().lower()
        if mode_norm in ("on", "true", "1", "enabled"):
            enable_thinking = True
        elif mode_norm == "auto":
            q_lower = (prompt or "").lower()
            enable_thinking = active_task == "deep_reasoning" or any(
                kw in q_lower
                for kw in ("step by step", "prove", "architect", "complex", "deep dive", "debug", "kyu", "why does")
            )
        else:
            enable_thinking = False

        effective_max_tokens = self._resolve_effective_max_tokens(
            max_tokens,
            model_name=preferred_backend,
            enable_thinking=enable_thinking,
            **kwargs,
        )

        # Telemetry: emit run_start
        if self.telemetry:
            self.telemetry.emit_sync(
                "engine.run_start",
                {"session_id": session_id, "task": active_task, "prompt": (prompt or "")[:100]},
            )

        # Memory & Skills context injection — run concurrently via asyncio.gather
        # Skip heavy ONNX embedding lookup on trivial ultra-short greetings (<12 chars)
        query_for_memory = (prompt or "").strip()
        greeting_norm = re.sub(r"[^a-z0-9\s]", "", query_for_memory.lower()).strip()
        is_trivial_greeting = len(greeting_norm) <= 20 and greeting_norm in {
            "hi", "hello", "hey", "hii", "helo", "yo", "sup", "ok", "okay", "thanks", "thank you",
            "namaste", "aur batao", "hi neurix", "hi neurix ai", "hello neurix", "hello neurix ai",
            "hey neurix", "hey neurix ai", "namaste neurix", "namaste neurix ai",
        }
        mem_coro = (
            self._build_memory_context(query_for_memory if not is_trivial_greeting else "", session_id)
            if (self.core_store is not None or self.state_memory is not None)
            else asyncio.sleep(0, result="")
        )
        skills_coro = (
            self._build_skills_context(query_for_memory)
            if (self.skills_loader is not None and query_for_memory and not is_trivial_greeting)
            else asyncio.sleep(0, result="")
        )
        memory_context, skills_section = await asyncio.gather(mem_coro, skills_coro)
        # LLM Prompt Caching Alignment (Static Prefix -> Dynamic Suffix):
        # Keep the immutable base system prompt at Byte 0 so OpenAI, Groq, DeepSeek, Gemini 2.5,
        # Anthropic/OpenRouter, and local Ollama KV-prefix caches achieve 100% hit rate on the
        # ~1,750-token core instructions + StateMemory prefix across turns and sub-turns.
        if memory_context:
            effective_system_prompt = effective_system_prompt + "\n\n---\n\n" + memory_context
        if skills_section:
            wrapped_skills = (
                skills_section
                if skills_section.strip().startswith("<skills>")
                else f"<skills>\n{skills_section}\n</skills>"
            )
            effective_system_prompt = effective_system_prompt + "\n\n---\n\n" + wrapped_skills

        # Resolve the complete currently enabled tool catalogue once for this request.
        # Done before history loading so tool schemas can be deducted from the token budget.
        # Primary schemas omit conditional fallback tools during normal turns;
        # the full catalogue is retained for explicit recovery turns after a miss/error.
        tool_catalog_schemas: Optional[List[Dict[str, Any]]] = None
        all_tool_catalog_schemas: Optional[List[Dict[str, Any]]] = None
        tool_metadata: Dict[str, Any] = {}
        effective_executor = tool_executor

        if tools is not None:
            if hasattr(tools, "get_schemas") and callable(tools.get_schemas):
                try:
                    sig = inspect.signature(tools.get_schemas)
                    if "tags" in sig.parameters and tool_tags is not None:
                        tool_catalog_schemas = tools.get_schemas(tags=tool_tags)
                    else:
                        tool_catalog_schemas = tools.get_schemas()
                except Exception:
                    tool_catalog_schemas = tools.get_schemas()
                if hasattr(tools, "get_all_schemas") and callable(tools.get_all_schemas):
                    try:
                        all_sig = inspect.signature(tools.get_all_schemas)
                        if "tags" in all_sig.parameters and tool_tags is not None:
                            all_tool_catalog_schemas = tools.get_all_schemas(tags=tool_tags)
                        else:
                            all_tool_catalog_schemas = tools.get_all_schemas()
                    except Exception as exc:
                        logger.debug("Full schema catalogue unavailable; recovery will use primary schemas: %s", exc)
                if effective_executor is None and hasattr(tools, "execute"):
                    try:
                        from makima.tools.selection import ToolExecutionGateway
                        from makima.tools.registry import ToolRegistry
                        if isinstance(tools, ToolExecutionGateway):
                            effective_executor = tools.execute
                        elif isinstance(tools, ToolRegistry):
                            effective_executor = ToolExecutionGateway(
                                tools,
                                approval_policy="fail_closed",
                                telemetry=self.telemetry,
                            ).execute
                        else:
                            effective_executor = tools.execute
                    except Exception:
                        effective_executor = tools.execute

                if hasattr(tools, "list_tools") and callable(tools.list_tools):
                    try:
                        available_objects = (
                            tools.list_tools(tags=tool_tags)
                            if tool_tags is not None
                            else tools.list_tools()
                        )
                        tool_metadata = {
                            str(getattr(tool_object, "name", "")): tool_object
                            for tool_object in available_objects
                            if getattr(tool_object, "name", None)
                        }
                    except Exception as exc:
                        logger.debug("Tool metadata lookup skipped: %s", exc)
            elif isinstance(tools, list):
                tool_catalog_schemas = tools
                all_tool_catalog_schemas = tools

        if tool_catalog_schemas:
            seen_names = set()
            deduped_schemas = []
            for schema in tool_catalog_schemas:
                if not isinstance(schema, dict):
                    continue
                if schema.get("type") == "function" and isinstance(schema.get("function"), dict):
                    name = schema["function"].get("name")
                else:
                    name = schema.get("name")

                if name:
                    if name in seen_names:
                        continue
                    seen_names.add(name)
                deduped_schemas.append(schema)

            # Preserve deterministic catalogue ordering for provider-side prefix caching.
            deduped_schemas.sort(
                key=lambda schema: (
                    schema.get("function", {}).get("name", "")
                    if isinstance(schema.get("function"), dict)
                    else schema.get("name", "")
                )
            )
            tool_catalog_schemas = deduped_schemas or None
        else:
            tool_catalog_schemas = None

        # Normalize the recovery catalogue separately: unlike normal schemas, it
        # intentionally includes conditional fallback tools but still preserves order.
        if all_tool_catalog_schemas:
            seen_all_names = set()
            deduped_all_schemas = []
            for schema in all_tool_catalog_schemas:
                if not isinstance(schema, dict):
                    continue
                function_schema = schema.get("function")
                schema_name = (
                    function_schema.get("name")
                    if isinstance(function_schema, dict)
                    else schema.get("name")
                )
                if schema_name:
                    if schema_name in seen_all_names:
                        continue
                    seen_all_names.add(schema_name)
                deduped_all_schemas.append(schema)
            deduped_all_schemas.sort(
                key=lambda schema: (
                    schema.get("function", {}).get("name", "")
                    if isinstance(schema.get("function"), dict)
                    else schema.get("name", "")
                )
            )
            all_tool_catalog_schemas = deduped_all_schemas or None
        else:
            all_tool_catalog_schemas = tool_catalog_schemas

        # Normalize working messages
        working_messages: List[Message] = []
        if messages or history_preloaded:
            if messages:
                working_messages.extend(messages)
        elif session_id and self.episodic_memory is not None:
            await self.flush_session_persistence(session_id)
            # Rehydrate history from the actual remaining model context budget.
            # The current prompt, system prompt, tool schemas, completion reserve, and
            # safety headroom are deducted before any episodic rows are loaded.
            history_budget = self._calculate_history_token_budget(
                system_prompt=effective_system_prompt,
                current_prompt=prompt,
                tool_schemas=tool_catalog_schemas,
                active_task=active_task,
                preferred_backend=preferred_backend,
                max_output_tokens=max_tokens if max_tokens is not None else 4096,
            )
            if history_budget > 0:
                try:
                    try:
                        history_messages = await self.episodic_memory.get_recent_messages(
                            session_id=session_id,
                            max_tokens=history_budget,
                            token_counter=getattr(self.compressor, "counter", None),
                        )
                    except TypeError:
                        # Support adapters that accept max_tokens but not token_counter.
                        try:
                            history_messages = await self.episodic_memory.get_recent_messages(
                                session_id=session_id,
                                max_tokens=history_budget,
                            )
                        except TypeError:
                            # Do not fall back to a fixed message count: that could overflow
                            # the model context when the calculated history budget is small.
                            logger.warning(
                                "Episodic adapter for session '%s' does not support token-budget history loading; "
                                "skipping history to preserve the context limit.",
                                session_id,
                            )
                            history_messages = []
                    filtered_history = filter_poisoned_history(history_messages)
                    working_messages.extend(filtered_history)
                    logger.info(
                        "Rehydrated %d history messages for session '%s' using token budget: %d tokens",
                        len(filtered_history),
                        session_id,
                        history_budget,
                    )
                except Exception as exc:
                    logger.debug("Episodic history load skipped for %s: %s", session_id, exc)
            else:
                logger.info(
                    "Skipping episodic history for session '%s': no context tokens remain after fixed prompt/tool reserves.",
                    session_id,
                )

        # Track the first message created by this run so both the user prompt
        # and the resulting assistant/tool turns are persisted.
        messages_before = len(working_messages)
        # Keep an append-only ledger of messages produced by this run. The working
        # history may later be compressed, so persistence must not rely on its indices.
        run_messages: List[Message] = []
        if prompt:
            user_message = Message(role="user", content=prompt)
            working_messages.append(user_message)
            if persist_user_message:
                run_messages.append(user_message)

        if not working_messages:
            raise ValueError("HermesAgentEngine requires either 'prompt' or non-empty 'messages'.")

        turn = 0
        total_tool_calls = 0
        total_cached_tokens = 0
        last_model_used = ""
        last_finish_reason = "stop"
        last_batch_signature = ""
        consecutive_identical_batches = 0
        signature_history: List[str] = []
        force_synthesis_next_turn = False
        pending_tool_schemas_next_turn: Set[str] = set()
        discovered_tool_names: Set[str] = set()
        exposed_tool_names: Set[str] = set()

        # Warm the disk-cached synthetic intent index lazily once per changed tool signature
        # when a real live router is available (non-blocking background task).
        if (
            all_tool_catalog_schemas
            and _is_live_pareto_router(self.router)
            and hasattr(self.tool_selector, "ensure_synthetic_index")
        ):
            self.create_background_task(
                self.tool_selector.ensure_synthetic_index(
                    all_tool_catalog_schemas,
                    self.router,
                    tool_metadata=tool_metadata,
                    preferred_backend=preferred_backend,
                ),
                name="synthetic_tool_index_warmup",
            )

        # Hermes Autonomous While-Loop
        while turn < limit_turns:
            turn += 1
            logger.debug(f"Starting Hermes engine turn {turn}/{limit_turns}")

            # 0. 100% Immutable System Prompt for Perfect KV-Cache Prefix Reuse
            turn_system_prompt = effective_system_prompt
            browser_state_block = ""
            try:
                from makima.tools.browser.automation import get_browser_controller
                browser_summary = get_browser_controller().get_active_context_summary()
                if browser_summary:
                    browser_state_block = f"\n\n<active_browser_state>\n{browser_summary}\n</active_browser_state>"
            except Exception:
                pass

            # 1. Dynamic Context Compression Check
            # Always resolve real BackendConfig.context_limit (including when preferred_backend is set)
            # so 1M (gemini), 131K (nvidia_nim), and 64K (openrouter_free) budgets are enforced accurately.
            resolved_model, resolved_limit = self._resolve_model_and_context_limit(
                active_task, preferred_backend
            )
            current_model = last_model_used or resolved_model or preferred_backend
            custom_comp_budget = (
                getattr(self.compressor, "max_tokens", ContextCompressor.DEFAULT_MAX_TOKENS)
                != ContextCompressor.DEFAULT_MAX_TOKENS
            )
            turn1_context_limit: Optional[int] = None
            if not custom_comp_budget:
                model_specific_limit = (
                    ContextCompressor.get_model_context_limit(last_model_used)
                    if last_model_used
                    else None
                )
                turn1_context_limit = model_specific_limit or resolved_limit

            if self.compressor.needs_compression(
                working_messages,
                system_prompt=turn_system_prompt,
                model=current_model,
                max_tokens=turn1_context_limit,
            ):
                logger.info(f"Context exceeds budget at turn {turn}. Performing middle-turn compression.")
                if hasattr(self.compressor, "compress_async"):
                    working_messages = await self.compressor.compress_async(
                        working_messages,
                        system_prompt=turn_system_prompt,
                        model=current_model,
                        max_tokens=turn1_context_limit,
                        router=self.router if _is_live_pareto_router(self.router) else None,
                        preferred_backend=preferred_backend,
                    )
                else:
                    working_messages = self.compressor.compress(
                        working_messages,
                        system_prompt=turn_system_prompt,
                        model=current_model,
                        max_tokens=turn1_context_limit,
                    )

            # 2. Semantic selection + persistent discovery meta-tool & hydrated schemas
            active_tools_for_turn = tool_catalog_schemas
            if active_tools_for_turn:
                # Adaptive per-turn retrieval: Turn 1 anchors on the user prompt; Turn 2+ prioritizes
                # any explicit next-step intent stated by the assistant before the prompt tail so tool
                # phase shifts (e.g. scrape -> write_file) stay inside the 128-token embedding window.
                if turn == 1:
                    selection_query = prompt
                else:
                    _last_asst = next(
                        (m for m in reversed(working_messages) if m.role == "assistant"), None
                    )
                    _last_text = str((_last_asst.content or "") if _last_asst else "").strip()[:300]
                    _original_tail = str(prompt or "").strip()[:260]
                    if _last_text:
                        selection_query = f"{_last_text} | Original task: {_original_tail}"
                    else:
                        selection_query = prompt

                selection_context = self._tool_selection_context(selection_query, working_messages)
                select_kwargs: Dict[str, Any] = {"tool_metadata": tool_metadata}
                try:
                    select_params = inspect.signature(self.tool_selector.select_schemas).parameters
                except (TypeError, ValueError):
                    select_params = {}
                if "router" in select_params and turn == 1:
                    select_kwargs["router"] = self.router
                if "preferred_backend" in select_params and preferred_backend:
                    select_kwargs["preferred_backend"] = preferred_backend

                active_tools_for_turn = await self.tool_selector.select_schemas(
                    tool_catalog_schemas,
                    selection_context,
                    **select_kwargs,
                )
                active_tools_for_turn = self._ensure_discover_meta_tool(
                    active_tools_for_turn, tool_catalog_schemas
                )

                if self.telemetry:
                    self.telemetry.emit_sync(
                        "tool.selection",
                        {
                            "candidate_count": len(tool_catalog_schemas),
                            "selected_count": len(active_tools_for_turn or []),
                            "candidate_tools": [self._extract_schema_name(s) for s in (active_tools_for_turn or [])],
                        },
                    )

            # Hydrate tools requested explicitly via discover_tools (persists for the entire run),
            # tools already exposed on earlier turns (preventing mid-run schema eviction),
            # plus single-turn hidden/fallback recovery tools.
            hydrate_names = (
                discovered_tool_names
                | exposed_tool_names
                | pending_tool_schemas_next_turn
            )
            if hydrate_names:
                active_tools_for_turn = self._hydrate_requested_schemas(
                    active_tools_for_turn,
                    all_tool_catalog_schemas or tool_catalog_schemas,
                    hydrate_names,
                )
                pending_tool_schemas_next_turn.clear()

            if active_tools_for_turn:
                for _schema in active_tools_for_turn:
                    _schema_name = self._extract_schema_name(_schema)
                    if _schema_name:
                        exposed_tool_names.add(_schema_name)

            # Build compact auto-generated directory ONLY when tools were filtered out and discover_tools is exposed.
            tool_directory_block = ""
            full_catalog = all_tool_catalog_schemas or tool_catalog_schemas or []
            if active_tools_for_turn is not None and len(active_tools_for_turn) < len(full_catalog):
                if any(self._extract_schema_name(s) == "discover_tools" for s in active_tools_for_turn if isinstance(s, dict)):
                    directory_text = build_compact_tool_directory(full_catalog, tool_metadata=tool_metadata)
                    if directory_text:
                        tool_directory_block = f"\n\n<available_tool_directory>\n{directory_text}\n</available_tool_directory>"

            # When active tools are provided to the model, strictly clamp temperature
            # to 0.0 to guarantee deterministic tool selection and exact parameter formatting.
            turn_temperature = 0.0 if active_tools_for_turn else temperature

            messages_for_llm = self._attach_transient_turn_suffixes(
                working_messages,
                runtime_block=self._get_runtime_context_block(),
                directory_block=tool_directory_block,
                browser_state_block=browser_state_block,
            )

            router_kwargs: Dict[str, Any] = {
                "task": active_task,
                "messages": messages_for_llm,
                "system_prompt": turn_system_prompt,
                "tools": active_tools_for_turn,
                "temperature": turn_temperature,
                "max_tokens": effective_max_tokens,
            }
            if force_synthesis_next_turn:
                active_tools_for_turn = None
                router_kwargs["tools"] = None
                router_kwargs["tool_choice"] = "none"
                router_kwargs["force_synthesis"] = True
                turn_system_prompt = (
                    f"{turn_system_prompt}\n\n"
                    "[SYSTEM DIRECTIVE: Repeated tool invocations detected. "
                    "Do NOT call any more tools. Synthesize a complete, accurate final response for the user "
                    "right now using the existing gathered information. "
                    "CRITICAL: Do NOT output a greeting (e.g. 'Hello, kya kaam hai aaj?'). You MUST report "
                    "what tools were executed, what was observed or found, and address the user's request directly.]"
                )
                router_kwargs["system_prompt"] = turn_system_prompt
            # Keep compatibility with lightweight test routers and third-party
            # integrations that predate backend pinning.
            if preferred_backend:
                router_kwargs["preferred_backend"] = preferred_backend
            router_kwargs["enable_thinking"] = False if force_synthesis_next_turn else enable_thinking
            if on_chunk is not None:
                router_kwargs["on_chunk"] = on_chunk
            response: ProviderResponse = await self.router.execute_with_fallback(**router_kwargs)

            last_model_used = response.model
            last_finish_reason = response.finish_reason
            if response.usage and isinstance(response.usage, dict):
                total_cached_tokens += int(response.usage.get("cached_tokens", 0) or 0)

            # 3. Append assistant response turn to working history
            assistant_msg = Message(
                role="assistant",
                content=response.content,
                reasoning_content=getattr(response, "reasoning_content", None),
                thought_parts=getattr(response, "thought_parts", None),
                tool_calls=response.tool_calls if response.tool_calls else None,
            )
            working_messages.append(assistant_msg)
            run_messages.append(assistant_msg)

            # Optional turn-end observer hook
            if on_turn_end:
                cb_res = on_turn_end(turn, response)
                if inspect.isawaitable(cb_res):
                    await cb_res

            # Plain-text tool traces are untrusted model output, never executable actions.
            # Only provider-native structured tool_calls may reach dispatch.
            if not response.tool_calls and response.content and "[Executed Tools in Turn:" in response.content:
                logger.warning(
                    "Ignored a plain-text tool execution trace in turn %d; no structured tool call was returned.",
                    turn,
                )
                clean_content = self._strip_spoofed_tool_traces(response.content)
                if clean_content:
                    response.content = (
                        clean_content
                        + "\n\n[No action was executed: the model returned a plain-text tool trace, "
                        "not a structured tool call.]"
                    )
                else:
                    response.content = (
                        "No action was executed because the model returned a plain-text tool trace "
                        "instead of a structured tool call."
                    )
                assistant_msg.content = response.content

            # Finalize only when the provider returned no structured tool calls.
            if not response.tool_calls:
                if not (response.content or "").strip():
                    if working_messages and working_messages[-1] is assistant_msg:
                        working_messages.pop()
                    if run_messages and run_messages[-1] is assistant_msg:
                        run_messages.pop()

                    retry_resp, retry_err = await self._retry_empty_completion(
                        active_task=active_task,
                        working_messages=working_messages,
                        effective_system_prompt=effective_system_prompt,
                        browser_state_block=browser_state_block,
                        effective_max_tokens=effective_max_tokens,
                        preferred_backend=preferred_backend,
                        on_chunk=on_chunk,
                    )
                    if (
                        retry_resp is not None
                        and not retry_resp.tool_calls
                        and (retry_resp.content or "").strip()
                    ):
                        response = retry_resp
                        last_model_used = retry_resp.model or last_model_used
                        last_finish_reason = retry_resp.finish_reason or last_finish_reason
                        if retry_resp.usage and isinstance(retry_resp.usage, dict):
                            total_cached_tokens += int(retry_resp.usage.get("cached_tokens", 0) or 0)
                        assistant_msg = Message(
                            role="assistant",
                            content=retry_resp.content,
                            reasoning_content=getattr(retry_resp, "reasoning_content", None),
                            thought_parts=getattr(retry_resp, "thought_parts", None),
                        )
                        working_messages.append(assistant_msg)
                        run_messages.append(assistant_msg)
                    else:
                        elapsed_ms = (time.monotonic() - start_time) * 1000.0
                        fail_finish_reason = (
                            (getattr(retry_resp, "finish_reason", None) if retry_resp is not None else None)
                            or last_finish_reason
                            or "empty"
                        )
                        fail_model = (
                            (getattr(retry_resp, "model", None) if retry_resp is not None else None)
                            or last_model_used
                        )
                        if retry_err:
                            fail_msg = (
                                f"[EMPTY_RESPONSE] Model returned an empty response without tool calls "
                                f"(finish_reason={fail_finish_reason}). Retry failed: {retry_err}"
                            )
                        else:
                            fail_msg = (
                                f"[EMPTY_RESPONSE] Model returned an empty response without tool calls "
                                f"(finish_reason={fail_finish_reason})."
                            )
                        result = EngineResult(
                            content=fail_msg,
                            messages=working_messages,
                            turn_count=turn,
                            tool_calls_executed=total_tool_calls,
                            completed=False,
                            finish_reason=fail_finish_reason,
                            model_used=fail_model,
                            latency_ms=elapsed_ms,
                            cached_tokens=total_cached_tokens,
                            error=fail_msg,
                        )
                        if persist_to_memory and session_id and self.episodic_memory is not None and run_messages:
                            await self._persist_turns_now(
                                session_id,
                                list(run_messages),
                                messages_before,
                                execution_meta={
                                    "tool_calls_count": total_tool_calls,
                                    "model_used": fail_model,
                                    "latency_ms": elapsed_ms,
                                    "error": fail_msg,
                                },
                            )
                        if self.telemetry:
                            self.telemetry.emit_sync(
                                "engine.run_complete",
                                {
                                    "session_id": session_id,
                                    "turn_count": turn,
                                    "tool_calls_executed": total_tool_calls,
                                    "latency_ms": round(elapsed_ms, 2),
                                    "cached_tokens": total_cached_tokens,
                                    "model": fail_model,
                                    "completed": False,
                                    "error": fail_msg,
                                },
                            )
                        return result

                elapsed_ms = (time.monotonic() - start_time) * 1000.0
                final_content = response.content or ""
                # Redact any secrets in final model output
                sanitized_content = self.guardrails.filter_secrets(final_content)
                clean_content, suggestions = self._extract_suggestions(sanitized_content)
                clean_content = self._sanitize_degenerate_post_tool_greeting(
                    clean_content, working_messages, total_tool_calls
                )
                clean_content = self._sanitize_unicode(clean_content)
                assistant_msg.content = clean_content

                result = EngineResult(
                    content=clean_content,
                    messages=working_messages,
                    turn_count=turn,
                    tool_calls_executed=total_tool_calls,
                    completed=True,
                    finish_reason=last_finish_reason,
                    model_used=last_model_used,
                    latency_ms=elapsed_ms,
                    cached_tokens=total_cached_tokens,
                    suggestions=suggestions,
                )

                # Persist new turns before returning so immediate follow-ups see complete history
                if persist_to_memory and session_id and self.episodic_memory is not None and run_messages:
                    new_msgs = list(run_messages)
                    exec_meta = {
                        "tool_calls_count": total_tool_calls,
                        "model_used": last_model_used,
                        "latency_ms": elapsed_ms,
                    }
                    await self._persist_turns_now(
                        session_id,
                        new_msgs,
                        messages_before,
                        execution_meta=exec_meta,
                    )

                # Fire-and-forget: learn implicit user preferences post-turn
                if persist_to_memory and self.preference_learner is not None:
                    latest_user = next((m.content for m in reversed(working_messages) if m.role == "user"), None)
                    if latest_user:
                        self.create_background_task(
                            self._learn_preferences_background(latest_user, sanitized_content),
                            name="learn_preferences",
                        )

                if self.telemetry:
                    self.telemetry.emit_sync(
                        "engine.run_complete",
                        {
                            "session_id": session_id,
                            "turn_count": turn,
                            "tool_calls_executed": total_tool_calls,
                            "latency_ms": round(elapsed_ms, 2),
                            "cached_tokens": total_cached_tokens,
                            "model": last_model_used,
                            "completed": True,
                        },
                    )

                self._maybe_schedule_skill_synthesis(
                    prompt=prompt,
                    run_messages=run_messages,
                    result=result,
                    persist_to_memory=persist_to_memory,
                    preferred_backend=preferred_backend,
                )

                return result

            # 5. Dispatch tools under the configured concurrency policy.
            concurrency_enabled = True
            max_parallel_tools = 8
            try:
                from makima.config import get_settings
                concurrency_cfg = get_settings().tools.concurrency
                concurrency_enabled = bool(concurrency_cfg.enabled)
                max_parallel_tools = max(1, int(concurrency_cfg.max_concurrency))
            except Exception as exc:
                logger.debug("Tool concurrency settings unavailable; using safe defaults: %s", exc)
            parallel_semaphore = asyncio.Semaphore(max_parallel_tools)

            def _is_call_parallel_safe(call_name: str) -> bool:
                if not concurrency_enabled:
                    return False
                # A caller-provided schema list/custom executor does not inherit safety flags
                # from the unrelated global registry.
                if tools is not None:
                    if hasattr(tools, "is_parallel_safe") and callable(tools.is_parallel_safe):
                        try:
                            return bool(tools.is_parallel_safe(call_name))
                        except Exception as exc:
                            logger.debug("Tool parallel-safety lookup failed for %s: %s", call_name, exc)
                    return False
                try:
                    from makima.tools import get_registry
                    reg = get_registry()
                    if reg is not None and hasattr(reg, "is_parallel_safe"):
                        return bool(reg.is_parallel_safe(call_name))
                except Exception:
                    pass
                return False

            # Strict per-turn allowlist: if no schemas were exposed, no tool call is executable.
            active_tool_names: Set[str] = {
                candidate_name
                for schema in (active_tools_for_turn or [])
                if (candidate_name := self._extract_schema_name(schema))
            }

            def _tool_idempotency_key(call: ToolCall) -> Optional[str]:
                if not session_id or not call.id:
                    return None
                return f"{session_id}:{call.id}"

            def _canonical_tool_name(name: str) -> str:
                return name.split(":")[-1] if ":" in name else name

            full_catalog_names: Set[str] = {
                candidate_name
                for schema in (all_tool_catalog_schemas or tool_catalog_schemas or [])
                if (candidate_name := self._extract_schema_name(schema))
            }

            hidden_registered_calls = {
                self._resolve_tool_name_against_allowed(call.name, full_catalog_names) or _canonical_tool_name(call.name)
                for call in response.tool_calls
                if active_tools_for_turn is not None
                and self._resolve_tool_name_against_allowed(call.name, active_tool_names) is None
                and self._resolve_tool_name_against_allowed(call.name, full_catalog_names) is not None
            }
            if hidden_registered_calls:
                pending_tool_schemas_next_turn.update(hidden_registered_calls)
                logger.warning(
                    "Model requested registered tools omitted by semantic retrieval: %s. "
                    "The calls are blocked for this turn; only those tool schemas will be added next turn.",
                    sorted(hidden_registered_calls),
                )

            # Canonicalize tool call names early against active allowed tools so parallel-safety check
            # and downstream execution receive the canonical registered name
            for call in response.tool_calls:
                resolved_active = self._resolve_tool_name_against_allowed(call.name, active_tool_names)
                if resolved_active:
                    call.name = resolved_active

            batches: List[Tuple[bool, List[Tuple[int, ToolCall]]]] = []
            curr_items: List[Tuple[int, ToolCall]] = []
            curr_safe: bool = False

            for idx, call in enumerate(response.tool_calls):
                call_safe = _is_call_parallel_safe(call.name)
                if not curr_items:
                    curr_items = [(idx, call)]
                    curr_safe = call_safe
                elif call_safe and curr_safe:
                    curr_items.append((idx, call))
                else:
                    batches.append((curr_safe, curr_items))
                    curr_items = [(idx, call)]
                    curr_safe = call_safe
            if curr_items:
                batches.append((curr_safe, curr_items))

            ordered_outputs: List[Optional[str]] = [None] * len(response.tool_calls)

            discovery_scope_token = set_discovery_scope(
                all_tool_catalog_schemas or tool_catalog_schemas,
                tool_metadata,
                self.tool_selector,
            )
            def _is_staged_next_turn(tc: ToolCall) -> bool:
                if not hidden_registered_calls:
                    return False
                resolved_full = (
                    self._resolve_tool_name_against_allowed(tc.name, full_catalog_names)
                    or _canonical_tool_name(tc.name)
                )
                return resolved_full in hidden_registered_calls

            try:
                for is_safe, batch in batches:
                    if is_safe and len(batch) > 1:
                        names_log = [c.name for _, c in batch]
                        logger.debug(f"Executing {len(batch)} parallel-safe tool calls concurrently: {names_log}")
                        async def _execute_parallel_limited(tool_call: ToolCall) -> str:
                            async with parallel_semaphore:
                                return await self._execute_tool_call(
                                    tool_call,
                                    effective_executor,
                                    allowed_tool_names=active_tool_names,
                                    structured_result=True,
                                    idempotency_key=_tool_idempotency_key(tool_call),
                                    staged_for_next_turn=_is_staged_next_turn(tool_call),
                                )

                        tasks = [_execute_parallel_limited(c) for _, c in batch]
                        batch_results = await asyncio.gather(*tasks, return_exceptions=True)
                        for (orig_idx, c), res in zip(batch, batch_results):
                            total_tool_calls += 1
                            if isinstance(res, Exception):
                                output_str = f"[TOOL_FAILED: {c.name}] {type(res).__name__}: {str(res)}"
                            else:
                                output_str = str(res)
                            ordered_outputs[orig_idx] = output_str
                    else:
                        for orig_idx, c in batch:
                            total_tool_calls += 1
                            logger.debug(f"Executing tool call sequentially: {c.name} (id={c.id})")
                            tool_output = await self._execute_tool_call(
                                c,
                                effective_executor,
                                allowed_tool_names=active_tool_names,
                                structured_result=True,
                                idempotency_key=_tool_idempotency_key(c),
                                staged_for_next_turn=_is_staged_next_turn(c),
                            )
                            ordered_outputs[orig_idx] = tool_output
            finally:
                reset_discovery_scope(discovery_scope_token)

            newly_discovered = self._collect_discovered_tool_names(response.tool_calls, ordered_outputs)
            if newly_discovered:
                discovered_tool_names.update(newly_discovered)
                logger.info(
                    "discover_tools hydrated %d tool schema(s) for subsequent turns: %s",
                    len(newly_discovered),
                    sorted(newly_discovered),
                )

            # If a primary tool returns a clear operational failure, expose the full
            # enabled catalogue on the next turn so a registered fallback can be selected.
            def _tool_output_signals_failure(output: Optional[str]) -> bool:
                text = output or ""
                if text.startswith(("[TOOL_FAILED:", "[TOOL_NOT_AVAILABLE:", "[TOOL_NOT_FOUND:")):
                    return True
                try:
                    payload = json.loads(text)
                except (TypeError, ValueError):
                    return False
                if not isinstance(payload, dict):
                    return False
                status = str(payload.get("status") or "").strip().lower()
                return (
                    payload.get("success") is False
                    or bool(payload.get("error"))
                    or status in {"error", "failed", "failure"}
                )

            failed_primary_names = {
                (call.name.split(":")[-1] if ":" in call.name else call.name)
                for call, output in zip(response.tool_calls, ordered_outputs)
                if _tool_output_signals_failure(output)
            }
            for failed_name in failed_primary_names:
                # Conditional fallbacks are hidden during normal turns. When their
                # primary fails, expose only the related fallback(s) on the next turn.
                pending_tool_schemas_next_turn.update(
                    str(getattr(tool_object, "name"))
                    for tool_object in tool_metadata.values()
                    if getattr(tool_object, "name", None)
                    and str(getattr(tool_object, "fallback_for", "")) == failed_name
                )

            # Multi-pattern tool invocation loop detection
            try:
                curr_sig = json.dumps(
                    [(c.name, c.arguments or {}) for c in response.tool_calls],
                    sort_keys=True,
                    default=str,
                )
            except Exception:
                curr_sig = str([(c.name, str(c.arguments)) for c in response.tool_calls])

            if curr_sig == last_batch_signature:
                consecutive_identical_batches += 1
            else:
                last_batch_signature = curr_sig
                consecutive_identical_batches = 1

            signature_history.append(curr_sig)

            # Loop detection conditions:
            # 1. 3 identical consecutive batches (A -> A -> A)
            # 2. Same batch signature appearing >= 3 times across the session
            # 3. Oscillating 2-step cycle (A -> B -> A -> B)
            is_loop_detected = False
            loop_reason = ""

            if consecutive_identical_batches >= 3:
                is_loop_detected = True
                loop_reason = f"invoked the exact same tool call(s) {consecutive_identical_batches} times consecutively"
            elif signature_history.count(curr_sig) >= 3:
                is_loop_detected = True
                loop_reason = f"repeated the same tool call combination {signature_history.count(curr_sig)} times"
            elif (
                len(signature_history) >= 4
                and signature_history[-1] == signature_history[-3]
                and signature_history[-2] == signature_history[-4]
            ):
                is_loop_detected = True
                loop_reason = "oscillating between alternating tool calls without making forward progress"

            loop_notice = ""
            if is_loop_detected:
                loop_notice = (
                    f"\n[SYSTEM NOTICE: Loop detected — you are {loop_reason}. "
                    f"Do NOT call any more tools. Synthesize your final answer now using the existing output.]"
                )
                force_synthesis_next_turn = True

            for call, output_str in zip(response.tool_calls, ordered_outputs):
                tool_msg = Message(
                    role="tool",
                    content=(output_str or "") + loop_notice,
                    tool_call_id=call.id,
                    name=call.name,
                )
                working_messages.append(tool_msg)
                run_messages.append(tool_msg)

        # 5b. Final Synthesis Pass on turn limit: give the LLM one tool-free pass to summarize
        # all gathered tool results into a helpful answer rather than discarding work.
        try:
            synthesis_prompt = (
                f"{effective_system_prompt}\n\n"
                "[SYSTEM DIRECTIVE: Maximum tool-execution turns reached. Do NOT call any more tools. "
                "Synthesize a complete, accurate, and comprehensive final response for the user right now based on "
                "all the tool results gathered above. "
                "CRITICAL: Do NOT output a greeting (e.g. 'Hello, kya kaam hai aaj?'). You MUST report "
                "what tools were executed, what was observed or found, and address the user's request directly.]"
            )
            synth_kwargs: Dict[str, Any] = {
                "task": active_task,
                "messages": working_messages,
                "system_prompt": synthesis_prompt,
                "tools": None,
                "tool_choice": "none",
                "force_synthesis": True,
                "enable_thinking": False,
                "temperature": 0.0,
                "max_tokens": effective_max_tokens,
            }
            if preferred_backend:
                synth_kwargs["preferred_backend"] = preferred_backend
            if on_chunk is not None:
                synth_kwargs["on_chunk"] = on_chunk
            synth_resp: ProviderResponse = await self.router.execute_with_fallback(**synth_kwargs)
            if not synth_resp.tool_calls and synth_resp.content and synth_resp.content.strip():
                elapsed_ms = (time.monotonic() - start_time) * 1000.0
                sanitized_content = self.guardrails.filter_secrets(synth_resp.content)
                clean_content, suggestions = self._extract_suggestions(sanitized_content)
                clean_content = self._sanitize_degenerate_post_tool_greeting(
                    clean_content, working_messages, total_tool_calls
                )
                clean_content = self._sanitize_unicode(clean_content)
                synthesis_message = Message(role="assistant", content=clean_content)
                working_messages.append(synthesis_message)
                run_messages.append(synthesis_message)

                if persist_to_memory and session_id and self.episodic_memory is not None and run_messages:
                    new_msgs = list(run_messages)
                    synth_meta = {
                        "tool_calls_count": total_tool_calls,
                        "model_used": synth_resp.model or last_model_used,
                        "latency_ms": elapsed_ms,
                    }
                    await self._persist_turns_now(
                        session_id,
                        new_msgs,
                        messages_before,
                        execution_meta=synth_meta,
                    )

                result = EngineResult(
                    content=clean_content,
                    messages=working_messages,
                    turn_count=turn,
                    tool_calls_executed=total_tool_calls,
                    completed=True,
                    finish_reason=synth_resp.finish_reason or "stop",
                    model_used=synth_resp.model or last_model_used,
                    latency_ms=elapsed_ms,
                    cached_tokens=total_cached_tokens,
                    suggestions=suggestions,
                )
                if self.telemetry:
                    self.telemetry.emit_sync(
                        "engine.run_complete",
                        {
                            "session_id": session_id,
                            "turn_count": turn,
                            "tool_calls_executed": total_tool_calls,
                            "latency_ms": round(elapsed_ms, 2),
                            "cached_tokens": total_cached_tokens,
                            "model": result.model_used,
                            "completed": True,
                        },
                    )
                self._maybe_schedule_skill_synthesis(
                    prompt=prompt,
                    run_messages=run_messages,
                    result=result,
                    persist_to_memory=persist_to_memory,
                    preferred_backend=preferred_backend,
                )
                return result
        except Exception as synth_exc:
            logger.debug(f"Final synthesis pass skipped after max_turns: {synth_exc}")

        # 6. Max turns guard reached without model terminating
        elapsed_ms = (time.monotonic() - start_time) * 1000.0
        # If model failed to synthesize, build grounded summary from executed tools
        observed_summaries = []
        for m in reversed(working_messages):
            if m.role == "tool" and m.content:
                text_snippet = m.content[:160].replace("\n", " ").strip()
                if text_snippet and text_snippet not in observed_summaries:
                    observed_summaries.append(text_snippet)
                if len(observed_summaries) >= 3:
                    break
        if observed_summaries:
            cutoff_message = (
                f"[MAX_TURNS_EXCEEDED] Execution reached turn limit ({limit_turns}) "
                f"after executing {total_tool_calls} tool calls. "
                f"Observed outputs: {' | '.join(reversed(observed_summaries))}"
            )
        else:
            cutoff_message = (
                f"[MAX_TURNS_EXCEEDED] Execution reached turn limit ({limit_turns}) "
                f"after executing {total_tool_calls} tool calls without final completion."
            )
        logger.warning(cutoff_message)

        result = EngineResult(
            content=cutoff_message,
            messages=working_messages,
            turn_count=turn,
            tool_calls_executed=total_tool_calls,
            completed=False,
            finish_reason="max_turns",
            model_used=last_model_used,
            latency_ms=elapsed_ms,
            cached_tokens=total_cached_tokens,
            error=cutoff_message,
        )

        # Persist new turns even on max_turns cutoff so user and tool history survive
        if persist_to_memory and session_id and self.episodic_memory is not None and run_messages:
            new_msgs = list(run_messages)
            cutoff_meta = {
                "tool_calls_count": total_tool_calls,
                "model_used": last_model_used,
                "latency_ms": elapsed_ms,
            }
            await self._persist_turns_now(
                session_id,
                new_msgs,
                messages_before,
                execution_meta=cutoff_meta,
            )

        # Fire-and-forget: learn implicit user preferences post-turn
        if persist_to_memory and self.preference_learner is not None:
            latest_user = next((m.content for m in reversed(working_messages) if m.role == "user"), None)
            if latest_user:
                self.create_background_task(
                    self._learn_preferences_background(latest_user, cutoff_message),
                    name="learn_cutoff_preferences",
                )

        if self.telemetry:
            self.telemetry.emit_sync(
                "engine.run_complete",
                {
                    "session_id": session_id,
                    "turn_count": turn,
                    "tool_calls_executed": total_tool_calls,
                    "latency_ms": round(elapsed_ms, 2),
                    "model": last_model_used,
                    "completed": False,
                    "error": cutoff_message,
                },
            )

        return result
