"""
Makima v2 — On-Demand Dynamic Tool Discovery & Hydration Meta-Tool.
Architectural Pattern: Progressively disclosed vector retrieval + exact directory loading.
Supports both exact tool hydration by name (`names`) from `<available_tool_directory>` and
semantic capability search (`queries`) over the active, policy-permitted tool catalog.
"""

from __future__ import annotations

import contextvars
import logging
from typing import Any, Dict, List, Optional, Tuple

from makima.tools.registry import tool

logger = logging.getLogger("makima.tools.discovery")

# Per-task execution scope set by HermesAgentEngine so discover_tools strictly searches
# the caller's enabled and capability-permitted catalog and reuses its loaded embedder.
_DISCOVERY_SCOPE: contextvars.ContextVar[
    Optional[Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]], Optional[Any]]]
] = contextvars.ContextVar("makima_discovery_scope", default=None)

_DEFAULT_SELECTOR: Optional[Any] = None


def set_discovery_scope(
    schemas: Optional[List[Dict[str, Any]]],
    tool_metadata: Optional[Dict[str, Any]],
    selector: Optional[Any] = None,
) -> contextvars.Token:
    """Bind the active execution catalog and selector to the current async context."""
    return _DISCOVERY_SCOPE.set((list(schemas or []), tool_metadata, selector))


def reset_discovery_scope(token: contextvars.Token) -> None:
    """Restore the prior discovery scope after tool execution completes."""
    _DISCOVERY_SCOPE.reset(token)


def _get_default_selector() -> Any:
    global _DEFAULT_SELECTOR
    if _DEFAULT_SELECTOR is None:
        from makima.tools.selection import ToolSelectionService

        _DEFAULT_SELECTOR = ToolSelectionService.from_settings()
    return _DEFAULT_SELECTOR


def _resolve_catalog_context() -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]], Any]:
    """Return active catalog schemas, metadata, and ToolSelectionService for this call."""
    scope = _DISCOVERY_SCOPE.get()
    if scope is not None:
        catalog_schemas, tool_metadata, scoped_selector = scope
        return catalog_schemas, tool_metadata, scoped_selector or _get_default_selector()

    from makima.tools.registry import get_registry

    reg = get_registry(auto_discover=True)
    return reg.get_all_schemas(), reg._tools, _get_default_selector()


def _index_searchable_schemas(
    catalog_schemas: List[Dict[str, Any]],
) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
    """Build case-insensitive name map and searchable tool list excluding `discover_tools`."""
    from makima.tools.selection import _schema_name

    by_name: Dict[str, Dict[str, Any]] = {}
    searchable: List[Dict[str, Any]] = []
    for schema in catalog_schemas:
        if not isinstance(schema, dict):
            continue
        name = _schema_name(schema)
        if not name:
            continue
        by_name[name.lower()] = schema
        if name != "discover_tools":
            searchable.append(schema)
    return by_name, searchable


def _build_entry(
    schema: Dict[str, Any],
    tool_metadata: Optional[Dict[str, Any]],
    score: Optional[float],
) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Build normalized discovery entry tuple `(tool_name, summary_dict)`."""
    from makima.tools.selection import _function_schema

    fn = _function_schema(schema)
    tool_name = str(fn.get("name") or "")
    if not tool_name or tool_name == "discover_tools":
        return None
    meta = (tool_metadata or {}).get(tool_name)
    domain = str(getattr(meta, "domain", "") or "general")
    desc = str(getattr(meta, "purpose", "") or fn.get("description") or "")
    entry: Dict[str, Any] = {
        "name": tool_name,
        "domain": domain,
        "description": desc[:160] + ("..." if len(desc) > 160 else ""),
    }
    if score is not None:
        entry["score"] = round(score, 4)
    return tool_name, entry


def _is_composable_primitive(schema: Dict[str, Any], tool_metadata: Optional[Dict[str, Any]]) -> bool:
    """Return True when a schema within the active scope exposes composable shell or file primitives."""
    from makima.tools.selection import _function_schema

    fn = _function_schema(schema)
    name = str(fn.get("name") or "")
    if not name:
        return False
    meta = (tool_metadata or {}).get(name)
    domain = str(getattr(meta, "domain", "") or "").lower()
    action = str(getattr(meta, "action", "") or "").lower()
    tags = {str(t).lower() for t in (getattr(meta, "tags", None) or ())}
    if action == "delete" or "delete" in tags:
        return False
    if domain == "terminal":
        return True
    if domain == "filesystem" and action in {"read", "write", "edit", "update", "list", ""}:
        return True
    return bool(tags & {"terminal", "sandbox"}) or ("filesystem" in tags and bool(tags & {"read", "write", "edit", "list"}))


def _record_discovery_match(
    schema: Dict[str, Any],
    tool_metadata: Optional[Dict[str, Any]],
    score: Optional[float],
    seen: set[str],
    discovered_names: List[str],
    discovered_tools: List[Dict[str, Any]],
) -> None:
    """Append a single unique discovery result if valid and not yet recorded."""
    built = _build_entry(schema, tool_metadata, score)
    if built is None or built[0] in seen:
        return
    seen.add(built[0])
    discovered_names.append(built[0])
    discovered_tools.append(built[1])


@tool(
    name="discover_tools",
    description=(
        "Load additional Makima tools on demand into your active toolset. "
        "Supply exact tool names from `<available_tool_directory>` via `names`, "
        "and/or English capability search queries via `queries` (e.g. ['launch chrome browser', 'extract archive']). "
        "Matched tool schemas are injected automatically for immediate execution on the next turn."
    ),
    tags=["meta", "discovery", "tools", "search"],
    domain="system",
    action="search",
    target="tool_registry",
    read_only=True,
    idempotent=True,
    capabilities=[
        "Hydrate exact tool schemas by name from the available tool directory.",
        "Run ranked semantic vector search across enabled tools, plugins, and MCP servers.",
    ],
    examples=[
        "discover_tools(names=['launch_application'])",
        "discover_tools(queries=['launch desktop application chrome', 'open browser url'])",
    ],
)
def discover_tools(
    queries: Optional[List[str]] = None,
    names: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Locate and stage tool schemas from the permitted catalog for next-turn execution.

    Args:
        queries: List of concise English capability search phrases describing needed actions.
        names: Optional list of exact tool names to hydrate directly from `<available_tool_directory>`.

    Returns:
        Dictionary containing matched tool names, concise descriptions, and hydration status.
    """
    clean_queries = [str(q).strip() for q in (queries or []) if str(q).strip()]
    clean_names = [str(n).strip() for n in (names or []) if str(n).strip()]
    if not clean_queries and not clean_names:
        return {
            "success": False,
            "error": "Provide at least one non-empty item in `names` or `queries`.",
        }

    catalog_schemas, tool_metadata, selector = _resolve_catalog_context()
    if not catalog_schemas:
        return {
            "success": False,
            "discovered_tools": [],
            "message": "No selectable tools exist in the current catalog.",
        }

    by_name, searchable = _index_searchable_schemas(catalog_schemas)
    discovered_names: List[str] = []
    discovered_tools: List[Dict[str, Any]] = []
    unmatched_names: List[str] = []
    seen: set[str] = set()

    for requested in clean_names:
        matched = by_name.get(requested.lower())
        if matched is not None:
            _record_discovery_match(matched, tool_metadata, 1.0, seen, discovered_names, discovered_tools)
        else:
            unmatched_names.append(requested)

    query_scores: List[float] = []
    for query in clean_queries + unmatched_names:
        for matched_schema, score in selector.rank_schemas(
            searchable, query, tool_metadata=tool_metadata, top_k=8
        ):
            if query in clean_queries:
                query_scores.append(float(score))
            _record_discovery_match(matched_schema, tool_metadata, score, seen, discovered_names, discovered_tools)

    weak_threshold = float(
        getattr(getattr(selector, "config", None), "high_confidence_similarity", 0.55)
    )
    weak_query_match = bool(clean_queries) and (not query_scores or max(query_scores) < weak_threshold)
    composition_hint: Optional[str] = None
    if weak_query_match:
        primitive_schemas = [s for s in searchable if _is_composable_primitive(s, tool_metadata)]
        if primitive_schemas:
            for matched_schema, score in selector.rank_schemas(
                primitive_schemas, clean_queries[0], tool_metadata=tool_metadata, top_k=max(4, min(8, len(primitive_schemas)))
            ):
                _record_discovery_match(
                    matched_schema, tool_metadata, score, seen, discovered_names, discovered_tools
                )
        composition_hint = (
            "No single dedicated 1:1 tool matched strongly; decompose the goal and compose available "
            "permitted primitives (such as shell execution, filesystem read/write/edit, document, or web tools)."
        )

    if not discovered_names:
        return {
            "success": False,
            "discovered_tools": [],
            "unmatched_names": unmatched_names,
            "message": f"No permitted tools matched names={clean_names} queries={clean_queries}.",
        }

    # Keep discovered results sorted strictly descending by relevance score (exact names=1.0 first).
    if discovered_tools:
        discovered_tools.sort(key=lambda item: float(item.get("score", 0.0)), reverse=True)
        discovered_names = [str(item["name"]) for item in discovered_tools]

    logger.info("discover_tools staged %d tool(s): %s", len(discovered_names), discovered_names)
    payload: Dict[str, Any] = {
        "success": True,
        "discovered_tools": discovered_names,
        "tools": discovered_tools,
        "unmatched_names": unmatched_names,
        "count": len(discovered_names),
        "message": (
            f"Loaded {len(discovered_names)} tool(s): {discovered_names}. "
            "Their full parameter schemas are now staged for the next turn."
        ),
    }
    if composition_hint:
        payload["composition_hint"] = composition_hint
    return payload
