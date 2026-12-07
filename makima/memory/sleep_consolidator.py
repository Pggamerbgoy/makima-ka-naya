"""Idle-time consolidation of conversation turns into long-term memory."""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from makima.memory.core_store import BLOCKS, CoreMemoryStore
from makima.memory.episodic import EpisodicMemory
from makima.memory.vector_search import VectorSearchEngine
from makima.provider.adapters.base import Message

logger = logging.getLogger("makima.memory.sleep_consolidator")


class FactOperation(BaseModel):
    op: Literal["ADD", "UPDATE", "SUPERSEDE", "NOOP"]
    target_id: Optional[str] = None
    kind: Literal["profile", "preference", "project_fact", "habit"]
    content: str = Field(default="", max_length=240)
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)


class BlockUpdate(BaseModel):
    block: Literal["user_profile", "preferences", "active_projects", "working_notes"]
    new_content: str


class SleepConsolidationPlan(BaseModel):
    fact_ops: List[FactOperation] = Field(default_factory=list)
    block_updates: List[BlockUpdate] = Field(default_factory=list)
    episode_digest: Optional[str] = Field(default=None, max_length=700)


SYSTEM_PROMPT = """You are NEURIX AI's background memory consolidator. Return only a JSON object matching:
{"fact_ops":[{"op":"ADD|UPDATE|SUPERSEDE|NOOP","target_id":null,"kind":"profile|preference|project_fact|habit","content":"","confidence":0.85}],"block_updates":[{"block":"user_profile|preferences|active_projects|working_notes","new_content":""}],"episode_digest":null}
Use only durable, useful facts. Ignore one-off commands and transient task state. Never store passwords, OTPs, API keys, payment details, or secrets. Use SUPERSEDE with the exact active fact ID when a fact changes. Include only blocks that need a real update and stay within the supplied character cap. Digest only meaningful work, decisions, and outcomes."""


def _extract_json_object(raw: str) -> str:
    """Strip markdown code fences or prose framing around a JSON object."""
    text = (raw or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    start = text.find("{")
    end = text.rfind("}")
    if 0 <= start < end:
        return text[start : end + 1]
    return text


class SleepTimeConsolidator:
    def __init__(
        self,
        core_store: CoreMemoryStore,
        episodic: EpisodicMemory,
        vector_engine: Optional[VectorSearchEngine],
        router: Any,
        min_new_turns: int = 4,
    ) -> None:
        self.core_store = core_store
        self.episodic = episodic
        self.vector_engine = vector_engine
        self.router = router
        self.min_new_turns = max(1, int(min_new_turns))

    async def _plan(self, payload: Dict[str, Any]) -> SleepConsolidationPlan:
        result = await self.router.execute_with_fallback(
            task="fast_chat",
            messages=[Message(role="user", content=json.dumps(payload, ensure_ascii=False))],
            system_prompt=SYSTEM_PROMPT,
            temperature=0.0,
            max_tokens=900,
        )
        raw = _extract_json_object(getattr(result, "content", "") or "")
        plan = SleepConsolidationPlan.model_validate_json(raw)
        known_ids = {
            str(item.get("id"))
            for key in ("active_facts", "existing_habits")
            for item in payload.get(key, [])
            if item.get("id")
        }
        for item in payload.get("similar_memories", []):
            doc_id = str(item.get("doc_id") or "")
            if doc_id.startswith("fact:"):
                known_ids.add(doc_id.removeprefix("fact:"))
        seen_blocks = set()
        for update in plan.block_updates:
            if update.block in seen_blocks or len(update.new_content.strip()) > BLOCKS[update.block]["max_chars"]:
                raise ValueError(f"Invalid or oversized update for core block '{update.block}'")
            seen_blocks.add(update.block)
        for operation in plan.fact_ops:
            if operation.op != "NOOP" and not operation.content.strip():
                raise ValueError("Fact operations must include non-empty content")
            if operation.op in {"UPDATE", "SUPERSEDE"} and not operation.target_id:
                raise ValueError(f"{operation.op} requires target_id")
            if operation.op in {"UPDATE", "SUPERSEDE"} and str(operation.target_id) not in known_ids:
                raise ValueError(f"{operation.op} target_id is not an active memory supplied to the planner")
        return plan

    async def consolidate_session(self, session_id: str, force: bool = False) -> Dict[str, Any]:
        cursor = await self.core_store.get_cursor(session_id)
        total = await self.episodic.count_turns_after(session_id, cursor)
        users = await self.episodic.count_turns_after(session_id, cursor, role="user")
        if not total:
            return {"status": "skipped", "reason": "no_new_turns"}
        if not force and users < self.min_new_turns:
            return {"status": "skipped", "reason": "below_threshold", "new_user_turns": users}

        processed = 0
        stats = {"added": 0, "updated": 0, "superseded": 0, "blocks_updated": 0, "episodes_indexed": 0}
        while True:
            turns = await self.episodic.get_recent_turns(
                session_id=session_id, limit=100, order="asc", after_turn_index=cursor
            )
            if not turns:
                break
            await self._consolidate_page(session_id, turns, stats)
            cursor = int(turns[-1]["turn_index"])
            await self.core_store.set_cursor(session_id, cursor)
            processed += len(turns)
            if len(turns) < 100:
                break
        return {"status": "complete", "processed_turns": processed, **stats}

    async def _consolidate_page(self, session_id: str, turns: List[Dict[str, Any]], stats: Dict[str, int]) -> None:
        transcript = "\n".join(
            f"[{turn['role']}]: {str(turn.get('content') or '')[:600]}"
            for turn in turns if turn.get("role") in {"user", "assistant"} and turn.get("content")
        )
        if not transcript.strip():
            return
        blocks = await self.core_store.get_blocks()
        active_facts = await self.core_store.get_active_facts(limit=50)
        similar: List[Dict[str, Any]] = []
        if self.vector_engine is not None:
            try:
                similar = await self.vector_engine.search(transcript[:800], top_k=6, min_score=0.2)
            except Exception:
                logger.debug("Similarity lookup skipped during memory consolidation", exc_info=True)
        payload = {
            "core_blocks": {
                name: {"content": block["content"], "chars": len(block["content"]), "max_chars": block["max_chars"], "revision": block["revision"]}
                for name, block in blocks.items()
            },
            "active_facts": [{"id": fact["id"], "kind": fact["kind"], "content": fact["content"]} for fact in active_facts],
            "similar_memories": [{"doc_id": hit.get("doc_id"), "text": str(hit.get("text", ""))[:300]} for hit in similar],
            "new_transcript": transcript[:12000],
        }
        try:
            plan = await self._plan(payload)
        except Exception:
            logger.warning("Sleep-time planner returned invalid output; cursor was not advanced", exc_info=True)
            raise
        await self._apply_plan(plan, blocks, session_id, turns, stats)

    async def _apply_plan(
        self,
        plan: SleepConsolidationPlan,
        blocks: Dict[str, Dict[str, Any]],
        session_id: str,
        turns: List[Dict[str, Any]],
        stats: Dict[str, int],
    ) -> None:
        for update in plan.block_updates:
            result = await self.core_store.set_block(
                update.block, update.new_content, expected_revision=int(blocks[update.block]["revision"])
            )
            if not result["updated"]:
                raise RuntimeError(f"Core block {update.block} changed during consolidation")
            stats["blocks_updated"] += 1

        for index, operation in enumerate(plan.fact_ops):
            if operation.op == "NOOP":
                continue
            new_id: Optional[str] = None
            if operation.op == "ADD":
                new_id = await self.core_store.add_fact(operation.kind, operation.content, operation.confidence, "sleep_consolidator")
                stats["added"] += 1
            elif operation.op == "UPDATE":
                if await self.core_store.update_fact(str(operation.target_id), operation.content, operation.confidence):
                    new_id = str(operation.target_id)
                    stats["updated"] += 1
                else:
                    raise RuntimeError(f"Active memory {operation.target_id} disappeared during consolidation")
            elif operation.op == "SUPERSEDE":
                new_id = await self.core_store.supersede_fact(
                    str(operation.target_id), operation.kind, operation.content, operation.confidence
                )
                if new_id:
                    stats["superseded"] += 1
                    if self.vector_engine is not None:
                        try:
                            await self.vector_engine.delete_document(f"fact:{operation.target_id}")
                        except Exception:
                            logger.debug("Old fact vector removal failed", exc_info=True)
                else:
                    raise RuntimeError(f"Active memory {operation.target_id} disappeared during consolidation")
            if new_id and self.vector_engine is not None:
                try:
                    await self.vector_engine.add_document(
                        doc_id=f"fact:{new_id}", text=operation.content,
                        metadata={"scope": "fact", "memory_id": new_id, "kind": operation.kind, "ts": time.time()},
                    )
                except Exception:
                    logger.warning("Fact saved lexically but vector indexing failed for %s", new_id, exc_info=True)

        if plan.episode_digest and self.vector_engine is not None:
            start, end = int(turns[0]["turn_index"]), int(turns[-1]["turn_index"])
            try:
                await self.vector_engine.add_document(
                    doc_id=f"episode:{session_id}:{start}-{end}", text=plan.episode_digest.strip(),
                    metadata={"scope": "episode", "session_id": session_id, "ts": time.time()},
                )
                stats["episodes_indexed"] += 1
            except Exception:
                logger.warning("Episode digest vector indexing failed", exc_info=True)

    async def consolidate_sentinel_summary(self, behavioral_summary: str) -> Dict[str, Any]:
        summary = (behavioral_summary or "").strip()
        if not summary:
            return {"status": "skipped", "reason": "empty_summary"}
        blocks = await self.core_store.get_blocks()
        facts = await self.core_store.get_active_facts(kind="habit", limit=30)
        plan = await self._plan({
            "core_blocks": {name: {"content": b["content"], "max_chars": b["max_chars"], "revision": b["revision"]} for name, b in blocks.items()},
            "existing_habits": [{"id": f["id"], "content": f["content"]} for f in facts],
            "new_desktop_observations": summary[:8000],
        })
        await self._apply_plan(plan, blocks, "sentinel", [{"turn_index": int(time.time())}], {"added": 0, "updated": 0, "superseded": 0, "blocks_updated": 0, "episodes_indexed": 0})
        return {"status": "complete"}

    async def sweep_idle_sessions(self, idle_seconds: int = 180) -> Dict[str, int]:
        sessions = await self.episodic.list_sessions(limit=10000)
        cutoff = time.time() - max(180, int(idle_seconds))
        checked = consolidated = failed = 0
        for session in sessions:
            if float(session.get("last_active") or 0) > cutoff:
                continue
            session_id = str(session.get("session_id") or "")
            if not session_id:
                continue
            checked += 1
            try:
                cursor = await self.core_store.get_cursor(session_id)
                max_turn = session.get("max_turn")
                if max_turn is not None and int(max_turn) > cursor:
                    result = await self.consolidate_session(session_id, force=True)
                    consolidated += int(result.get("status") == "complete")
            except Exception:
                failed += 1
                logger.exception("Idle memory sweep failed for session %s", session_id)
        return {"checked": checked, "consolidated": consolidated, "failed": failed}
