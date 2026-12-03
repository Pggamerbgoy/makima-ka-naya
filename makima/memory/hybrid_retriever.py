"""On-demand lexical and semantic retrieval across Makima memory tiers."""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional

from makima.memory.core_store import CoreMemoryStore
from makima.memory.episodic import EpisodicMemory
from makima.memory.vector_search import VectorSearchEngine


class HybridMemoryRetriever:
    """Fuse ranked FTS and vector results with reciprocal-rank fusion."""

    def __init__(
        self,
        core_store: CoreMemoryStore,
        episodic: EpisodicMemory,
        vector_engine: Optional[VectorSearchEngine],
        rrf_k: int = 60,
    ) -> None:
        self.core_store = core_store
        self.episodic = episodic
        self.vector_engine = vector_engine
        self.rrf_k = max(1, int(rrf_k))

    @staticmethod
    def _recency(ts: Any, kind: str) -> float:
        if kind in {"fact", "profile", "preference", "project_fact", "habit"} or not ts:
            return 1.0
        try:
            age_days = max(0.0, (time.time() - float(ts)) / 86400.0)
        except (TypeError, ValueError):
            return 1.0
        return 0.35 + 0.65 * math.exp(-math.log(2.0) * age_days / 30.0)

    async def search(
        self,
        query: str,
        scope: str = "all",
        top_k: int = 5,
        session_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        if scope not in {"all", "facts", "episodes", "chats"}:
            raise ValueError("scope must be one of: all, facts, episodes, chats")
        query = (query or "").strip()
        if not query:
            return []
        top_k = max(1, min(int(top_k), 20))
        sources: List[List[Dict[str, Any]]] = []

        if scope in {"all", "facts"}:
            try:
                hits = await self.core_store.search_facts_fts(query, limit=top_k * 3)
                sources.append([
                    {"id": f"fact:{h['id']}", "kind": h["kind"], "text": h["content"], "timestamp": h.get("updated_at"), "metadata": {"memory_id": h["id"], "scope": "fact"}}
                    for h in hits
                ])
            except Exception:
                sources.append([])

        if scope in {"all", "chats"}:
            try:
                hits = await self.episodic.search_fts(query, session_id=session_id, limit=top_k * 3)
                sources.append([
                    {"id": f"turn:{h.get('session_id')}:{h.get('turn_index', h.get('id'))}", "kind": "chat_turn", "text": f"[{h.get('role', 'turn')}] {h.get('content', '')}", "timestamp": h.get("timestamp"), "metadata": {"session_id": h.get("session_id"), "turn_index": h.get("turn_index"), "scope": "chat"}}
                    for h in hits
                ])
            except Exception:
                sources.append([])

        if self.vector_engine is not None and scope in {"all", "facts", "chats", "episodes"}:
            try:
                hits = await self.vector_engine.search(query=query, top_k=top_k * 10, min_score=0.18)
                filtered = []
                for hit in hits:
                    meta = hit.get("metadata") or {}
                    hit_scope = meta.get("scope", "chat")
                    if scope == "facts" and hit_scope != "fact":
                        continue
                    if scope == "episodes" and hit_scope != "episode":
                        continue
                    if scope == "chats" and hit_scope not in {"chat", "episode"}:
                        continue
                    if session_id and meta.get("session_id") and meta["session_id"] != session_id:
                        continue
                    filtered.append({"id": hit.get("doc_id", "vector"), "kind": hit_scope, "text": hit.get("text", ""), "timestamp": meta.get("ts", meta.get("timestamp")), "metadata": meta})
                sources.append(filtered)
            except Exception:
                sources.append([])

        fused: Dict[str, Dict[str, Any]] = {}
        for source in sources:
            for rank, hit in enumerate(source, start=1):
                key = str(hit["id"])
                contribution = self._recency(hit.get("timestamp"), str(hit.get("kind", "episode"))) / (self.rrf_k + rank)
                if key in fused:
                    fused[key]["score"] += contribution
                else:
                    fused[key] = {**hit, "score": contribution}
        results = sorted(fused.values(), key=lambda item: item["score"], reverse=True)[:top_k]
        for item in results:
            item["score"] = round(float(item["score"]), 6)
            item["text"] = str(item.get("text", ""))[:1200]
        return results
