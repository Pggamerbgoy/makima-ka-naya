"""Shared Makima runtime construction and session context helpers."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Sequence

from makima.config import MakimaSettings, get_settings
from makima.core.engine import HermesAgentEngine
from makima.memory import EpisodicMemory, StateMemory, VectorSearchEngine
from makima.memory.core_store import CoreMemoryStore
from makima.memory.hybrid_retriever import HybridMemoryRetriever
from makima.memory.sleep_consolidator import SleepTimeConsolidator
from makima.plugins import PluginManager
from makima.provider.adapters.base import Message
from makima.skills.loader import SkillsLoader
from makima.tools.registry import ToolRegistry, get_registry
from makima.tools.memory import register_runtime_memory_tools

logger = logging.getLogger("makima.runtime")

POISON_RESPONSE_PREFIXES: tuple[str, ...] = (
    "Makima could not complete this task.",
    "Task cancelled.",
    "[MAX_TURNS_EXCEEDED]",
)


def build_engine(
    settings: Optional[MakimaSettings] = None,
    registry: Optional[ToolRegistry] = None,
) -> HermesAgentEngine:
    """Build one fully-wired engine for all local and gateway entry points."""
    cfg = settings or get_settings()
    cfg.ensure_directories()

    episodic = EpisodicMemory(
        db_path=cfg.sqlite_db_path,
        fts_enabled=cfg.memory.fts_enabled,
    )
    state = StateMemory(data_dir=cfg.data_dir_path)
    core_store = CoreMemoryStore(
        db_path=cfg.state_dir_path / "core_memory.db",
        markdown_dir=cfg.data_dir_path,
    )
    vector = None
    if cfg.memory.vector_search.enabled:
        vector = VectorSearchEngine(
            model_name=cfg.memory.vector_search.embedding_model,
        )
    skills = SkillsLoader(skills_dir=cfg.skills_dir_path)

    active_registry = registry or get_registry(auto_discover=True)
    retriever = HybridMemoryRetriever(core_store, episodic, vector)
    register_runtime_memory_tools(active_registry, core_store, retriever, vector)
    consolidator = SleepTimeConsolidator(
        core_store=core_store,
        episodic=episodic,
        vector_engine=vector,
        router=None,
        min_new_turns=cfg.memory.consolidation_min_user_turns,
    )

    # Keep the registry argument available for callers that need to control the
    # exposed tool set; the engine itself only needs the memory/skills services.
    engine = HermesAgentEngine(
        episodic_memory=episodic,
        vector_search=vector,
        state_memory=state,
        core_store=core_store,
        memory_retriever=retriever,
        sleep_consolidator=consolidator,
        skills_loader=skills,
        enable_implicit_learning=False,
        memory_idle_seconds=cfg.memory.consolidation_idle_seconds,
    )
    consolidator.router = engine.router
    engine.memory_tool_registry = active_registry
    return engine


async def load_session_messages(
    engine: HermesAgentEngine,
    session_id: Optional[str],
    limit: Optional[int] = None,
    max_tokens: Optional[int] = None,
    current_prompt: Optional[str] = None,
) -> List[Any]:
    """Load model-aware episodic history for a session, bounded by dynamic token budget."""
    if not session_id or engine.episodic_memory is None:
        return []
    try:
        eff_tokens = max_tokens
        if eff_tokens is None and limit is None and hasattr(engine, "_calculate_history_token_budget"):
            eff_tokens = engine._calculate_history_token_budget(
                system_prompt=getattr(engine, "DEFAULT_SYSTEM_PROMPT", ""),
                current_prompt=current_prompt,
            )
        return await engine.episodic_memory.get_recent_messages(
            session_id,
            limit=limit,
            max_tokens=eff_tokens,
        )
    except Exception as exc:
        logger.debug("Session history unavailable for %s: %s", session_id, exc)
        return []


def filter_poisoned_history(messages: Sequence[Message]) -> List[Message]:
    """Drop failed/cancelled assistant replies and their immediately preceding user prompt."""
    filtered: List[Message] = []
    for msg in messages:
        if msg.role == "assistant" and any(
            str(msg.content or "").startswith(prefix) for prefix in POISON_RESPONSE_PREFIXES
        ):
            if filtered and filtered[-1].role == "user":
                filtered.pop()
            continue
        filtered.append(msg)
    return filtered


def _is_poisoned_store_entry(role: str, msg_text: str, meta: Dict[str, Any]) -> bool:
    """Return True when a stored assistant turn represents an error, cancellation, or timeout stub."""
    return role == "assistant" and bool(
        meta.get("error")
        or meta.get("cancelled")
        or any(msg_text.startswith(prefix) for prefix in POISON_RESPONSE_PREFIXES)
    )


def _format_store_tool_trace(meta: Dict[str, Any]) -> Optional[Message]:
    """Build a compact system telemetry reminder from persisted tool_trace metadata."""
    tool_trace = meta.get("tool_trace")
    if not isinstance(tool_trace, list) or not tool_trace:
        return None
    trace_str = "; ".join(str(t) for t in tool_trace[:8] if t)
    if not trace_str:
        return None
    return Message(role="system", content=f"[System Telemetry: Prior turn executed {trace_str}]")


def rehydrate_session_store_messages(
    raw_messages: Sequence[Dict[str, Any]],
    *,
    allowed_roles: Collection[str] = ("user", "assistant"),
    strip_empty: bool = False,
) -> List[Message]:
    """Rehydrate SessionStore dictionaries into clean provider Messages, excluding poisoned turns."""
    filtered: List[Message] = []
    for item in raw_messages:
        role = item.get("role", "user")
        if role not in allowed_roles:
            continue
        raw_content = str(item.get("content") or "")
        msg_text = raw_content.strip() if strip_empty else raw_content
        if strip_empty and not msg_text:
            continue
        raw_meta = item.get("metadata")
        meta: Dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        if _is_poisoned_store_entry(role, msg_text, meta):
            if filtered and filtered[-1].role == "user":
                filtered.pop()
            continue
        filtered.append(Message(role=role, content=msg_text))
        if role == "assistant":
            telemetry_msg = _format_store_tool_trace(meta)
            if telemetry_msg is not None:
                filtered.append(telemetry_msg)
    return filtered


def _resolve_plugins_dir(settings: Optional[MakimaSettings] = None) -> Path:
    """Resolve plugins directory dynamically, honoring test/env overrides before global settings."""
    explicit_dir = os.getenv("MAKIMA_PLUGINS_DIR", "").strip()
    if explicit_dir:
        return Path(explicit_dir).expanduser()
    if settings is not None:
        return settings.data_dir_path / "plugins"
    state_dir = os.getenv("MAKIMA_STATE_DIR", "").strip()
    if state_dir:
        return Path(state_dir).expanduser() / "plugins"
    data_dir = os.getenv("MAKIMA_APP__DATA_DIR", "").strip()
    if data_dir:
        return Path(data_dir).expanduser() / "plugins"
    return get_settings().data_dir_path / "plugins"


def build_registry() -> ToolRegistry:
    """Return the shared discovered registry used by production entry points."""
    registry = get_registry(auto_discover=True)
    PluginManager(_resolve_plugins_dir()).load_local(registry)
    return registry


def build_plugin_manager(settings: Optional[MakimaSettings] = None) -> PluginManager:
    return PluginManager(_resolve_plugins_dir(settings))
