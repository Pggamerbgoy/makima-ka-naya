"""Shared Makima runtime construction and session context helpers."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Sequence, Tuple

from makima.config import MakimaSettings, get_settings
from makima.core.context import (
    POISON_RECOVERY_PLACEHOLDER,
    POISON_RESPONSE_PREFIXES,
    filter_poisoned_history,
)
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


def compile_ui_directives(
    ui_cfg: Optional[Dict[str, Any]],
    user_custom_prompt: Optional[str] = None,
) -> str:
    """Compile non-default UI preferences and custom prompt into dynamic instructions."""
    cfg = ui_cfg if isinstance(ui_cfg, dict) else {}
    parts: List[str] = []

    persona = str(cfg.get("persona") or "").strip()
    if persona and persona.lower() != "neurix ai":
        parts.append(
            f"Persona style: Adopt the user-requested assistant persona ({persona[:300]}) "
            "while preserving core safety, truthfulness, and tool discipline."
        )

    language = str(cfg.get("language") or "auto").strip().lower()
    if language == "en":
        parts.append(
            "Language preference: Respond in clear English (en) unless the user explicitly "
            "requests another language."
        )
    elif language == "hi":
        parts.append(
            "Language preference: Respond in Hindi (हिंदी) unless the user explicitly "
            "requests another language."
        )

    density = str(cfg.get("response_density") or "balanced").strip().lower()
    if density == "compact":
        parts.append(
            "Response density: Keep answers compact, dense, and direct with minimal filler."
        )
    elif density == "detailed":
        parts.append(
            "Response density: Provide detailed, thorough explanations with full context and examples."
        )

    raw_custom = cfg.get("system_prompt") if user_custom_prompt is None else user_custom_prompt
    custom_text = str(raw_custom or "").strip()
    if custom_text:
        parts.append(custom_text)

    return "\n".join(parts)


async def load_session_messages(
    engine: HermesAgentEngine,
    session_id: Optional[str],
    limit: Optional[int] = None,
    max_tokens: Optional[int] = None,
    current_prompt: Optional[str] = None,
    active_task: str = "fast_chat",
    preferred_backend: Optional[str] = None,
    tool_schemas: Optional[List[Dict[str, Any]]] = None,
    system_prompt: Optional[str] = None,
) -> List[Any]:
    """Load model-aware episodic history for a session, flushing pending writes first."""
    if not session_id or engine.episodic_memory is None:
        return []
    try:
        if hasattr(engine, "flush_session_persistence"):
            await engine.flush_session_persistence(session_id, timeout=10.0)
        eff_tokens = max_tokens
        if eff_tokens is None and limit is None and hasattr(engine, "_calculate_history_token_budget"):
            eff_system_prompt = (
                system_prompt
                if system_prompt is not None
                else getattr(engine, "DEFAULT_SYSTEM_PROMPT", "")
            )
            eff_tokens = engine._calculate_history_token_budget(
                system_prompt=eff_system_prompt,
                current_prompt=current_prompt,
                tool_schemas=tool_schemas,
                active_task=active_task,
                preferred_backend=preferred_backend,
            )
        token_counter = getattr(getattr(engine, "compressor", None), "counter", None)
        try:
            return await engine.episodic_memory.get_recent_messages(
                session_id,
                limit=limit,
                max_tokens=eff_tokens,
                token_counter=token_counter,
            )
        except TypeError:
            return await engine.episodic_memory.get_recent_messages(
                session_id,
                limit=limit,
                max_tokens=eff_tokens,
            )
    except Exception as exc:
        logger.debug("Session history unavailable for %s: %s", session_id, exc)
        return []


def _is_poisoned_store_entry(role: str, msg_text: str, meta: Dict[str, Any]) -> bool:
    """Return True when a stored assistant turn represents an error, cancellation, or timeout stub."""
    trimmed = msg_text.lstrip()
    return role == "assistant" and bool(
        meta.get("error")
        or meta.get("cancelled")
        or any(trimmed.startswith(prefix) for prefix in POISON_RESPONSE_PREFIXES)
    )


def _format_store_tool_trace(meta: Dict[str, Any]) -> Optional[str]:
    """Build a compact system telemetry note from persisted tool_trace metadata."""
    tool_trace = meta.get("tool_trace")
    if not isinstance(tool_trace, list) or not tool_trace:
        return None
    trace_str = "; ".join(str(t) for t in tool_trace[:12] if t)
    if not trace_str:
        return None
    return f"[System Telemetry: Prior turn executed {trace_str}]"


def _parse_store_metadata(raw_meta: Any) -> Dict[str, Any]:
    """Normalize SessionStore metadata from a dict or JSON string."""
    if isinstance(raw_meta, dict):
        return raw_meta
    if isinstance(raw_meta, str) and raw_meta.strip():
        try:
            parsed_meta = json.loads(raw_meta)
            return parsed_meta if isinstance(parsed_meta, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _store_item_to_message(
    item: Dict[str, Any],
    allowed_roles: Collection[str],
    strip_empty: bool,
    excluded: Collection[str],
) -> Optional[Tuple[Message, bool]]:
    """Convert one SessionStore dict to (Message, is_poisoned); return None if skipped."""
    if excluded and item.get("id") in excluded:
        return None
    role = item.get("role", "user")
    if role not in allowed_roles:
        return None
    raw_content = str(item.get("content") or "")
    msg_text = raw_content.strip() if strip_empty else raw_content
    meta = _parse_store_metadata(item.get("metadata"))
    if meta.get("superseded") is True:
        return None

    telemetry_note = _format_store_tool_trace(meta) if role == "assistant" else None

    if _is_poisoned_store_entry(role, msg_text, meta):
        recovery_text = (
            f"{telemetry_note}\n\n{POISON_RECOVERY_PLACEHOLDER}"
            if telemetry_note
            else POISON_RECOVERY_PLACEHOLDER
        )
        return Message(role=role, content=recovery_text), True

    if telemetry_note:
        msg_text = f"{msg_text}\n\n{telemetry_note}" if msg_text else telemetry_note
    if strip_empty and not msg_text:
        return None
    return Message(role=role, content=msg_text), False


def rehydrate_session_store_messages(
    raw_messages: Sequence[Dict[str, Any]],
    *,
    allowed_roles: Collection[str] = ("user", "assistant"),
    strip_empty: bool = False,
    exclude_message_ids: Optional[Collection[str]] = None,
) -> List[Message]:
    """Rehydrate SessionStore dictionaries into clean provider Messages, retaining user context and tool traces."""
    excluded = set(exclude_message_ids or ())
    filtered: List[Message] = []
    for item in raw_messages:
        converted = _store_item_to_message(item, allowed_roles, strip_empty, excluded)
        if converted is None:
            continue
        msg, is_poisoned = converted
        if is_poisoned:
            if filtered and not str(filtered[-1].content or "").endswith(POISON_RECOVERY_PLACEHOLDER):
                filtered.append(msg)
            continue
        filtered.append(msg)
    return filtered


def _split_store_turns(messages: Sequence[Message]) -> List[List[Message]]:
    """Group rehydrated SessionStore messages into user-anchored turns."""
    turns: List[List[Message]] = []
    for msg in messages:
        if msg.role == "user" or not turns:
            turns.append([msg])
        else:
            turns[-1].append(msg)
    return turns


def merge_session_store_missing_turns(
    episodic_msgs: Sequence[Message],
    store_msgs: Sequence[Message],
) -> List[Message]:
    """
    Reconcile EpisodicMemory (rich tool traces) with SessionStore (synchronous UI ledger).
    Preserves rich EpisodicMemory turns intact while appending any newer turns present
    in SessionStore when asynchronous episodic writes lagged or failed.
    """
    merged = list(episodic_msgs)
    store_list = list(store_msgs)
    if not store_list:
        return merged
    if not merged:
        return store_list

    last_ep_user_idx = max(
        (idx for idx, m in enumerate(merged) if m.role == "user"),
        default=-1,
    )
    if last_ep_user_idx < 0:
        return merged
    last_ep_user = (merged[last_ep_user_idx].content or "").strip()

    store_turns = _split_store_turns(store_list)
    match_idx: Optional[int] = None
    for idx in range(len(store_turns) - 1, -1, -1):
        head = store_turns[idx][0]
        if head.role == "user" and (head.content or "").strip() == last_ep_user:
            match_idx = idx
            break
    if match_idx is None:
        return merged

    matched_turn = store_turns[match_idx]
    has_ep_assistant_after = any(m.role == "assistant" for m in merged[last_ep_user_idx + 1 :])
    if not has_ep_assistant_after and len(matched_turn) > 1:
        merged.extend(matched_turn[1:])

    for later_turn in store_turns[match_idx + 1 :]:
        merged.extend(later_turn)
    return merged


async def rehydrate_combined_session_history(
    *,
    engine: Optional[HermesAgentEngine],
    session_store: Optional[Any],
    session_id: Optional[str],
    current_prompt: Optional[str] = None,
    active_task: str = "fast_chat",
    preferred_backend: Optional[str] = None,
    tool_schemas: Optional[List[Dict[str, Any]]] = None,
    exclude_message_ids: Optional[Collection[str]] = None,
    strip_empty_store: bool = True,
    system_prompt: Optional[str] = None,
) -> List[Message]:
    """
    Unified history rehydration across EpisodicMemory and SessionStore.
    Flushes in-flight episodic writes, strips poisoned failure stubs, and merges any
    newer SessionStore turns so fast follow-ups or storage hiccups never lose turns.
    """
    if not session_id:
        return []

    episodic_msgs: Optional[List[Message]] = None
    if engine is not None and getattr(engine, "episodic_memory", None) is not None:
        try:
            loaded = await load_session_messages(
                engine=engine,
                session_id=session_id,
                current_prompt=current_prompt,
                active_task=active_task,
                preferred_backend=preferred_backend,
                tool_schemas=tool_schemas,
                system_prompt=system_prompt,
            )
            episodic_msgs = filter_poisoned_history(loaded)
        except Exception as exc:
            logger.debug("Episodic history load skipped for %s: %s", session_id, exc)

    store_msgs: List[Message] = []
    if session_store is not None:
        stored = session_store.get_session(session_id)
        if stored:
            store_msgs = rehydrate_session_store_messages(
                stored.get("messages", []),
                allowed_roles=("user", "assistant"),
                strip_empty=strip_empty_store,
                exclude_message_ids=exclude_message_ids,
            )

    if episodic_msgs is not None:
        return merge_session_store_missing_turns(episodic_msgs, store_msgs)
    return store_msgs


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
