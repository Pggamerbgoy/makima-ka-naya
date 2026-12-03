"""Focused regression coverage for the MemGPT-style memory runtime."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import List

import pytest

from makima.memory.core_store import CoreMemoryStore
from makima.memory.episodic import EpisodicMemory
from makima.memory.hybrid_retriever import HybridMemoryRetriever
from makima.memory.sleep_consolidator import SleepTimeConsolidator
from makima.memory.vector_search import VectorSearchEngine
from makima.tools.memory import register_runtime_memory_tools
from makima.tools.registry import ToolRegistry


@pytest.mark.asyncio
async def test_core_store_imports_markdown_once_and_keeps_searchable_copy(tmp_path: Path) -> None:
    (tmp_path / "USER.md").write_text(
        "# User Profile\n- Name: Asha\n\n## Preferences\n- Prefers pytest\n", encoding="utf-8"
    )
    (tmp_path / "MEMORY.md").write_text(
        "# Active Projects\n- Makima uses SQLite\n\n## Notes\n- Router decision recorded\n", encoding="utf-8"
    )
    store = CoreMemoryStore(db_path=tmp_path / "core.db", markdown_dir=tmp_path)
    prompt = await store.format_prompt_injection()

    assert 'name="user_profile"' in prompt
    assert "Asha" in prompt
    assert 'name="preferences"' in prompt
    assert (tmp_path / "USER.md.legacy").read_text(encoding="utf-8").startswith("# User Profile")
    hits = await store.search_facts_fts("router decision")
    assert hits and "Router decision" in hits[0]["content"]

    blocks = await store.get_blocks()
    failed_cas = await store.compare_and_swap_block("preferences", "stale content", "- New preference")
    assert failed_cas["updated"] is False
    with pytest.raises(ValueError):
        await store.set_block("preferences", "x" * (blocks["preferences"]["max_chars"] + 1))
    await store.close()


@pytest.mark.asyncio
async def test_episodic_or_search_and_cursor_pagination(tmp_path: Path) -> None:
    memory = EpisodicMemory(db_path=tmp_path / "history.db")
    await memory.store_turn("s1", turn_index=0, role="user", content="Docker deploy succeeded")
    await memory.store_turn("s1", turn_index=1, role="assistant", content="Unrelated response")
    await memory.store_turn("s1", turn_index=2, role="user", content="Router fallback worked")

    hits = await memory.search_fts("docker missingterm", session_id="s1")
    assert any("Docker" in hit["content"] for hit in hits)
    page = await memory.get_recent_turns("s1", limit=2, after_turn_index=0)
    assert [turn["turn_index"] for turn in page] == [1, 2]
    assert await memory.count_turns_after("s1", 0, role="user") == 1
    await memory.close()


class _PlanRouter:
    def __init__(self, content: str) -> None:
        self.content = content

    async def execute_with_fallback(self, **_: object) -> SimpleNamespace:
        return SimpleNamespace(content=self.content)


@pytest.mark.asyncio
async def test_sleep_consolidator_processes_turns_and_rejects_invalid_output(tmp_path: Path) -> None:
    store = CoreMemoryStore(db_path=tmp_path / "core.db", markdown_dir=tmp_path)
    episodic = EpisodicMemory(db_path=tmp_path / "history.db")
    for index in range(4):
        await episodic.store_turn("session-a", turn_index=index, role="user", content=f"Project decision {index}")
    valid_plan = json.dumps({
        "fact_ops": [],
        "block_updates": [{"block": "active_projects", "new_content": "- Project decision: SQLite"}],
        "episode_digest": "Four project decisions were discussed.",
    })
    worker = SleepTimeConsolidator(store, episodic, None, _PlanRouter(valid_plan))
    result = await worker.consolidate_session("session-a")
    assert result["status"] == "complete"
    assert result["processed_turns"] == 4
    assert (await store.get_blocks())["active_projects"]["content"] == "- Project decision: SQLite"
    assert await store.get_cursor("session-a") == 3

    for index in range(4):
        await episodic.store_turn("session-b", turn_index=index, role="user", content=f"Another decision {index}")
    invalid_worker = SleepTimeConsolidator(store, episodic, None, _PlanRouter("not json"))
    with pytest.raises(Exception):
        await invalid_worker.consolidate_session("session-b")
    assert await store.get_cursor("session-b") == -1
    await episodic.close()
    await store.close()


@pytest.mark.asyncio
async def test_runtime_registry_exposes_only_bound_memory_tools(tmp_path: Path) -> None:
    core = CoreMemoryStore(db_path=tmp_path / "core.db", markdown_dir=tmp_path)
    episodic = EpisodicMemory(db_path=":memory:")
    retriever = HybridMemoryRetriever(core, episodic, None)
    registry = ToolRegistry()

    register_runtime_memory_tools(registry, core, retriever)
    names = {tool.name for tool in registry.list_tools()}
    assert {"search_memory", "save_memory", "update_core_block", "forget_memory"}.issubset(names)
    assert not names.intersection({
        "manage_memory", "remember_user_preference", "update_user_preference",
        "remember_fact", "update_fact", "forget_user_preference", "forget_fact",
        "get_user_profile", "get_memory_facts",
    })
    saved = await registry.execute("save_memory", {"content": "Prefers pytest", "kind": "preference"})
    assert saved["saved"] is True
    search = await registry.execute("search_memory", {"query": "pytest", "scope": "facts"})
    assert search["count"] == 1
    forgotten = await registry.execute("forget_memory", {"memory_id": saved["memory_id"]})
    assert forgotten["forgotten"] is True
    assert (await registry.execute("search_memory", {"query": "pytest", "scope": "facts"}))['count'] == 0
    await episodic.close()
    await core.close()


@pytest.mark.asyncio
async def test_vector_fallback_search_uses_model_scoped_embedding_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Embedder:
        def embed(self, texts: List[str]):
            return [[1.0, 0.0] for _ in texts]

    engine = VectorSearchEngine(db_path=":memory:", model_name="test-model", vector_dim=2)
    monkeypatch.setattr("makima.memory.vector_search._HAS_SQLITE_VEC", False)
    monkeypatch.setattr(engine, "_get_embedder", lambda: _Embedder())
    await engine.add_document("fact:1", "User prefers pytest", {"scope": "fact"})
    hits = await engine.search("pytest", min_score=0.5)
    assert hits and hits[0]["doc_id"] == "fact:1"
    assert hits[0]["score"] == 1.0
    await engine.close()
