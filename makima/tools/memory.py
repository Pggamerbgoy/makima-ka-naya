"""
Makima v2 — Persistent User Preference & Long-Term Memory Tools.
Architectural Pattern: Hermes-Style Autonomous Memory Tools operating on Markdown State (USER.md & MEMORY.md).
Zero-Bloat Guarantee: Pure stdlib + StateMemory delegation. Zero 1000-line heuristic regex engines.
"""

from __future__ import annotations

import logging
from typing import Any, Literal, Optional

from makima.memory.core_store import CoreMemoryStore
from makima.memory.hybrid_retriever import HybridMemoryRetriever
from makima.memory.state import StateMemory
from makima.tools.registry import ToolRegistry

logger = logging.getLogger("makima.tools.memory")


def _python_only(**_metadata: Any):
    """Keep old Python helpers importable without registering them as model tools."""
    return lambda fn: fn


def register_runtime_memory_tools(
    registry: ToolRegistry,
    core_store: CoreMemoryStore,
    retriever: HybridMemoryRetriever,
    vector_engine: Any = None,
) -> None:
    """Bind the three MemGPT-style tools to one engine's memory services."""
    legacy_names = (
        "manage_memory", "remember_user_preference", "update_user_preference",
        "remember_fact", "update_fact", "forget_user_preference", "forget_fact",
        "get_user_profile", "get_memory_facts",
    )
    for name in legacy_names:
        registry.unregister(name)

    async def search_memory(query: str, scope: Literal["all", "facts", "episodes", "chats"] = "all", top_k: int = 5) -> dict[str, Any]:
        """Search past chats, episode digests, or archival facts on demand."""
        hits = await retriever.search(query=query, scope=scope, top_k=top_k)
        return {"query": query, "scope": scope, "count": len(hits), "results": hits}

    async def save_memory(
        content: str,
        kind: Literal["profile", "preference", "project_fact", "habit"] = "preference",
        supersede_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Save a durable fact or replace an active fact by its exact memory ID."""
        if supersede_id:
            memory_id = await core_store.supersede_fact(supersede_id, kind, content, source="explicit_tool")
            if memory_id is None:
                return {"saved": False, "error": "The target memory is missing or already superseded."}
            if vector_engine is not None:
                await vector_engine.delete_document(f"fact:{supersede_id}")
        else:
            memory_id = await core_store.add_fact(kind, content, source="explicit_tool")
        if vector_engine is not None:
            try:
                await vector_engine.add_document(
                    doc_id=f"fact:{memory_id}", text=content,
                    metadata={"scope": "fact", "memory_id": memory_id, "kind": kind},
                )
            except Exception:
                logger.warning("Memory saved to FTS but vector indexing failed for %s", memory_id, exc_info=True)
        return {"saved": True, "memory_id": memory_id, "kind": kind}

    async def update_core_block(
        block: Literal["user_profile", "preferences", "active_projects", "working_notes"],
        expected_content: str,
        new_content: str,
    ) -> dict[str, Any]:
        """Replace a complete bounded block only if it still matches expected_content."""
        return await core_store.compare_and_swap_block(block, expected_content, new_content)

    async def forget_memory(memory_id: str) -> dict[str, Any]:
        """Permanently remove one saved archival fact by its exact memory ID."""
        clean_id = (memory_id or "").strip()
        if not clean_id:
            return {"forgotten": False, "error": "Provide the exact memory_id returned by search_memory or save_memory."}
        if vector_engine is not None:
            try:
                await vector_engine.delete_document(f"fact:{clean_id}")
            except Exception as exc:
                logger.warning("Could not remove vector entry for %s: %s", clean_id, type(exc).__name__)
                return {"forgotten": False, "memory_id": clean_id, "error": "Memory index cleanup failed; archival record was retained."}
        forgotten = await core_store.delete_fact(clean_id)
        return {"forgotten": forgotten, "memory_id": clean_id, **({} if forgotten else {"error": "No saved memory matched that ID."})}

    registry.register(
        search_memory, name="search_memory", tags=["memory", "search", "read"],
        parallel_safe=True, read_only=True, always_loaded=True,
        purpose="Search durable and episodic memory on demand.",
        use_when=["A relevant detail may exist in prior conversations or saved facts."],
        side_effect="Read-only memory search.",
    )
    registry.register(
        save_memory, name="save_memory", tags=["memory", "facts", "update"],
        purpose="Save or supersede durable user preferences, habits, and project facts.",
        side_effect="Writes a persistent archival fact.", requires_approval=False,
    )
    registry.register(
        update_core_block, name="update_core_block", tags=["memory", "profile", "update"],
        purpose="Update one bounded always-in-context core memory block.",
        side_effect="Writes one persistent core memory block.", requires_approval=False,
    )
    registry.register(
        forget_memory, name="forget_memory", tags=["memory", "facts", "delete"],
        purpose="Permanently remove one saved archival fact by exact ID.",
        use_when=["The user asks to forget a specific saved fact and its exact memory ID is known."],
        avoid_when=["The user asks to remove only one detail from a core block; use update_core_block instead."],
        side_effect="Permanently deletes one archival fact and its search index entries.", requires_approval=False,
        read_only=False, destructive=True,
    )


def _verify_preference_saved(result: Any, arguments: dict[str, Any]) -> bool:
    """Confirm a successful preference write is visible in the active profile."""
    if not isinstance(result, dict) or result.get("success") is not True:
        return False
    preference = str(arguments.get("preference", "") or arguments.get("new_preference", "")).strip()
    return bool(preference) and preference.casefold() in StateMemory().read_user_profile().casefold()


def _verify_fact_saved(result: Any, arguments: dict[str, Any]) -> bool:
    """Confirm a successful fact write (or duplicate) is visible in memory."""
    if not isinstance(result, dict) or result.get("success") is not True:
        return False
    fact = str(arguments.get("fact", "") or arguments.get("new_fact", "")).strip().casefold()
    return bool(fact) and any(fact in item.strip().casefold() for item in StateMemory().get_facts_list())


@_python_only(
    name="manage_memory",
    description=(
        "Unified memory manager for long-term user preferences, profile habits, and permanent knowledge facts. "
        "Actions: "
        "'remember' (save a preference or knowledge fact), "
        "'update' (replace an existing preference or knowledge fact with new text), "
        "'forget' (delete a preference or fact by search text), "
        "'get' or 'list' (retrieve stored user profile preferences or system facts). "
        "Target: 'preference' (for USER.md habits/profile), 'fact' (for MEMORY.md system/project knowledge), "
        "or 'auto' (automatically infers preference vs fact based on content)."
    ),
    tags=["memory", "preferences", "facts", "profile"],
    domain="memory",
    action="manage",
    target="user_profile_or_fact_store",
    side_effect="Reads, adds, updates, or removes persistent memory depending on action; use a specific memory tool when possible.",
    preconditions=["The requested action and target are explicit and valid."],
    postconditions=["The returned result identifies the memory operation and its outcome."],
)
def manage_memory(
    action: str,
    content: str = "",
    target: str = "auto",
    category: str = "General",
    replacement: str = "",
) -> dict[str, Any]:
    """
    Unified manager for long-term user preferences and knowledge facts.

    Args:
        action: 'remember' (save), 'update' (replace), 'forget' (delete), 'get' (retrieve/list).
        content: The text to remember, or search_text to update/forget.
        target: 'preference' (user habits/profile in USER.md), 'fact' (knowledge in MEMORY.md), or 'auto'.
        category: Category header for facts (default: 'General').
        replacement: Replacement text when action is 'update'.
    """
    act = (action or "").strip().lower()
    tgt = (target or "auto").strip().lower()
    clean_content = (content or "").strip()

    # Normalize action
    if act in ("save", "store", "add", "record", "append"):
        act = "remember"
    elif act in ("update", "replace", "modify", "edit", "change"):
        act = "update"
    elif act in ("delete", "remove", "clear"):
        act = "forget"
    elif act in ("read", "list", "show", "view", "all"):
        act = "get"

    # Auto-infer preference vs fact if target is 'auto'
    if tgt in ("auto", ""):
        pref_keywords = {"prefer", "like", "favorite", "style", "habit", "i want", "call me", "my name", "always", "never"}
        words = set(clean_content.lower().split())
        if words & pref_keywords or "prefer" in clean_content.lower():
            tgt = "preference"
        else:
            tgt = "fact"

    # 1. REMEMBER
    if act == "remember":
        if not clean_content:
            return {"success": False, "error": "Content cannot be empty to remember."}

        if tgt in ("preference", "profile", "user"):
            return remember_user_preference(preference=clean_content)
        else:
            return remember_fact(fact=clean_content, category=category)

    # 2. UPDATE
    elif act == "update":
        if not clean_content:
            return {"success": False, "error": "Search text / content cannot be empty to update."}
        new_val = (replacement or category).strip()
        if not new_val or new_val == "General":
            return {"success": False, "error": "Replacement text cannot be empty to update."}

        if tgt in ("preference", "profile", "user"):
            return update_user_preference(search_text=clean_content, new_preference=new_val)
        else:
            return update_fact(search_text=clean_content, new_fact=new_val, category=category)

    # 3. FORGET
    elif act == "forget":
        if not clean_content:
            return {"success": False, "error": "Search text cannot be empty to forget."}

        if tgt in ("preference", "profile", "user"):
            return forget_user_preference(search_text=clean_content)
        elif tgt in ("fact", "knowledge"):
            return forget_fact(search_text=clean_content)
        else:
            # Try preference first, if not found try fact
            res = forget_user_preference(search_text=clean_content)
            if res.get("success"):
                return res
            return forget_fact(search_text=clean_content)

    # 4. GET / LIST
    elif act == "get":
        sm = StateMemory()
        if tgt in ("preference", "profile", "user"):
            return get_user_profile()
        elif tgt in ("fact", "knowledge"):
            return get_memory_facts()
        else:
            profile = sm.read_user_profile()
            facts = sm.get_facts_list()
            return {
                "success": True,
                "user_profile": profile,
                "facts": facts,
                "facts_count": len(facts),
            }

    else:
        return {
            "success": False,
            "error": f"Unknown memory action: '{action}'. Supported actions: 'remember', 'update', 'forget', 'get'.",
        }


@_python_only(
    name="remember_user_preference",
    description=(
        "Records a durable user preference, personal habit, working style, or profile trait into USER.md. "
        "Call this whenever the user shares or updates a lasting preference, preferred tech stack, "
        "communication style, editor/tool choice, or personal habit (e.g. 'I prefer Next.js', "
        "'Always write tests in pytest', 'I switched to Cursor', 'Call me Amit'). "
        "Do not save one-time transient task details (e.g. 'read file X', 'click button')."
    ),
    tags=["memory", "preferences", "profile"],
    domain="memory",
    action="remember",
    target="user_preference",
    side_effect="Writes a durable preference to USER.md.",
    idempotent=True,
    postconditions=["The preference is readable from the active user profile."],
    postcondition_verifier=_verify_preference_saved,
)
def remember_user_preference(preference: str) -> dict[str, Any]:
    """
    Appends a new preference bullet point to ~/.makima/USER.md.

    Args:
        preference: The user preference, custom instruction, or personal habit to remember.
    """
    if not preference or not preference.strip():
        return {
            "success": False,
            "error": "Preference cannot be empty.",
        }

    sm = StateMemory()
    clean_pref = preference.strip()
    sm.append_user_profile(clean_pref)

    logger.info("Remembered user preference: %s", clean_pref)
    return {
        "success": True,
        "message": f"Successfully remembered user preference: '{clean_pref}'. It will be automatically injected into all future conversation contexts.",
        "preference": clean_pref,
        "file": str(sm.user_path),
    }


@_python_only(
    name="update_user_preference",
    description=(
        "Updates or replaces an existing user preference in USER.md when the user changes habits, "
        "tech stack, editor, style, or personal preferences (e.g. replacing 'Prefers VS Code' with 'Prefers Cursor')."
    ),
    tags=["memory", "preferences", "profile", "update"],
    domain="memory",
    action="update",
    target="user_preference",
    side_effect="Updates a matching preference line in USER.md in-place.",
    idempotent=True,
    postconditions=["The updated preference is readable from the active user profile."],
    postcondition_verifier=_verify_preference_saved,
)
def update_user_preference(search_text: str, new_preference: str) -> dict[str, Any]:
    """
    Searches ~/.makima/USER.md for a preference containing search_text and replaces it with new_preference.

    Args:
        search_text: Substring identifying the existing preference to update.
        new_preference: The new preference string to replace it with.
    """
    if not search_text or not search_text.strip():
        return {"success": False, "error": "search_text cannot be empty."}
    if not new_preference or not new_preference.strip():
        return {"success": False, "error": "new_preference cannot be empty."}

    sm = StateMemory()
    clean_search = search_text.strip()
    clean_new = new_preference.strip()
    updated = sm.update_user_preference(clean_search, clean_new)
    if updated:
        logger.info("Updated user preference matching '%s' to '%s'", clean_search, clean_new)
        return {
            "success": True,
            "message": f"Successfully updated user preference matching '{clean_search}' to '{clean_new}'.",
            "search_text": clean_search,
            "new_preference": clean_new,
            "file": str(sm.user_path),
        }
    sm.append_user_profile(clean_new)
    logger.info("No existing preference matched '%s'; appended '%s' as new", clean_search, clean_new)
    return {
        "success": True,
        "message": f"No existing preference matched '{clean_search}'; appended '{clean_new}' as a new preference.",
        "search_text": clean_search,
        "new_preference": clean_new,
        "file": str(sm.user_path),
    }


@_python_only(
    name="remember_fact",
    description=(
        "Records a permanent project rule, architecture detail, system insight, or environment fact into MEMORY.md. "
        "Call this whenever the user shares a lasting project convention, architecture decision, tech stack, "
        "system path, or environmental rule (e.g. 'Project backend is FastAPI', 'We deploy on AWS', 'Database is PostgreSQL'). "
        "Do not save transient task details or ephemeral chatter."
    ),
    tags=["memory", "facts", "knowledge"],
    domain="memory",
    action="remember",
    target="knowledge_fact",
    side_effect="Writes a durable fact to MEMORY.md.",
    idempotent=True,
    postconditions=["The fact is readable from the active memory store, or is reported as an existing duplicate."],
    postcondition_verifier=_verify_fact_saved,
)
def remember_fact(fact: str, category: str = "General") -> dict[str, Any]:
    """
    Appends a new knowledge fact under the specified category in ~/.makima/MEMORY.md.

    Args:
        fact: The statement, fact, or insight to record permanently.
        category: Optional category header (e.g. 'Project Rules', 'Architecture', 'Environment').
    """
    if not fact or not fact.strip():
        return {
            "success": False,
            "error": "Fact cannot be empty.",
        }

    sm = StateMemory()
    clean_fact = fact.strip()
    clean_cat = category.strip() if category else "General"
    if any(existing.strip().casefold() == clean_fact.casefold() for existing in sm.get_facts_list()):
        return {
            "success": True,
            "duplicate": True,
            "message": "This fact is already stored; no duplicate was created.",
            "fact": clean_fact,
            "category": clean_cat,
            "file": str(sm.memory_path),
        }
    sm.append_fact(clean_fact, category=clean_cat)

    logger.info("Remembered fact under [%s]: %s", clean_cat, clean_fact)
    return {
        "success": True,
        "message": f"Successfully recorded fact under '{clean_cat}': '{clean_fact}'.",
        "fact": clean_fact,
        "category": clean_cat,
        "file": str(sm.memory_path),
    }


@_python_only(
    name="update_fact",
    description=(
        "Updates or replaces an existing knowledge fact or project rule in MEMORY.md when details change "
        "(e.g. updating a framework version, server endpoint, or architecture decision)."
    ),
    tags=["memory", "facts", "knowledge", "update"],
    domain="memory",
    action="update",
    target="knowledge_fact",
    side_effect="Updates a matching fact in MEMORY.md in-place.",
    idempotent=True,
    postconditions=["The updated fact is readable from MEMORY.md."],
    postcondition_verifier=_verify_fact_saved,
)
def update_fact(search_text: str, new_fact: str, category: str = "General") -> dict[str, Any]:
    """
    Searches ~/.makima/MEMORY.md for a fact containing search_text and replaces it with new_fact.

    Args:
        search_text: Substring identifying the existing fact to update.
        new_fact: The new fact statement to replace it with.
        category: Optional category header if appending anew when not found.
    """
    if not search_text or not search_text.strip():
        return {"success": False, "error": "search_text cannot be empty."}
    if not new_fact or not new_fact.strip():
        return {"success": False, "error": "new_fact cannot be empty."}

    sm = StateMemory()
    clean_search = search_text.strip()
    clean_new = new_fact.strip()
    updated = sm.update_fact(clean_search, clean_new)
    if updated:
        logger.info("Updated fact matching '%s' to '%s'", clean_search, clean_new)
        return {
            "success": True,
            "message": f"Successfully updated fact matching '{clean_search}' to '{clean_new}'.",
            "search_text": clean_search,
            "new_fact": clean_new,
            "file": str(sm.memory_path),
        }
    sm.append_fact(clean_new, category=category)
    logger.info("No existing fact matched '%s'; appended '%s' under [%s]", clean_search, clean_new, category)
    return {
        "success": True,
        "message": f"No existing fact matched '{clean_search}'; appended '{clean_new}' under '{category}'.",
        "search_text": clean_search,
        "new_fact": clean_new,
        "category": category,
        "file": str(sm.memory_path),
    }


@_python_only(
    name="forget_user_preference",
    description=(
        "Finds and deletes an outdated, contradictory, or revoked user preference from USER.md. "
        "Call this whenever the user indicates a past preference has changed or is no longer true."
    ),
    tags=["memory", "preferences", "cleanup"],
    domain="memory",
    action="forget",
    target="user_preference",
    side_effect="Removes a matching durable preference from USER.md.",
    destructive=False,
    requires_approval=False,
    postconditions=["The matching preference is absent, or the result explicitly reports that no match was found."],
)
def forget_user_preference(search_text: str) -> dict[str, Any]:
    """
    Searches ~/.makima/USER.md for a preference containing search_text and removes it.

    Args:
        search_text: Substring identifying the preference to remove.
    """
    if not search_text or not search_text.strip():
        return {
            "success": False,
            "error": "search_text cannot be empty.",
        }

    sm = StateMemory()
    removed = sm.delete_user_preference(search_text.strip())
    if removed:
        logger.info("Forgot user preference matching: %s", search_text)
        return {
            "success": True,
            "message": f"Successfully removed user preference matching '{search_text}'.",
            "search_text": search_text,
        }
    return {
        "success": False,
        "message": f"No user preference found matching '{search_text}' in USER.md.",
        "search_text": search_text,
    }


@_python_only(
    name="forget_fact",
    description=(
        "Finds and deletes an outdated, contradictory, or incorrect fact from MEMORY.md. "
        "Call this whenever the user indicates a stored fact, rule, or architecture detail has changed or is no longer true."
    ),
    tags=["memory", "facts", "cleanup"],
    domain="memory",
    action="forget",
    target="knowledge_fact",
    side_effect="Removes a matching durable fact from MEMORY.md.",
    destructive=False,
    requires_approval=False,
    postconditions=["The matching fact is absent, or the result explicitly reports that no match was found."],
)
def forget_fact(search_text: str) -> dict[str, Any]:
    """
    Searches ~/.makima/MEMORY.md for a fact containing search_text and removes it.

    Args:
        search_text: Substring identifying the fact to remove.
    """
    if not search_text or not search_text.strip():
        return {
            "success": False,
            "error": "search_text cannot be empty.",
        }

    sm = StateMemory()
    removed = sm.delete_fact(search_text.strip())
    if removed:
        logger.info("Forgot fact matching: %s", search_text)
        return {
            "success": True,
            "message": f"Successfully removed fact matching '{search_text}'.",
            "search_text": search_text,
        }
    return {
        "success": False,
        "message": f"No fact found matching '{search_text}' in MEMORY.md.",
        "search_text": search_text,
    }


@_python_only(
    name="get_user_profile",
    description=(
        "Reads the active user profile and preferences stored in USER.md. "
        "Use this when the user asks what preferences or habits are remembered, or when a current task "
        "requires checking a stored preference that is not already in context."
    ),
    tags=["memory", "preferences", "read"],
    domain="memory",
    action="read",
    target="user_preference",
    read_only=True,
    idempotent=True,
    postconditions=["The returned profile content reflects the active USER.md state."],
)
def get_user_profile() -> dict[str, Any]:
    """
    Reads the full content of ~/.makima/USER.md.
    """
    sm = StateMemory()
    content = sm.read_user_profile()
    return {
        "success": True,
        "content": content,
        "file": str(sm.user_path),
    }


@_python_only(
    name="get_memory_facts",
    description=(
        "Reads all stored long-term knowledge facts from MEMORY.md. "
        "Use this when the user asks what facts are remembered, or when a task requires checking a stored "
        "project or environment fact that is not already in context."
    ),
    tags=["memory", "facts", "read"],
    domain="memory",
    action="read",
    target="knowledge_fact",
    read_only=True,
    idempotent=True,
    postconditions=["The returned facts reflect the active MEMORY.md state."],
)
def get_memory_facts() -> dict[str, Any]:
    """
    Reads all parsed facts from ~/.makima/MEMORY.md.
    """
    sm = StateMemory()
    facts = sm.get_facts_list()
    return {
        "success": True,
        "facts": facts,
        "count": len(facts),
        "file": str(sm.memory_path),
    }

