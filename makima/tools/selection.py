"""Shared semantic tool selection and execution policy.

Tool availability is derived from the live registry and tool descriptions, not
from request-specific keyword maps. The LLM remains responsible for choosing an
actual action from the candidate schemas it receives.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import math
import threading
import time
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from makima.core.guardrails import DangerousCommandError, Guardrails
from makima.tools.contracts import normalize_tool_result, validate_output_schema

logger = logging.getLogger(__name__)


DESTRUCTIVE_TOOLS: frozenset[str] = frozenset({
    "execute_command",
    "run_command",
    "delete_file",
    "remove_file",
    "write_file",
    "edit_file",
    "terminate_process",
    "kill_process",
    "terminate_application",
    "free_port",
    "git_push",
    "send_email",
    "send_whatsapp_message",
    "send_telegram_message",
    "send_discord_message",
    "shutdown_pc",
    "restart_pc",
    "cronjob_manage",
    "uninstall_plugin",
})

DANGEROUS_ARG_PATTERNS: Tuple[str, ...] = (
    "rm -rf",
    "rm -r ",
    "del /",
    "rmdir /s",
    "format ",
    "mkfs",
    "shutdown",
    "restart-computer",
    "stop-computer",
    "taskkill",
    "drop table",
    "drop database",
    "truncate ",
    "remove-item",
    "reg delete",
)

_CRONJOB_READ_ONLY_ACTIONS: frozenset[str] = frozenset({
    "list",
    "status",
    "show",
    "all",
    "jobs",
    "history",
    "logs",
    "log",
})

_NON_CACHEABLE_ERROR_PREFIXES: Tuple[str, ...] = (
    "[TOOL_FAILED:",
    "[TOOL_DISABLED:",
    "[TOOL_NOT_AVAILABLE:",
    "[TOOL_NOT_FOUND:",
    "[TOOL_DENIED:",
    "[TOOL_APPROVAL_DENIED:",
    "[TOOL_PERMISSION_DENIED:",
    "[GUARDRAIL_BLOCKED:",
    "[IDEMPOTENCY_CONFLICT:",
)


def classify_tool_risk(
    tool_name: str,
    arguments: Optional[Dict[str, Any]] = None,
    tool_obj: Optional[Any] = None,
) -> Dict[str, Any]:
    """Classify a tool call's risk level and whether interactive HITL approval is required."""
    normalized = (tool_name or "").strip().lower()
    short_name = normalized.split(":")[-1] if ":" in normalized else normalized

    mcp_ann = getattr(tool_obj, "mcp_annotations", None) if tool_obj is not None else None
    if not isinstance(mcp_ann, dict):
        mcp_ann = {}

    read_only = bool(getattr(tool_obj, "read_only", False)) if tool_obj is not None else False
    if "readOnlyHint" in mcp_ann:
        read_only = read_only or bool(mcp_ann["readOnlyHint"])

    destructive_flag = bool(getattr(tool_obj, "destructive", False)) if tool_obj is not None else False
    if "destructiveHint" in mcp_ann:
        destructive_flag = destructive_flag or bool(mcp_ann["destructiveHint"])

    explicit_req_approval = getattr(tool_obj, "requires_approval", None) if tool_obj is not None else None
    idempotent = getattr(tool_obj, "idempotent", None) if tool_obj is not None else None
    if idempotent is None and "idempotentHint" in mcp_ann:
        idempotent = bool(mcp_ann["idempotentHint"])

    open_world = getattr(tool_obj, "open_world", None) if tool_obj is not None else None
    if open_world is None and "openWorldHint" in mcp_ann:
        open_world = bool(mcp_ann["openWorldHint"])

    matched_pattern: Optional[str] = None
    if arguments:
        try:
            serialized = json.dumps(arguments, default=str).lower()
        except Exception:
            serialized = str(arguments).lower()
        for pattern in DANGEROUS_ARG_PATTERNS:
            if pattern in serialized:
                matched_pattern = pattern
                break

    in_destructive_catalog = short_name in DESTRUCTIVE_TOOLS
    if short_name == "cronjob_manage" and arguments is not None:
        action = str(arguments.get("action") or "").strip().lower()
        if action in _CRONJOB_READ_ONLY_ACTIONS:
            in_destructive_catalog = False
            read_only = True

    reason = ""
    if matched_pattern:
        requires_approval = True
        destructive = True
        risk_level = "high"
        reason = f"Dangerous argument pattern detected: '{matched_pattern.strip()}'"
    elif explicit_req_approval is not None:
        requires_approval = bool(explicit_req_approval)
        destructive = destructive_flag or in_destructive_catalog
        if requires_approval:
            risk_level = "high" if destructive else "medium"
            reason = "Tool requires explicit approval via metadata"
        else:
            risk_level = "low"
            reason = "Tool explicitly exempt from approval via metadata"
    elif destructive_flag:
        requires_approval = True
        destructive = True
        risk_level = "high"
        reason = "Tool is marked destructive"
    elif in_destructive_catalog:
        requires_approval = True
        destructive = True
        risk_level = "high"
        reason = f"Tool '{short_name}' performs side-effecting OS, filesystem, or external actions"
    elif read_only:
        requires_approval = False
        destructive = False
        risk_level = "low"
        reason = "Read-only tool"
    else:
        requires_approval = False
        destructive = False
        risk_level = "medium" if open_world else "low"
        reason = "Open-world non-destructive tool" if open_world else "Standard non-destructive tool"

    return {
        "tool_name": tool_name,
        "risk_level": risk_level,
        "requires_approval": requires_approval,
        "destructive": destructive,
        "read_only": read_only,
        "idempotent": idempotent,
        "open_world": open_world,
        "reason": reason,
    }


def _tool_accepts_param(tool_obj: Optional[Any], param_name: str) -> bool:
    """Return True if the target Tool explicitly accepts param_name."""
    if tool_obj is None:
        return False
    if bool(getattr(tool_obj, "has_kwargs", False)):
        return False
    args_model = getattr(tool_obj, "args_model", None)
    if args_model is not None and hasattr(args_model, "model_fields"):
        if param_name in args_model.model_fields:
            return True
    schema = getattr(tool_obj, "parameters_schema", None)
    if isinstance(schema, dict):
        props = schema.get("properties")
        if isinstance(props, dict) and param_name in props:
            return True
    fn = getattr(tool_obj, "fn", None)
    if callable(fn):
        try:
            sig = inspect.signature(fn)
            if param_name in sig.parameters:
                return True
        except (TypeError, ValueError):
            pass
    return False


def _tool_accepts_kwargs(tool_obj: Optional[Any]) -> bool:
    """Return True when the tool callable accepts arbitrary **kwargs."""
    if tool_obj is None:
        return False
    if bool(getattr(tool_obj, "has_kwargs", False)):
        return True
    fn = getattr(tool_obj, "fn", None)
    if callable(fn):
        try:
            sig = inspect.signature(fn)
            return any(
                param.kind == inspect.Parameter.VAR_KEYWORD
                for param in sig.parameters.values()
            )
        except (TypeError, ValueError):
            return False
    return False




def _function_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
    fn = schema.get("function")
    return fn if isinstance(fn, dict) else schema


def _schema_name(schema: Dict[str, Any]) -> str:
    return str(_function_schema(schema).get("name") or "")


def _schema_signature(schema: Dict[str, Any]) -> str:
    fn = _function_schema(schema)
    payload = {
        "name": str(fn.get("name") or ""),
        "description": str(fn.get("description") or ""),
        "parameters": fn.get("parameters") or {},
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _join_meta_items(items: Any) -> str:
    return "; ".join(str(v).strip() for v in (items or ()) if str(v).strip())


def _schema_text(
    schema: Dict[str, Any],
    tool_metadata: Optional[Dict[str, Any]] = None,
    synthetic_intents: Optional[Sequence[str]] = None,
) -> str:
    fn = _function_schema(schema)
    name = str(fn.get("name") or "")
    description = str(fn.get("description") or "")
    parameters = fn.get("parameters") or {}
    meta = (tool_metadata or {}).get(name)

    def _m(attr: str) -> Any:
        return getattr(meta, attr, None) if meta is not None else None

    purpose = str(_m("purpose") or "").strip()
    impl_doc = getattr(getattr(meta, "fn", None), "__doc__", None) if meta is not None else None
    ordered_fields = [
        ("Tool name", name),
        ("Purpose", purpose or description[:240]),
        ("Use when", _join_meta_items(_m("use_when"))),
        ("Capabilities", _join_meta_items(_m("capabilities"))),
        ("Tags", _join_meta_items(_m("tags"))),
        ("Examples", _join_meta_items(_m("examples"))),
        ("Side effects", str(_m("side_effect") or "").strip()),
        ("Tool description", description[:900]),
        ("Argument schema", json.dumps(parameters, ensure_ascii=False, sort_keys=True)[:700] if parameters else ""),
        ("Implementation documentation", str(impl_doc).strip()[:500] if impl_doc else ""),
        ("Do not use when", _join_meta_items(_m("avoid_when"))),
        ("Common user intents", _join_meta_items(synthetic_intents)),
    ]
    return "\n".join(f"{label}: {val}" for label, val in ordered_fields if val)


def _chunk_text(text: str, *, width: int = 420, stride: int = 380, max_chars: int = 1260) -> List[str]:
    """Slice long prose into overlapping <=128-token windows without external tokenizer overhead."""
    clean = (text or "").strip()[:max_chars]
    if not clean:
        return []
    return [clean[i : i + width].strip() for i in range(0, len(clean), stride) if clean[i : i + width].strip()]


def _build_schema_card(name: str, readable: str, meta: Any) -> Optional[str]:
    def _m(attr: str) -> Any:
        return getattr(meta, attr, None) if meta is not None else None

    fields = (
        ("Tool", f"{readable} ({name})" if name else ""),
        ("Purpose", str(_m("purpose") or "").strip()),
        ("Use when", _join_meta_items(_m("use_when"))),
        ("Tags", _join_meta_items(_m("tags"))),
    )
    card = "\n".join(f"{label}: {val}" for label, val in fields if val)[:440]
    return card or (name or None)


def _collect_capability_chunks(readable: str, meta: Any) -> List[str]:
    """Chunk capability and example strings cleanly within embedding token limits."""
    caps = _join_meta_items(getattr(meta, "capabilities", None))
    examples = _join_meta_items(getattr(meta, "examples", None))
    if not caps and not examples:
        return []
    parts = [p for p in (readable, f"Capabilities: {caps}" if caps else "", f"Examples: {examples}" if examples else "") if p]
    return _chunk_text("\n".join(parts), width=420, stride=380, max_chars=1200)


def _schema_core_views(
    schema: Dict[str, Any],
    tool_metadata: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Build core <=128-token schema views (excluding synthetic examples) for embedding & clean BM25 indexing."""
    fn = _function_schema(schema)
    name = str(fn.get("name") or "")
    readable = name.replace("_", " ").strip()
    meta = (tool_metadata or {}).get(name)
    views: List[str] = []

    card = _build_schema_card(name, readable, meta)
    if card:
        views.append(card)
    views.extend(_collect_capability_chunks(readable, meta))

    desc_head = str(fn.get("description") or "").split("Do not use when:")[0].strip()
    for chunk in _chunk_text(desc_head, width=420, stride=380, max_chars=1260):
        views.append(f"{readable}: {chunk}" if readable else chunk)

    props = (fn.get("parameters") or {}).get("properties")
    if isinstance(props, dict) and props:
        prefix = f"{readable} parameters:" if readable else "Parameters:"
        views.append(f"{prefix} {', '.join(props.keys())}"[:380])
    return views


def _schema_views(
    schema: Dict[str, Any],
    tool_metadata: Optional[Dict[str, Any]] = None,
    synthetic_intents: Optional[Sequence[str]] = None,
) -> List[str]:
    """Build compact <=128-token embedding views per tool plus isolated synthetic user-intent views."""
    views = _schema_core_views(schema, tool_metadata)
    views.extend(cleaned for cleaned in (str(p).strip() for p in (synthetic_intents or ())[:10]) if cleaned)
    return views or [_schema_text(schema, tool_metadata, synthetic_intents)]


def _strip_context_prefix(text: str) -> str:
    """Remove internal engine wrapper headers without regular expressions."""
    stripped = (text or "").strip()
    lowered = stripped.lower()
    for prefix in ("current user request:", "recent user context:"):
        if lowered.startswith(prefix):
            return stripped[len(prefix) :].strip()
    return stripped


def _split_clause_boundaries(text: str) -> List[str]:
    """Split compound requests on punctuation or space-delimited conjunctions without regex."""
    normalized = text
    for sep in (";", "|", ", ", " + ", " -> ", " — "):
        normalized = normalized.replace(sep, "\n")

    conjunctions_2 = {("and", "then"), ("after", "that")}
    conjunctions_1 = {"and", "then", "also", "aur", "phir"}
    clauses: List[str] = []
    for chunk in normalized.splitlines():
        words = chunk.split()
        current: List[str] = []
        idx = 0
        while idx < len(words):
            low = words[idx].lower()
            if idx + 1 < len(words) and (low, words[idx + 1].lower()) in conjunctions_2:
                if current:
                    clauses.append(" ".join(current))
                    current = []
                idx += 2
                continue
            if low in conjunctions_1:
                if current:
                    clauses.append(" ".join(current))
                    current = []
                idx += 1
                continue
            current.append(words[idx])
            idx += 1
        if current:
            clauses.append(" ".join(current))
    return [c.strip() for c in clauses if len(c.strip()) > 3]


def _tokenize_retrieval_terms(text: str) -> List[str]:
    """Tokenize alphanumeric terms plus safe >=4-char prefixes/English stems for BM25 without regex."""
    tokens: List[str] = []
    buf: List[str] = []
    for ch in (text or "").lower():
        if ch.isascii() and ch.isalnum():
            buf.append(ch)
        elif buf:
            tokens.append("".join(buf))
            buf.clear()
    if buf:
        tokens.append("".join(buf))

    out: List[str] = []
    for tok in tokens:
        if len(tok) < 2:
            continue
        out.append(tok)
        if len(tok) >= 4:
            out.append("p:" + tok[:4])
        if len(tok) >= 5:
            for suffix in ("ing", "ed", "es", "s"):
                if tok.endswith(suffix) and len(tok) - len(suffix) >= 4:
                    out.append(tok[: -len(suffix)])
                    break
    return out


class _CatalogBM25Index:
    """Lightweight BM25 lexical index derived dynamically from registered schema views."""

    def __init__(self, per_tool_views: Sequence[Sequence[str]]) -> None:
        self.docs: List[Counter[str]] = [Counter(_tokenize_retrieval_terms(" ".join(views))) for views in per_tool_views]
        self.n_docs = len(self.docs)
        df: Counter[str] = Counter()
        total_len = 0
        for doc in self.docs:
            total_len += sum(doc.values())
            for term in doc:
                df[term] += 1
        self.df = df
        self.avgdl = total_len / max(1, self.n_docs)

    def score(self, query: str) -> List[float]:
        q_terms = _tokenize_retrieval_terms(query)
        if not q_terms or self.n_docs == 0:
            return [0.0] * self.n_docs
        scores: List[float] = []
        for doc in self.docs:
            dl = sum(doc.values()) or 1
            total = 0.0
            for term in q_terms:
                tf = doc.get(term, 0)
                if not tf:
                    continue
                weight = 0.5 if term.startswith("p:") else 1.0
                idf = math.log(1.0 + (self.n_docs - self.df[term] + 0.5) / (self.df[term] + 0.5))
                total += weight * idf * (tf * 2.2) / (tf + 1.2 * (0.25 + 0.75 * dl / self.avgdl))
            scores.append(total)
        return scores


def build_compact_tool_directory(
    schemas: Sequence[Dict[str, Any]],
    tool_metadata: Optional[Dict[str, Any]] = None,
) -> str:
    """Auto-generate a compact domain-grouped tool directory from live schemas."""
    grouped: Dict[str, List[str]] = {}
    for schema in schemas:
        if not isinstance(schema, dict):
            continue
        name = _schema_name(schema)
        if not name:
            continue
        meta = (tool_metadata or {}).get(name)
        domain = str(getattr(meta, "domain", "") or "general").strip().lower() or "general"
        grouped.setdefault(domain, []).append(name)

    lines = []
    for domain in sorted(grouped):
        unique_names = sorted(set(grouped[domain]))
        lines.append(f"- {domain}: {', '.join(unique_names)}")
    return "\n".join(lines)


def _is_live_pareto_router(router: Any) -> bool:
    """Return True only when router is a real, unmocked ParetoRouter with available providers."""
    if router is None or type(router).__name__ != "ParetoRouter":
        return False
    if hasattr(router, "_mock_return_value"):
        return False
    exec_fn = getattr(router, "execute_with_fallback", None)
    if getattr(exec_fn, "__qualname__", "") != "ParetoRouter.execute_with_fallback":
        return False
    providers = getattr(router, "_providers", None)
    return isinstance(providers, dict) and any(
        bool(getattr(p, "is_available", False)) for p in providers.values()
    )


class ToolSelectionService:
    """Retrieves a high-recall semantic candidate set for the LLM.

    Combines disk-cached synthetic intent enrichment, multi-intent decomposition
    with isolated per-intent quotas, and strictly ranked lookup for on-demand
    tool discovery. Zero hardcoded domain baselines.
    """

    def __init__(
        self,
        config: Any = None,
        *,
        embedding_factory: Optional[Callable[[str], Any]] = None,
        intent_index_path: Optional[Path] = None,
        vector_cache_path: Optional[Path] = None,
    ) -> None:
        self.config = config or self._load_config()
        self.embedding_factory = embedding_factory
        self._explicit_intent_index_path = intent_index_path
        self._explicit_vector_cache_path = vector_cache_path
        self._embedder: Any = None
        self._lock = threading.RLock()
        self._catalog_signature: Optional[str] = None
        self._catalog_vectors: List[List[float]] = []
        self._catalog_texts: List[str] = []
        self._view_vectors: "OrderedDict[str, List[float]]" = OrderedDict()
        self._vector_cache_loaded: bool = False
        self._bm25_signature: Optional[str] = None
        self._bm25_index: Optional[_CatalogBM25Index] = None
        self._intent_cache: Optional[Dict[str, Dict[str, Any]]] = None
        self._synthetic_index_lock: Optional[asyncio.Lock] = None
        self._synthetic_index_attempted_sig: Optional[str] = None

    @staticmethod
    def _load_config() -> Any:
        from makima.config import ToolSelectionConfig, get_settings

        try:
            return get_settings().tools.selection
        except Exception as exc:
            logger.warning("Could not load tool-selection settings; using the configured model defaults: %s", exc)
            return ToolSelectionConfig()

    @classmethod
    def from_settings(cls) -> "ToolSelectionService":
        return cls()

    def _resolve_intent_index_path(self) -> Optional[Path]:
        if self._explicit_intent_index_path is not None:
            return Path(self._explicit_intent_index_path)
        # Keep mock-embedder unit tests completely isolated from global disk state.
        if self.embedding_factory is not None:
            return None
        try:
            from makima.config import get_settings

            return Path(get_settings().memory.state_dir).expanduser() / "tool_intent_index.json"
        except Exception:
            return Path.home() / ".makima" / "state" / "tool_intent_index.json"

    def _load_intent_cache(self) -> Dict[str, Dict[str, Any]]:
        if self._intent_cache is not None:
            return self._intent_cache
        path = self._resolve_intent_index_path()
        loaded: Dict[str, Dict[str, Any]] = {}
        if path is not None and path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    loaded = {
                        str(k): v
                        for k, v in raw.items()
                        if isinstance(v, dict) and isinstance(v.get("intents"), list)
                    }
            except Exception as exc:
                logger.debug("Ignoring unreadable tool intent cache at %s: %s", path, exc)
        self._intent_cache = loaded
        return self._intent_cache

    def _save_intent_cache(self, cache: Dict[str, Dict[str, Any]]) -> None:
        self._intent_cache = cache
        path = self._resolve_intent_index_path()
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = path.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp_path.replace(path)
            # Invalidate vector cache so next selection embeds the enriched text.
            self._catalog_signature = None
        except Exception as exc:
            logger.debug("Failed to persist tool intent cache at %s: %s", path, exc)

    def _synthetic_intents_map(self, schemas: Sequence[Dict[str, Any]]) -> Dict[str, List[str]]:
        if not bool(getattr(self.config, "synthetic_index_enabled", True)):
            return {}
        cache = self._load_intent_cache()
        if not cache:
            return {}
        resolved: Dict[str, List[str]] = {}
        for schema in schemas:
            name = _schema_name(schema)
            entry = cache.get(name)
            if entry and entry.get("signature") == _schema_signature(schema):
                phrases = [str(p).strip() for p in entry.get("intents", []) if str(p).strip()]
                if phrases:
                    resolved[name] = phrases
        return resolved

    def _collect_uncached_tools(
        self,
        schemas: Sequence[Dict[str, Any]],
        cache: Dict[str, Dict[str, Any]],
        tool_metadata: Optional[Dict[str, Any]],
    ) -> List[Tuple[str, str, str]]:
        """Return `(name, signature, purpose)` tuples missing or stale in `cache`."""
        pending: List[Tuple[str, str, str]] = []
        for schema in schemas:
            if not isinstance(schema, dict):
                continue
            name = _schema_name(schema)
            if not name:
                continue
            sig = _schema_signature(schema)
            entry = cache.get(name)
            if entry and entry.get("signature") == sig and entry.get("intents"):
                continue
            fn = _function_schema(schema)
            meta = (tool_metadata or {}).get(name)
            purpose = str(getattr(meta, "purpose", "") or fn.get("description") or "")[:220]
            pending.append((name, sig, purpose))
        return pending

    @staticmethod
    async def _request_synthetic_intents_batch(
        chunk: List[Tuple[str, str, str]],
        router: Any,
        *,
        preferred_backend: Optional[str] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """Query the fast router to generate natural intent phrases for a batch of tools."""
        from makima.provider.adapters.base import Message

        tools_brief = "\n".join(f"- {name}: {purpose}" for name, _, purpose in chunk)
        prompt = (
            "Generate 6-8 short natural user-intent phrases covering BOTH English and casual Hinglish "
            "(for example using verbs like kholo/open, band karo/close, padho/read, likho/save, chalao/run) "
            "for each tool below. Return ONLY valid JSON mapping tool name -> array of phrases.\n\n"
            f"Tools:\n{tools_brief}"
        )
        resp = await asyncio.wait_for(
            router.execute_with_fallback(
                task="fast_chat",
                messages=[Message(role="user", content=prompt)],
                system_prompt="Output strictly valid JSON object mapping each tool name to a list of 5-8 short search phrases.",
                temperature=0.0,
                max_tokens=900,
                preferred_backend=preferred_backend,
            ),
            timeout=8.0,
        )
        text = (resp.content or "").strip()
        if "{" not in text or "}" not in text:
            return {}
        parsed = json.loads(text[text.find("{") : text.rfind("}") + 1])
        if not isinstance(parsed, dict):
            return {}
        updates: Dict[str, Dict[str, Any]] = {}
        for name, sig, _ in chunk:
            phrases = parsed.get(name)
            if isinstance(phrases, list):
                clean = [str(p).strip() for p in phrases if str(p).strip()][:10]
                if clean:
                    updates[name] = {"signature": sig, "intents": clean}
        return updates

    async def ensure_synthetic_index(
        self,
        schemas: Sequence[Dict[str, Any]],
        router: Any,
        tool_metadata: Optional[Dict[str, Any]] = None,
        *,
        batch_size: int = 15,
        preferred_backend: Optional[str] = None,
    ) -> int:
        """Generate and disk-cache natural user-intent phrases once per changed tool signature."""
        enabled = bool(getattr(self.config, "synthetic_index_enabled", True))
        if not (schemas and enabled and _is_live_pareto_router(router) and self._resolve_intent_index_path()):
            return 0

        if self._synthetic_index_lock is None:
            self._synthetic_index_lock = asyncio.Lock()
        async with self._synthetic_index_lock:
            with self._lock:
                cache = dict(self._load_intent_cache())
            pending = self._collect_uncached_tools(schemas, cache, tool_metadata)
            if not pending:
                return 0

            catalog_sig = hashlib.sha256("|".join(f"{n}:{s}" for n, s, _ in pending).encode("utf-8")).hexdigest()
            if catalog_sig == self._synthetic_index_attempted_sig:
                return 0
            self._synthetic_index_attempted_sig = catalog_sig

            added = 0
            step = max(1, batch_size)
            for start in range(0, len(pending), step):
                try:
                    updates = await self._request_synthetic_intents_batch(
                        pending[start : start + step],
                        router,
                        preferred_backend=preferred_backend,
                    )
                except Exception as exc:
                    logger.debug("Synthetic intent indexing batch skipped: %s", exc)
                    break
                cache.update(updates)
                added += len(updates)

            if added > 0:
                with self._lock:
                    self._save_intent_cache(cache)
                logger.info("Cached synthetic user-intent phrases for %d tools.", added)
            return added

    def _get_embedder(self) -> Any:
        if self._embedder is None:
            if self.embedding_factory is not None:
                self._embedder = self.embedding_factory(str(self.config.embedding_model))
            else:
                from fastembed import TextEmbedding

                self._embedder = TextEmbedding(model_name=str(self.config.embedding_model))
        return self._embedder

    @staticmethod
    def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
        if not left or not right or len(left) != len(right):
            return -1.0
        dot = sum(float(a) * float(b) for a, b in zip(left, right))
        left_norm = math.sqrt(sum(float(value) * float(value) for value in left))
        right_norm = math.sqrt(sum(float(value) * float(value) for value in right))
        if left_norm == 0.0 or right_norm == 0.0:
            return -1.0
        return dot / (left_norm * right_norm)

    @staticmethod
    def _vector_list(values: Iterable[Any]) -> List[List[float]]:
        return [[float(component) for component in vector] for vector in values]

    def _resolve_vector_cache_paths(self) -> Optional[Tuple[Path, Path]]:
        if self._explicit_vector_cache_path is not None:
            npz_path = Path(self._explicit_vector_cache_path)
            return npz_path, npz_path.with_suffix(".json")
        # Keep mock-embedder unit tests completely isolated from global disk state.
        if self.embedding_factory is not None:
            return None
        intent_path = self._resolve_intent_index_path()
        base_dir = intent_path.parent if intent_path is not None else (Path.home() / ".makima" / "state")
        return base_dir / "tool_view_vectors.npz", base_dir / "tool_view_vectors.json"

    def _populate_view_vectors_from_archive(self, meta: Any, matrix: Any) -> None:
        """Validate persisted vector metadata and hydrate up to 2048 LRU view vectors."""
        if not isinstance(meta, dict) or meta.get("model") != str(self.config.embedding_model):
            return
        keys = meta.get("keys")
        if not isinstance(keys, list) or not keys or getattr(matrix, "ndim", 0) != 2 or len(matrix) != len(keys):
            return
        for key, row in zip(keys[-2048:], matrix[-2048:]):
            if isinstance(key, str) and key:
                self._view_vectors[key] = [float(x) for x in row.tolist()]

    def _load_vector_cache_once(self) -> None:
        if self._vector_cache_loaded:
            return
        self._vector_cache_loaded = True
        paths = self._resolve_vector_cache_paths()
        if paths is None:
            return
        npz_path, meta_path = paths
        if not npz_path.is_file() or not meta_path.is_file():
            return
        try:
            import numpy as np

            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            with np.load(npz_path, allow_pickle=False) as archive:
                self._populate_view_vectors_from_archive(meta, archive["vectors"])
        except Exception as exc:
            logger.debug("Ignoring unreadable tool view vector cache at %s: %s", npz_path, exc)

    def _save_vector_cache(self) -> None:
        paths = self._resolve_vector_cache_paths()
        if paths is None or not self._view_vectors:
            return
        npz_path, meta_path = paths
        try:
            import numpy as np

            npz_path.parent.mkdir(parents=True, exist_ok=True)
            entries = list(self._view_vectors.items())[-2048:]
            keys = [k for k, _ in entries]
            matrix = np.asarray([vec for _, vec in entries], dtype=np.float32)

            tmp_npz = npz_path.with_name(f"{npz_path.stem}.tmp{npz_path.suffix}")
            with open(tmp_npz, "wb") as handle:
                np.savez(handle, vectors=matrix)
            tmp_npz.replace(npz_path)

            tmp_meta = meta_path.with_suffix(".json.tmp")
            tmp_meta.write_text(
                json.dumps({"model": str(self.config.embedding_model), "keys": keys}, ensure_ascii=False),
                encoding="utf-8",
            )
            tmp_meta.replace(meta_path)
        except Exception as exc:
            logger.debug("Failed to persist tool view vector cache at %s: %s", npz_path, exc)

    def _get_catalog_vectors(self, texts: List[str]) -> List[List[float]]:
        signature = hashlib.sha256(
            json.dumps(texts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        if signature == self._catalog_signature:
            return self._catalog_vectors

        self._load_vector_cache_once()
        missing = list(dict.fromkeys(text for text in texts if text not in self._view_vectors))
        if missing:
            new_vectors = self._vector_list(self._get_embedder().embed(missing))
            for key, vec in zip(missing, new_vectors):
                self._view_vectors[key] = vec
                self._view_vectors.move_to_end(key)
            while len(self._view_vectors) > 2048:
                self._view_vectors.popitem(last=False)
            self._save_vector_cache()

        vectors = [self._view_vectors[text] for text in texts]
        self._catalog_texts = list(texts)
        self._catalog_vectors = vectors
        self._catalog_signature = signature
        return self._catalog_vectors

    @staticmethod
    def decompose_intents_heuristic(query: str) -> List[str]:
        """Split a multi-step English or Hinglish request on explicit clause boundaries."""
        clean = (query or "").strip()
        if not clean:
            return []
        # Extract the latest user turn line if tool selection telemetry lines precede it.
        user_lines = [
            line.strip()
            for line in clean.splitlines()
            if line.strip()
            and not line.strip().startswith(("Recent tool activity:", "Recent observed result"))
        ]
        target_text = _strip_context_prefix(user_lines[-1] if user_lines else clean)
        lines = clean.splitlines()
        anchor_text = (
            "\n".join([_strip_context_prefix(lines[0]), *lines[1:]]).strip()
            if lines
            else clean
        ) or clean
        sub_intents = _split_clause_boundaries(target_text)
        if len(sub_intents) <= 1:
            return [anchor_text]
        # Keep the full query as primary anchor plus each atomic clause.
        deduped = [anchor_text]
        seen = {anchor_text.lower()}
        for sub in sub_intents:
            key = sub.lower()
            if key not in seen:
                seen.add(key)
                deduped.append(sub)
        return deduped[:6]

    async def decompose_query_intents(
        self,
        query: str,
        *,
        router: Optional[Any] = None,
        preferred_backend: Optional[str] = None,
    ) -> List[str]:
        """Decompose compound/Hinglish requests into atomic capability intents before Turn-1 vector search."""
        heuristic = self.decompose_intents_heuristic(query)
        clean = (query or "").strip()
        if (
            not clean
            or not bool(getattr(self.config, "llm_intent_decomposition", True))
            or not _is_live_pareto_router(router)
            or len(clean.split()) < 3
        ):
            return heuristic

        try:
            from makima.provider.adapters.base import Message

            prompt = (
                "Split this user request into 1 to 4 concise atomic English action/capability search queries "
                "(e.g. 'launch chrome browser', 'read inbox emails'). Preserve every distinct action/app requested. "
                "Return ONLY a JSON array of strings.\n\n"
                f"Request: {clean}"
            )
            resp = await asyncio.wait_for(
                router.execute_with_fallback(
                    task="fast_chat",
                    messages=[Message(role="user", content=prompt)],
                    system_prompt="Output ONLY a JSON array of 1-4 concise English capability strings.",
                    temperature=0.0,
                    max_tokens=150,
                    preferred_backend=preferred_backend,
                ),
                timeout=3.0,
            )
            content = (resp.content or "").strip()
            if "[" in content and "]" in content:
                parsed = json.loads(content[content.find("[") : content.rfind("]") + 1])
                if isinstance(parsed, list):
                    llm_intents = [str(item).strip() for item in parsed if len(str(item).strip()) > 2][:4]
                    if llm_intents:
                        return llm_intents
        except Exception as exc:
            logger.debug("Pre-retrieval LLM intent decomposition skipped (%s); using heuristic split.", exc)

        return heuristic

    def _get_catalog_bm25(
        self,
        per_tool_views: Sequence[Sequence[str]],
        flat_texts: Sequence[str],
    ) -> _CatalogBM25Index:
        signature = hashlib.sha256(
            json.dumps(list(flat_texts), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        if self._bm25_index is None or signature != self._bm25_signature:
            self._bm25_index = _CatalogBM25Index(per_tool_views)
            self._bm25_signature = signature
        return self._bm25_index

    def _build_per_tool_views(
        self,
        schemas: Sequence[Dict[str, Any]],
        tool_metadata: Optional[Dict[str, Any]],
    ) -> List[List[str]]:
        intent_map = self._synthetic_intents_map(schemas)
        if self.embedding_factory is not None:
            return [
                [_schema_text(schema, tool_metadata, intent_map.get(_schema_name(schema)))]
                for schema in schemas
            ]
        return [
            _schema_views(schema, tool_metadata, intent_map.get(_schema_name(schema)))
            for schema in schemas
        ]

    def _warmup_sync(
        self,
        schemas: Sequence[Dict[str, Any]],
        tool_metadata: Optional[Dict[str, Any]],
    ) -> int:
        with self._lock:
            per_tool_views = self._build_per_tool_views(schemas, tool_metadata)
            flat_texts = [text for views in per_tool_views for text in views]
            self._get_embedder()
            self._get_catalog_vectors(flat_texts)
            if self.embedding_factory is None:
                core_views = [_schema_core_views(schema, tool_metadata) for schema in schemas]
                core_flat = [text for views in core_views for text in views]
                self._get_catalog_bm25(core_views, core_flat)
            return len(flat_texts)

    async def warmup(
        self,
        schemas: Optional[List[Dict[str, Any]]],
        tool_metadata: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Pre-warm embedder, persisted view vectors, and BM25 index off the critical path."""
        if not schemas or self.embedding_factory is not None:
            return 0
        enabled = bool(getattr(self.config, "enabled", True))
        maximum_candidates = max(1, int(getattr(self.config, "max_candidates", 32)))
        if not enabled or len(schemas) <= maximum_candidates:
            return 0
        return await asyncio.to_thread(self._warmup_sync, list(schemas), tool_metadata)

    def _score_schemas(
        self,
        schemas: List[Dict[str, Any]],
        intents: List[str],
        tool_metadata: Optional[Dict[str, Any]],
        *,
        use_lexical_hybrid: Optional[bool] = None,
    ) -> Tuple[List[List[float]], List[float]]:
        """Compute per-intent fused cosine+BM25 scores and max score per schema."""
        per_tool_views = self._build_per_tool_views(schemas, tool_metadata)

        flat_texts: List[str] = []
        tool_spans: List[Tuple[int, int]] = []
        for views in per_tool_views:
            start = len(flat_texts)
            flat_texts.extend(views)
            tool_spans.append((start, len(flat_texts)))

        embedder = self._get_embedder()
        catalog_vectors = self._get_catalog_vectors(flat_texts)
        query_vectors = self._vector_list(
            embedder.embed([f"User request and current task context: {intent}" for intent in intents])
        )
        per_intent_scores: List[List[float]] = [
            [
                max(self._cosine(q_vec, catalog_vectors[v_idx]) for v_idx in range(start, end))
                for start, end in tool_spans
            ]
            for q_vec in query_vectors
        ]
        hybrid_active = (self.embedding_factory is None) if use_lexical_hybrid is None else bool(use_lexical_hybrid)
        if hybrid_active and intents:
            core_views = [
                _schema_core_views(schema, tool_metadata)
                for schema in schemas
            ]
            core_flat = [text for views in core_views for text in views]
            bm25 = self._get_catalog_bm25(core_views, core_flat)
            clean_intents = [_strip_context_prefix(text) for text in intents]
            per_intent_scores = [
                [
                    dense + (0.30 * (lex / (lex + 4.0)) if lex > 0.0 else 0.0)
                    for dense, lex in zip(dense_row, bm25.score(intent_text))
                ]
                for intent_text, dense_row in zip(clean_intents, per_intent_scores)
            ]
        max_scores = [
            max(intent_scores[idx] for intent_scores in per_intent_scores)
            for idx in range(len(schemas))
        ]
        return per_intent_scores, max_scores

    def rank_schemas(
        self,
        schemas: List[Dict[str, Any]],
        query: str,
        tool_metadata: Optional[Dict[str, Any]] = None,
        *,
        top_k: int = 5,
    ) -> List[Tuple[Dict[str, Any], float]]:
        """Return the top_k matching schemas sorted strictly descending by similarity."""
        if not schemas or not query.strip():
            return []
        with self._lock:
            _, scores = self._score_schemas(
                schemas,
                [query.strip()],
                tool_metadata,
                use_lexical_hybrid=False,
            )
            ranked_indices = sorted(range(len(schemas)), key=lambda index: scores[index], reverse=True)
            return [(schemas[idx], float(scores[idx])) for idx in ranked_indices[: max(1, top_k)]]

    def _compute_target_count(self, top_score: float, *, intent_count: int = 1) -> int:
        """Compute bounded shortlist size from similarity confidence tier and multi-intent breadth."""
        minimum_candidates = max(1, int(getattr(self.config, "minimum_candidates", 20)))
        maximum_candidates = max(minimum_candidates, int(getattr(self.config, "max_candidates", 32)))
        high_candidates = max(1, min(maximum_candidates, int(getattr(self.config, "high_confidence_candidates", 16))))
        medium_candidates = max(high_candidates, min(maximum_candidates, int(getattr(self.config, "medium_confidence_candidates", 20))))
        per_intent = max(1, int(getattr(self.config, "per_intent_candidates", 5)))
        high_threshold = float(getattr(self.config, "high_confidence_similarity", 0.55))
        medium_threshold = float(getattr(self.config, "medium_confidence_similarity", 0.35))

        if top_score >= high_threshold:
            target_count = high_candidates
        elif top_score >= medium_threshold:
            target_count = medium_candidates
        else:
            target_count = minimum_candidates

        if intent_count > 1:
            multi_floor = min(maximum_candidates, max(medium_candidates, per_intent * intent_count + 4))
            target_count = max(target_count, multi_floor)

        return min(maximum_candidates, max(minimum_candidates, target_count))

    @staticmethod
    def _allocate_per_intent_slots(
        per_intent_scores: List[List[float]],
        schema_count: int,
        selected_count: int,
        minimum_similarity: float,
        per_intent_quota: int,
        chosen: Optional[Set[int]] = None,
    ) -> Set[int]:
        """Allocate guaranteed top-k candidate slots per atomic intent without starving secondary intents."""
        if chosen is None:
            chosen = set()
        if len(per_intent_scores) <= 1 or len(chosen) >= selected_count:
            return chosen

        remaining = max(1, selected_count - len(chosen))
        effective_k = min(per_intent_quota, max(1, remaining // len(per_intent_scores)))
        for intent_scores in per_intent_scores:
            sub_ranked = sorted(range(schema_count), key=lambda idx: intent_scores[idx], reverse=True)
            added = 0
            for idx in sub_ranked:
                if idx not in chosen and intent_scores[idx] >= minimum_similarity:
                    chosen.add(idx)
                    added += 1
                    if len(chosen) >= selected_count:
                        return chosen
                    if added >= effective_k:
                        break
        return chosen

    def _select_sync(
        self,
        schemas: List[Dict[str, Any]],
        query: str,
        tool_metadata: Optional[Dict[str, Any]],
        *,
        intents: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        with self._lock:
            effective_intents = [item.strip() for item in (intents or self.decompose_intents_heuristic(query)) if item.strip()] or [query]
            per_intent_scores, scores = self._score_schemas(schemas, effective_intents, tool_metadata)

            minimum_similarity = float(getattr(self.config, "minimum_similarity", 0.20))
            ranked_indices = sorted(range(len(schemas)), key=lambda index: scores[index], reverse=True)
            if not ranked_indices or scores[ranked_indices[0]] < minimum_similarity:
                logger.info(
                    "Tool selection confidence is low; keeping all %d registered schemas available.",
                    len(schemas),
                )
                return schemas

            selected_count = self._compute_target_count(
                scores[ranked_indices[0]],
                intent_count=len(effective_intents),
            )
            chosen: Set[int] = set()
            if tool_metadata:
                for idx, schema in enumerate(schemas):
                    if len(chosen) >= selected_count:
                        break
                    meta = tool_metadata.get(_schema_name(schema))
                    if bool(getattr(meta, "always_loaded", False)):
                        chosen.add(idx)

            per_intent_quota = max(1, int(getattr(self.config, "per_intent_candidates", 3)))
            self._allocate_per_intent_slots(
                per_intent_scores,
                len(schemas),
                selected_count,
                minimum_similarity,
                per_intent_quota,
                chosen=chosen,
            )
            for idx in ranked_indices:
                if len(chosen) >= selected_count:
                    break
                chosen.add(idx)

            # Keep provider schema ordering stable for predictable request payloads and caching.
            return [schema for index, schema in enumerate(schemas) if index in chosen]

    async def select_schemas(
        self,
        schemas: Optional[List[Dict[str, Any]]],
        query: str,
        *,
        tool_metadata: Optional[Dict[str, Any]] = None,
        router: Optional[Any] = None,
        preferred_backend: Optional[str] = None,
    ) -> Optional[List[Dict[str, Any]]]:
        if not schemas:
            return schemas
        enabled = bool(getattr(self.config, "enabled", True))
        maximum_candidates = max(1, int(getattr(self.config, "max_candidates", 32)))
        if not enabled or len(schemas) <= maximum_candidates or not query.strip():
            return schemas

        try:
            intents = await self.decompose_query_intents(
                query.strip(),
                router=router,
                preferred_backend=preferred_backend,
            )
            selected = await asyncio.to_thread(
                lambda: self._select_sync(
                    list(schemas),
                    query.strip(),
                    tool_metadata,
                    intents=intents,
                )
            )
            logger.info(
                "Semantic tool retrieval selected %d of %d schemas for the current request (%d intent(s)).",
                len(selected),
                len(schemas),
                len(intents),
            )
            return selected
        except Exception as exc:
            logger.warning(
                "Semantic tool retrieval is unavailable (%s); exposing all %d available schemas.",
                exc,
                len(schemas),
            )
            return schemas


class ToolExecutionGateway:
    """Common registry view enforcing enabled-state, guardrails, HITL approval, dry-run, and idempotency."""

    def __init__(
        self,
        registry: Any,
        disabled_tools: Optional[Callable[[], Iterable[str]] | Iterable[str]] = None,
        guardrails: Optional[Guardrails] = None,
        *,
        approval_handler: Optional[Callable[[str, Dict[str, Any], Dict[str, Any]], Any]] = None,
        approval_policy: str = "fail_closed",
        idempotency_ttl_seconds: float = 300.0,
        max_idempotency_entries: int = 256,
        telemetry: Optional[Any] = None,
    ) -> None:
        self.registry = registry
        self._disabled_tools = disabled_tools
        self.guardrails = guardrails or Guardrails()
        self.approval_handler = approval_handler
        policy_norm = (approval_policy or "fail_closed").strip().lower()
        self.approval_policy = policy_norm if policy_norm in {"fail_closed", "auto_approve", "interactive"} else "fail_closed"
        self.telemetry = telemetry
        self.idempotency_ttl_seconds = max(1.0, float(idempotency_ttl_seconds))
        self.max_idempotency_entries = max(1, int(max_idempotency_entries))
        self._idempotency_cache: OrderedDict[Tuple[str, str], Tuple[float, str, Any]] = OrderedDict()
        self._idempotency_lock = threading.Lock()

    def _emit_execution_telemetry(self, data: Dict[str, Any]) -> None:
        """Emit gateway execution metadata without recording tool arguments."""
        if self.telemetry is None:
            return
        try:
            emitter = getattr(self.telemetry, "emit_sync", None)
            if callable(emitter):
                emitter("tool.gateway_execute", data)
        except Exception as exc:
            logger.debug("Tool execution telemetry failed (non-critical): %s", exc)

    def _disabled_names(self) -> Set[str]:
        value = self._disabled_tools() if callable(self._disabled_tools) else self._disabled_tools
        return {str(name) for name in (value or ())}

    def _get_tool(self, name: str) -> Optional[Any]:
        if hasattr(self.registry, "get") and callable(self.registry.get):
            tool = self.registry.get(name)
            if tool is not None:
                return tool
        if hasattr(self.registry, "list_tools") and callable(self.registry.list_tools):
            lower_name = (name or "").lower()
            for tool in self.registry.list_tools():
                t_name = str(getattr(tool, "name", "") or "")
                if t_name == name or t_name.lower() == lower_name:
                    return tool
        return None

    def _resolve_tool(self, name: str) -> Tuple[str, Optional[Any]]:
        tool_obj = self._get_tool(name)
        if tool_obj is not None:
            resolved_name = str(getattr(tool_obj, "name", None) or name)
            return resolved_name, tool_obj
        return name, None

    def is_enabled(self, name: str) -> bool:
        disabled = self._disabled_names()
        if name in disabled:
            return False
        resolved_name, _ = self._resolve_tool(name)
        return resolved_name not in disabled

    def list_tools(self, tags: Optional[List[str]] = None) -> List[Any]:
        return [
            tool for tool in self.registry.list_tools(tags=tags)
            if self.is_enabled(str(getattr(tool, "name", "")))
        ]

    def list_names(self, tags: Optional[List[str]] = None) -> List[str]:
        return [str(tool.name) for tool in self.list_tools(tags=tags)]

    def get_schemas(
        self,
        format: str = "openai",
        tags: Optional[List[str]] = None,
        strict: bool = False,
    ) -> List[Dict[str, Any]]:
        available_tools = self.list_tools(tags=tags)
        available_names = {str(tool.name) for tool in available_tools}
        return [
            tool.to_schema(format=format, strict=strict)
            for tool in available_tools
            if not getattr(tool, "fallback_for", None)
            or str(tool.fallback_for) not in available_names
        ]

    def get_all_schemas(
        self,
        format: str = "openai",
        tags: Optional[List[str]] = None,
        strict: bool = False,
    ) -> List[Dict[str, Any]]:
        """Return all enabled schemas, including conditional fallbacks, for recovery turns."""
        return [tool.to_schema(format=format, strict=strict) for tool in self.list_tools(tags=tags)]

    def is_parallel_safe(self, name: str) -> bool:
        if not self.is_enabled(name):
            return False
        resolved_name, tool_obj = self._resolve_tool(name)
        if tool_obj is not None and hasattr(tool_obj, "parallel_safe"):
            return bool(tool_obj.parallel_safe)
        if hasattr(self.registry, "is_parallel_safe"):
            return bool(self.registry.is_parallel_safe(resolved_name))
        return False

    @staticmethod
    def _hash_args(args: Dict[str, Any]) -> str:
        try:
            payload = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)
        except Exception:
            payload = str(args)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _evict_expired_idempotency(self, now: float) -> None:
        expired = [k for k, (expires_at, _, _) in self._idempotency_cache.items() if expires_at <= now]
        for k in expired:
            self._idempotency_cache.pop(k, None)

    @staticmethod
    def _is_error_result(result: Any) -> bool:
        if isinstance(result, str) and result.startswith(_NON_CACHEABLE_ERROR_PREFIXES):
            return True
        if isinstance(result, dict):
            if result.get("success") is False or result.get("error"):
                return True
        return False

    @staticmethod
    def _parse_approval_flag(val: Any) -> Optional[bool]:
        if isinstance(val, bool):
            return val
        if isinstance(val, int) and val in (0, 1):
            return bool(val)
        if isinstance(val, str):
            token = val.strip().lower()
            if token in {"true", "yes", "y", "1", "approve", "approved", "allow", "allowed"}:
                return True
            if token in {"false", "no", "n", "0", "deny", "denied", "reject", "rejected", "block", "blocked"}:
                return False
        return None

    @staticmethod
    def _format_approval_denial(name: str, reason: Any = None) -> str:
        text_reason = str(reason or "").strip()
        if not text_reason:
            return f"[TOOL_APPROVAL_DENIED: {name}] Action denied by user approval policy."
        if text_reason.startswith("[TOOL_APPROVAL_DENIED:"):
            return text_reason
        return f"[TOOL_APPROVAL_DENIED: {name}] {text_reason}"

    @classmethod
    def _normalize_approval_decision(
        cls,
        name: str,
        decision: Any,
    ) -> Tuple[bool, Optional[str]]:
        """Parse HITL approval handler return values fail-closed."""
        reason: Any = None
        raw_flag = decision

        if isinstance(decision, (tuple, list)):
            if not decision:
                return False, cls._format_approval_denial(name)
            raw_flag = decision[0]
            reason = decision[1] if len(decision) > 1 else None
        elif isinstance(decision, dict):
            reason = decision.get("reason") or decision.get("message") or decision.get("detail")
            key = next((k for k in ("approved", "allow", "allowed", "decision") if k in decision), None)
            if key is None:
                logger.warning("Approval dict for '%s' lacked recognized decision key (failing closed)", name)
                return False, cls._format_approval_denial(name, reason)
            raw_flag = decision[key]

        flag = cls._parse_approval_flag(raw_flag)
        if flag is True:
            return True, None
        if flag is None and raw_flag is not None:
            logger.warning(
                "Unrecognized approval handler decision %r for tool '%s'; failing closed.",
                raw_flag,
                name,
            )
        return False, cls._format_approval_denial(name, reason)

    async def _request_approval(
        self,
        name: str,
        args: Dict[str, Any],
        risk_info: Dict[str, Any],
        approval_handler: Optional[Callable[[str, Dict[str, Any], Dict[str, Any]], Any]] = None,
    ) -> Tuple[bool, Optional[str]]:
        handler = approval_handler or self.approval_handler
        if handler is not None:
            try:
                decision = handler(name, args, risk_info)
                if inspect.isawaitable(decision):
                    decision = await decision
                return self._normalize_approval_decision(name, decision)
            except Exception as exc:
                logger.warning("Approval handler failed for tool '%s': %s", name, exc)
                return False, f"[TOOL_APPROVAL_DENIED: {name}] Approval check failed safely ({type(exc).__name__})."

        if self.approval_policy == "auto_approve":
            return True, None

        reason = str(risk_info.get("reason") or "High-risk action")
        return False, (
            f"[TOOL_APPROVAL_DENIED: {name}] Interactive approval is required ({reason}), "
            "and no approval handler is configured for this entrypoint."
        )

    @staticmethod
    def _validate_args_with_contract(
        tool_obj: Optional[Any],
        args: Dict[str, Any],
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Validate model-facing arguments strictly while keeping **kwargs tools extensible."""
        args_model = getattr(tool_obj, "args_model", None) if tool_obj is not None else None
        if args_model is None:
            return args, None
        declared_fields = set(getattr(args_model, "model_fields", {}) or {})
        accepts_kwargs = _tool_accepts_kwargs(tool_obj)
        if not accepts_kwargs:
            unknown_fields = sorted(set(args) - declared_fields)
            if unknown_fields:
                return None, (
                    f"VALIDATION_ERROR: Unknown argument(s): {', '.join(unknown_fields)}. "
                    "Use only the declared tool arguments."
                )
        try:
            from makima.tools.registry import _restore_defaults

            prepared = _restore_defaults(args_model, args)
            validated = args_model.model_validate(prepared, strict=True).model_dump(
                mode="python",
                exclude_unset=False,
            )
        except Exception:
            return None, (
                "VALIDATION_ERROR: Arguments do not match the tool schema. "
                "Check required fields, JSON types, and allowed values, then call again."
            )
        if accepts_kwargs:
            extra_kwargs = {k: v for k, v in args.items() if k not in declared_fields}
            if extra_kwargs:
                validated = {**validated, **extra_kwargs}
        return validated, None

    async def execute(
        self,
        name: str,
        arguments: Optional[Dict[str, Any]] = None,
        *,
        allowed_tool_names: Optional[Iterable[str]] = None,
        approval_handler: Optional[Callable[[str, Dict[str, Any], Dict[str, Any]], Any]] = None,
        dry_run: Optional[bool] = None,
        idempotency_key: Optional[str] = None,
    ) -> Any:
        resolved_name, tool_obj = self._resolve_tool(name)

        if allowed_tool_names is not None:
            allowed_set = set(allowed_tool_names)
            if name not in allowed_set and resolved_name not in allowed_set:
                return f"[TOOL_NOT_AVAILABLE: {name}] This tool was not exposed for the current turn."

        if not self.is_enabled(name):
            return f"[TOOL_DISABLED: {resolved_name}] Tool disabled in Makima settings."

        if tool_obj is None:
            if hasattr(self.registry, "list_names") and callable(self.registry.list_names):
                if resolved_name not in set(self.registry.list_names()):
                    return f"[TOOL_NOT_FOUND: {name}] Tool is not registered."
            elif not hasattr(self.registry, "execute"):
                return f"[TOOL_NOT_FOUND: {name}] Tool is not registered."

        args = dict(arguments or {})

        effective_dry_run = bool(dry_run) if dry_run is not None else False
        if _tool_accepts_param(tool_obj, "dry_run"):
            if dry_run is not None:
                args["dry_run"] = effective_dry_run
            elif "dry_run" in args:
                effective_dry_run = bool(args["dry_run"])
        elif "dry_run" in args:
            extracted_dry = args.pop("dry_run")
            if dry_run is None:
                effective_dry_run = bool(extracted_dry)

        effective_idem_key: Optional[str] = idempotency_key.strip() if isinstance(idempotency_key, str) and idempotency_key.strip() else None
        if effective_idem_key is None and "idempotency_key" in args and not _tool_accepts_param(tool_obj, "idempotency_key"):
            raw_idem = args.pop("idempotency_key")
            if isinstance(raw_idem, str) and raw_idem.strip():
                effective_idem_key = raw_idem.strip()

        # The legacy registry intentionally ignores unknown fields for direct
        # compatibility callers. Model-facing execution is stricter: a tool
        # call containing fields outside its declared contract is rejected
        # before side effects occur, while tools accepting **kwargs keep extras.
        validated_args, val_error = self._validate_args_with_contract(tool_obj, args)
        if val_error is not None or validated_args is None:
            return f"[TOOL_FAILED: {resolved_name}] {val_error}"
        args = validated_args

        try:
            self.guardrails.validate_tool_call(resolved_name, args)
        except DangerousCommandError as exc:
            logger.warning("Shared execution gateway blocked tool '%s': %s", resolved_name, exc)
            return f"[GUARDRAIL_BLOCKED: {resolved_name}] {exc}"

        risk_info = classify_tool_risk(resolved_name, args, tool_obj=tool_obj)

        if effective_dry_run and not bool(getattr(tool_obj, "supports_dry_run", False)):
            return {
                "status": "dry_run",
                "dry_run": True,
                "tool": resolved_name,
                "arguments": args,
                "risk": risk_info,
                "would_require_approval": bool(risk_info.get("requires_approval")),
                "message": f"[DRY_RUN: {resolved_name}] Validation succeeded; side effects suppressed.",
            }

        args_hash: Optional[str] = None
        cache_key: Optional[Tuple[str, str]] = None
        if effective_idem_key is not None and not effective_dry_run:
            args_hash = self._hash_args(args)
            cache_key = (resolved_name, effective_idem_key)
            now = time.monotonic()
            with self._idempotency_lock:
                self._evict_expired_idempotency(now)
                cached = self._idempotency_cache.get(cache_key)
                if cached is not None:
                    expires_at, prev_hash, prev_result = cached
                    if prev_hash != args_hash:
                        return (
                            f"[IDEMPOTENCY_CONFLICT: {resolved_name}] Idempotency key '{effective_idem_key}' "
                            "was already used with different arguments."
                        )
                    self._idempotency_cache.move_to_end(cache_key)
                    logger.debug("Idempotency cache hit for tool '%s' (key=%s)", resolved_name, effective_idem_key)
                    return prev_result

        if risk_info.get("requires_approval") and not effective_dry_run:
            approved, denial_msg = await self._request_approval(
                resolved_name,
                args,
                risk_info,
                approval_handler=approval_handler,
            )
            if not approved:
                logger.info("Tool '%s' denied by HITL approval policy: %s", resolved_name, denial_msg)
                return denial_msg or f"[TOOL_APPROVAL_DENIED: {resolved_name}] Action denied."

        max_attempts = 2 if bool(getattr(tool_obj, "idempotent", False)) else 1
        retry_count = 0
        started_at = time.monotonic()
        result = await self.registry.execute(resolved_name, args)
        if max_attempts == 2:
            normalized = normalize_tool_result(resolved_name, result)
            if not normalized.success and normalized.retryable:
                logger.info("Retrying idempotent transient tool failure once: %s", resolved_name)
                retry_count = 1
                result = await self.registry.execute(resolved_name, args)

        output_schema = getattr(tool_obj, "output_schema", None) if tool_obj is not None else None
        verification_status = "not_declared"
        if output_schema:
            normalized = normalize_tool_result(resolved_name, result)
            if normalized.success:
                validation_error = validate_output_schema(normalized.data, output_schema)
                if validation_error:
                    self._emit_execution_telemetry({
                        "tool": resolved_name,
                        "arguments_valid": True,
                        "approval_required": bool(risk_info.get("requires_approval")),
                        "retry_count": retry_count,
                        "verification_status": "failed_schema",
                        "result_status": "failed",
                        "final_outcome": "output_schema_invalid",
                        "latency_ms": round((time.monotonic() - started_at) * 1000.0, 2),
                    })
                    invalid_result = (
                        f"[TOOL_RESULT_INVALID: {resolved_name}] ACTION_EXECUTED_OUTPUT_SCHEMA_INVALID: "
                        f"The action ran, but its result did not match the declared output contract ({validation_error}). "
                        "Do not repeat the action automatically; inspect the current state first."
                    )
                    if cache_key is not None and args_hash is not None:
                        now = time.monotonic()
                        with self._idempotency_lock:
                            self._evict_expired_idempotency(now)
                            while len(self._idempotency_cache) >= self.max_idempotency_entries:
                                self._idempotency_cache.popitem(last=False)
                            self._idempotency_cache[cache_key] = (
                                now + self.idempotency_ttl_seconds, args_hash, invalid_result
                            )
                    return invalid_result

        verifier = getattr(tool_obj, "postcondition_verifier", None) if tool_obj is not None else None
        if callable(verifier):
            try:
                # New verifiers may inspect both the normalized tool result and
                # the validated arguments (needed for file/path/state checks).
                # Keep the old one-argument callback contract working for
                # existing integrations.
                try:
                    verifier_params = inspect.signature(verifier).parameters
                    accepts_arguments = len(verifier_params) >= 2 or any(
                        parameter.kind == inspect.Parameter.VAR_POSITIONAL
                        for parameter in verifier_params.values()
                    )
                except (TypeError, ValueError):
                    accepts_arguments = False
                verification = verifier(result, args) if accepts_arguments else verifier(result)
                if inspect.isawaitable(verification):
                    verification = await verification
                if verification is False:
                    verification_status = "failed"
                    self._emit_execution_telemetry({
                        "tool": resolved_name,
                        "arguments_valid": True,
                        "approval_required": bool(risk_info.get("requires_approval")),
                        "retry_count": retry_count,
                        "verification_status": verification_status,
                        "result_status": "failed",
                        "final_outcome": "postcondition_failed",
                        "latency_ms": round((time.monotonic() - started_at) * 1000.0, 2),
                    })
                    return f"[TOOL_FAILED: {resolved_name}] POSTCONDITION_FAILED: Tool result did not verify its declared postcondition."
                if verification is True:
                    verification_status = "verified"
                    if isinstance(result, dict):
                        result = dict(result)
                        result.setdefault("verified", True)
                    elif hasattr(result, "model_copy") and hasattr(result, "verified"):
                        result = result.model_copy(update={"verified": True})
                else:
                    verification_status = "unverified"

            except Exception as exc:
                logger.warning("Postcondition verifier failed for '%s': %s", resolved_name, exc)
                return f"[TOOL_FAILED: {resolved_name}] POSTCONDITION_CHECK_ERROR: {type(exc).__name__}"

        normalized_result = normalize_tool_result(resolved_name, result)
        self._emit_execution_telemetry({
            "tool": resolved_name,
            "arguments_valid": normalized_result.error_code not in {"VALIDATION_ERROR", "ToolValidationError"},
            "approval_required": bool(risk_info.get("requires_approval")),
            "retry_count": retry_count,
            "verification_status": verification_status,
            "result_status": normalized_result.status,
            "final_outcome": "success" if normalized_result.success else "failure",
            "latency_ms": round((time.monotonic() - started_at) * 1000.0, 2),
        })

        cache_result = normalize_tool_result(resolved_name, result)
        completed_with_invalid_output = cache_result.error_code == "OUTPUT_SCHEMA_INVALID_AFTER_EXECUTION"
        if cache_key is not None and args_hash is not None and (cache_result.success or completed_with_invalid_output):
            now = time.monotonic()
            with self._idempotency_lock:
                self._evict_expired_idempotency(now)
                while len(self._idempotency_cache) >= self.max_idempotency_entries:
                    self._idempotency_cache.popitem(last=False)
                self._idempotency_cache[cache_key] = (now + self.idempotency_ttl_seconds, args_hash, result)

        return result
