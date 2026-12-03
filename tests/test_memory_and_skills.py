"""
tests/test_memory_and_skills.py — Consolidated Memory Engine & Dynamic Skills Suite.

Consolidates assertions from:
  - tests/verify_memory.py
  - tests/verify_hybrid_memory.py
  - tests/verify_vector_search.py
  - tests/verify_engine_memory.py
  - tests/verify_implicit_preferences.py
  - tests/verify_preference_memory.py
  - tests/verify_skills.py
  - tests/test_smoke.py (memory sections)
  + regression tests for StateMemory atomic updates & deletions.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock
import asyncio
import time

import pytest

from makima.config import BackendConfig
from makima.core import HermesAgentEngine
from makima.memory import EpisodicMemory, StateMemory, VectorSearchEngine
from makima.memory.reflection import ImplicitPreferenceLearner
from makima.provider.adapters.base import BaseProvider, Message, ProviderResponse, ToolCall
from makima.provider.router import ParetoCandidate, ParetoRouter
from makima.skills import SkillsLoader, get_skills_loader
from makima.tools import ToolRegistry
from makima.tools.memory import (
    forget_fact,
    forget_user_preference,
    get_memory_facts,
    get_user_profile,
    remember_fact,
    remember_user_preference,
)
from makima.tools.registry import get_registry, reset_registry


# ---------------------------------------------------------------------------
# Shared Mocks & Stubs
# ---------------------------------------------------------------------------


class _MockHermesProvider(BaseProvider):
    def __init__(self, responses: Optional[List[ProviderResponse]] = None) -> None:
        mock_cfg = MagicMock()
        mock_cfg.model = "mock-hermes-v2"
        mock_cfg.is_available = True
        super().__init__(config=mock_cfg)
        self.responses = list(responses or [])
        self.call_history: List[List[Message]] = []
        self.captured_system_prompts: List[Optional[str]] = []

    def queue_response(self, response: ProviderResponse) -> None:
        self.responses.append(response)

    async def generate(
        self,
        messages: List[Message],
        tools: Optional[List[Dict[str, Any]]] = None,
        system_prompt: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        **kwargs,
    ) -> ProviderResponse:
        self.call_history.append(list(messages))
        self.captured_system_prompts.append(system_prompt)
        if not self.responses:
            return ProviderResponse(
                content="Default mock response.",
                finish_reason="stop",
                model=self.name,
            )
        return self.responses.pop(0)

    async def stream(self, *args, **kwargs):
        raise NotImplementedError("Stream not used in this test.")


class _MockRouter(ParetoRouter):
    def __init__(self, mock_provider: BaseProvider) -> None:
        super().__init__()
        self.mock_provider = mock_provider
        self._providers["mock"] = mock_provider
        self._initialized = True

    def get_ranked_candidates(self, task: str = "fast_chat") -> List[ParetoCandidate]:
        return [
            ParetoCandidate(
                name="mock",
                provider=self.mock_provider,
                cascade_rank=0,
                latency_tier_score=1,
                ewma_ms=50.0,
                failure_count=0,
                is_available=True,
            )
        ]

    def select_provider(self, task: str = "fast_chat") -> BaseProvider:
        return self.mock_provider


class _StubVectorSearch:
    def __init__(self, hits: Optional[List[Dict[str, Any]]] = None) -> None:
        self.hits = (
            hits
            if hits is not None
            else [{"doc_id": "doc1", "content": "pytest is the preferred runner", "distance": 0.12}]
        )
        self.queries: List[str] = []

    async def search(
        self,
        query: str,
        top_k: int = 5,
        limit: Optional[int] = None,
        min_score: float = 0.0,
    ) -> List[Dict[str, Any]]:
        self.queries.append(query)
        k = limit if limit is not None else top_k
        return list(self.hits[: max(1, k)])

    async def add(self, doc_id: str, text: str) -> bool:
        return True


class _StubEpisodicMemory:
    def __init__(self, fts_results: List[Dict[str, Any]]) -> None:
        self.fts_results = fts_results

    async def search_fts(self, query: str, session_id: Optional[str] = None, limit: int = 10):
        return self.fts_results

    async def get_recent_messages(self, session_id: str, limit: int = 100):
        return []

    async def store_turn(self, *args, **kwargs):
        return 1


class _MockEngineProvider(BaseProvider):
    def __init__(self, responses: Optional[List[str]] = None) -> None:
        super().__init__(
            config=BackendConfig(adapter="openai_compatible", provider="mock", model="mock-fast")
        )
        self.responses = list(responses or ["Done!"])
        self.calls = 0
        self.last_system_prompt = ""

    async def generate(
        self,
        messages: List[Message],
        system_prompt: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> ProviderResponse:
        self.calls += 1
        self.last_system_prompt = system_prompt or ""
        reply = self.responses.pop(0) if self.responses else "OK."
        return ProviderResponse(
            content=reply,
            model="mock-fast",
            finish_reason="stop",
            latency_ms=1.5,
        )

    async def stream(self, *args, **kwargs):
        res = await self.generate(*args, **kwargs)
        yield res.content


# ---------------------------------------------------------------------------
# 1. StateMemory & Regression Tests
# ---------------------------------------------------------------------------


def test_state_memory_templates_crud_and_prompt_injection(tmp_path: Path) -> None:
    state_dir = tmp_path / "state_test"
    state = StateMemory(data_dir=state_dir)

    assert (state_dir / "MEMORY.md").is_file()
    assert (state_dir / "USER.md").is_file()

    user_profile = state.read_user_profile()
    memory_facts = state.read_memory_facts()
    assert "User Profile & Persona" in user_profile
    assert "Long-Term Facts" in memory_facts

    md_injection = state.format_prompt_injection(tag_format=False)
    assert "User Profile & Persona" in md_injection
    assert "Long-Term Facts" in md_injection
    assert "---" in md_injection

    xml_injection = state.format_prompt_injection(tag_format=True)
    assert "<user_profile>" in xml_injection
    assert "</user_profile>" in xml_injection
    assert "<memory_facts>" in xml_injection
    assert "</memory_facts>" in xml_injection

    # General & categorized append
    state.append_fact("User prefers dark mode and minimal logging.")
    facts = state.get_facts_list()
    assert any("dark mode" in f for f in facts)

    state.append_fact(
        "Ollama model qwen2.5-coder:7b is preferred for offline code generation.",
        category="Models",
    )
    updated_facts_text = state.read_memory_facts()
    assert "### Models" in updated_facts_text
    assert "qwen2.5-coder:7b" in updated_facts_text

    # In-place update
    replaced = state.update_fact(
        search_text="dark mode",
        new_fact="User strictly requires high-contrast dark mode and JSON formatted logs.",
    )
    assert replaced is True
    facts_after_update = state.get_facts_list()
    assert any("high-contrast dark mode" in f for f in facts_after_update)
    assert not any(f == "User prefers dark mode and minimal logging." for f in facts_after_update)

    # Delete
    deleted = state.delete_fact(search_text="high-contrast dark mode")
    assert deleted is True
    facts_after_delete = state.get_facts_list()
    assert not any("high-contrast dark mode" in f for f in facts_after_delete)

    # Update user profile
    state.update_user_profile("# Custom Developer Profile\n- Name: Alice\n- Role: Principal AI Architect")
    assert "Alice" in state.read_user_profile()


def test_state_memory_atomic_writes_and_missing_targets(tmp_path: Path) -> None:
    """Regression: update_fact / delete_fact / delete_user_preference atomic writes & misses."""
    state = StateMemory(data_dir=tmp_path)
    state.append_fact("First persistent fact", category="General")
    state.append_user_profile("Prefers Vim keybindings")

    assert state.update_fact("nonexistent_substring", "Ignored") is False
    assert state.delete_fact("nonexistent_substring") is False
    assert state.delete_user_preference("nonexistent_pref") is False

    # Case-insensitive replacement & atomic cleanup (no .tmp leftovers)
    assert state.update_fact("FIRST PERSISTENT", "Updated persistent fact") is True
    assert any("Updated persistent fact" in f for f in state.get_facts_list())
    assert state.delete_user_preference("VIM KEYBINDINGS") is True
    assert "Vim keybindings" not in state.read_user_profile()

    assert not (tmp_path / "MEMORY.md.tmp").exists()
    assert not (tmp_path / "USER.md.tmp").exists()


def test_memory_state_smoke(tmp_path: Path) -> None:
    (tmp_path / "USER.md").write_text("# User Profile\n- Name: Alice\n", encoding="utf-8")
    (tmp_path / "MEMORY.md").write_text("# Knowledge\n- Project Makima\n", encoding="utf-8")

    sm = StateMemory(data_dir=tmp_path)
    injection = sm.format_prompt_injection()
    assert "Alice" in injection
    assert "Project Makima" in injection


def test_memory_zero_hardcoding_default_paths() -> None:
    state_default = StateMemory()
    expected_default_dir = Path.home() / ".makima"
    assert state_default.data_dir == expected_default_dir
    assert state_default.memory_path == expected_default_dir / "MEMORY.md"
    assert state_default.user_path == expected_default_dir / "USER.md"

    episodic_default = EpisodicMemory()
    expected_sqlite_path = expected_default_dir / "state" / "history.db"
    assert episodic_default.db_path == expected_sqlite_path


# ---------------------------------------------------------------------------
# 2. EpisodicMemory Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_episodic_memory_wal_turns_fts_and_sessions(tmp_path: Path) -> None:
    db_path = tmp_path / "test_state" / "test_history.db"
    mem = EpisodicMemory(db_path=db_path)

    await mem.connect()
    try:
        journal_mode = await mem.get_journal_mode()
        assert journal_mode == "wal"

        session_a = "session_alpha_101"
        session_b = "session_beta_202"

        t0_id = await mem.store_turn(
            session_id=session_a,
            role="user",
            content="Can you optimize the ParetoRouter cascade order?",
            timestamp=1000.0,
        )
        assert t0_id > 0

        tool_call_payload = [
            ToolCall(
                id="call_991",
                name="benchmark_cascade",
                arguments={"cascade": "fast_chat", "timeout": 15},
            )
        ]
        t1_id = await mem.store_turn(
            session_id=session_a,
            role="assistant",
            content="Checking current latency metrics for the fast_chat cascade.",
            tool_calls=tool_call_payload,
            timestamp=1001.0,
            metadata={"model": "groq/llama-3.3-70b-versatile", "latency_ms": 142.5},
        )
        assert t1_id > t0_id

        t2_id = await mem.store_turn(
            session_id=session_a,
            role="tool",
            content='{"status": "ok", "fastest": "groq", "ewma_ms": 138.2}',
            timestamp=1002.0,
        )
        assert t2_id > t1_id

        t3_id = await mem.store_turn(
            session_id=session_a,
            role="assistant",
            content="Groq is running with 138.2ms EWMA. The cascade order is optimal.",
            timestamp=1003.0,
        )
        assert t3_id > t2_id

        tb0_id = await mem.store_turn(
            session_id=session_b,
            role="user",
            content="What is the weather in Tokyo?",
            timestamp=2000.0,
        )
        assert tb0_id > 0

        recent_turns = await mem.get_recent_turns(session_id=session_a, limit=3, order="asc")
        assert len(recent_turns) == 3
        assert recent_turns[0]["turn_index"] == 1
        assert recent_turns[1]["turn_index"] == 2
        assert recent_turns[2]["turn_index"] == 3
        assert isinstance(recent_turns[0]["tool_calls"], list)
        assert recent_turns[0]["tool_calls"][0]["name"] == "benchmark_cascade"
        assert recent_turns[0]["metadata"]["model"] == "groq/llama-3.3-70b-versatile"

        messages = await mem.get_recent_messages(session_id=session_a, limit=10)
        assert len(messages) == 4
        assert isinstance(messages[0], Message)
        assert messages[0].role == "user"
        assert messages[1].role == "assistant"
        assert messages[1].tool_calls is not None
        assert messages[1].tool_calls[0].id == "call_991"
        assert messages[2].role == "tool"

        fts_results_a = await mem.search_fts(query="ParetoRouter cascade")
        assert len(fts_results_a) > 0
        assert any("optimize the ParetoRouter" in r["content"] for r in fts_results_a)

        assert len(await mem.search_fts(query="Tokyo", session_id=session_a)) == 0
        fts_session_b = await mem.search_fts(query="Tokyo", session_id=session_b)
        assert len(fts_session_b) == 1
        assert "Tokyo" in fts_session_b[0]["content"]

        assert await mem.get_session_turn_count(session_a) == 4
        sessions = await mem.list_sessions()
        session_ids = [s["session_id"] for s in sessions]
        assert session_a in session_ids
        assert session_b in session_ids

        assert await mem.delete_session(session_b) == 1
        assert await mem.get_session_turn_count(session_a) == 4
        assert await mem.get_session_turn_count(session_b) == 0
    finally:
        await mem.close()


@pytest.mark.asyncio
async def test_episodic_memory_in_memory_context_manager() -> None:
    async with EpisodicMemory(":memory:") as in_memory_store:
        t_id = await in_memory_store.store_turn(
            session_id="ephemeral_session",
            role="user",
            content="Ephemeral in-memory test turn",
        )
        assert t_id == 1
        turns = await in_memory_store.get_recent_turns("ephemeral_session")
        assert len(turns) == 1
        assert turns[0]["content"] == "Ephemeral in-memory test turn"


@pytest.mark.asyncio
async def test_episodic_memory_smoke(tmp_path: Path) -> None:
    db_path = tmp_path / "test_ep.db"
    ep = EpisodicMemory(db_path=db_path)
    await ep.connect()
    try:
        await ep.store_turn(
            session_id="test_sess",
            turn_index=1,
            role="user",
            content="Hello Makima!",
        )
        turns = await ep.get_recent_turns(session_id="test_sess", limit=5)
        assert len(turns) == 1
        assert turns[0]["content"] == "Hello Makima!"
    finally:
        await ep.close()


# ---------------------------------------------------------------------------
# 3. VectorSearchEngine Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_vector_search_engine_lifecycle() -> None:
    from makima.memory.vector_search import VectorSearchEngine as DirectVSE

    assert DirectVSE is VectorSearchEngine

    async with VectorSearchEngine(db_path=":memory:") as engine:
        assert await engine.document_count() == 0

        await engine.add_document("doc:python", "Python programming language asyncio event loop")
        await engine.add_document("doc:food", "Biryani rice chicken spices Indian cuisine")
        await engine.add_document("doc:ml", "Neural network deep learning backpropagation")
        assert await engine.document_count() == 3

        results = await engine.search("async python coroutines", top_k=2)
        assert len(results) > 0
        assert "python" in results[0]["doc_id"]

        deleted = await engine.delete_document("doc:food")
        assert deleted is True
        assert await engine.document_count() == 2


# ---------------------------------------------------------------------------
# 4. Hybrid RRF Fusion + Engine Memory Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_hybrid_rrf_scoring_and_time_decay(tmp_path: Path) -> None:
    from makima.memory.core_store import CoreMemoryStore
    from makima.memory.hybrid_retriever import HybridMemoryRetriever

    now = time.time()
    vec_hits = [
        {
            "doc_id": "turn:sess_1:10",
            "text": "Deploying docker container to prod",
            "score": 0.85,
            "metadata": {"scope": "chat", "session_id": "sess_1", "ts": now - 3600},
        },
        {
            "doc_id": "vec_only_doc",
            "text": "Configuring python venv",
            "score": 0.72,
            "metadata": {"scope": "chat", "session_id": "sess_1", "ts": now - 7200},
        },
        {
            "doc_id": "stale_doc",
            "text": "Old docker container note",
            "score": 0.71,
            "metadata": {"scope": "chat", "session_id": "sess_1", "ts": now - 90 * 86400},
        },
    ]
    fts_hits = [
        {
            "id": 10,
            "session_id": "sess_1",
            "turn_index": 10,
            "role": "user",
            "content": "Deploying docker container to prod",
            "timestamp": now - 3600,
            "rank": -5.2,
        },
        {
            "id": 11,
            "session_id": "sess_1",
            "turn_index": 11,
            "role": "assistant",
            "content": "Docker compose up -d was executed",
            "timestamp": now - 1800,
            "rank": -4.1,
        },
    ]

    core_store = CoreMemoryStore(db_path=tmp_path / "core_rrf.db", markdown_dir=tmp_path)
    retriever = HybridMemoryRetriever(
        core_store=core_store,
        episodic=_StubEpisodicMemory(fts_hits),  # type: ignore[arg-type]
        vector_engine=_StubVectorSearch(vec_hits),  # type: ignore[arg-type]
    )
    ranked = await retriever.search("docker container deploy", scope="chats", top_k=5)
    ranked_ids = [item["id"] for item in ranked]
    assert "turn:sess_1:10" in ranked_ids
    assert "vec_only_doc" in ranked_ids
    assert "stale_doc" in ranked_ids
    assert ranked_ids.index("turn:sess_1:10") < ranked_ids.index("vec_only_doc")
    assert ranked_ids.index("vec_only_doc") < ranked_ids.index("stale_doc")

    # Engine stays bounded: no automatic <memory> chunk dump when core/state memory are absent.
    prov = _MockHermesProvider()
    router = _MockRouter(prov)
    engine = HermesAgentEngine(
        router=router,
        vector_search=_StubVectorSearch(vec_hits),
        episodic_memory=_StubEpisodicMemory(fts_hits),
        memory_top_k=5,
    )

    result = await engine.run(prompt="docker container deploy", session_id="test_sess")
    assert result.completed is True
    assert prov.captured_system_prompts
    prompt_str = prov.captured_system_prompts[0] or ""
    assert "<memory>" not in prompt_str
    await core_store.close()


@pytest.mark.asyncio
async def test_engine_memory_injection(tmp_path: Path) -> None:
    from makima.memory.core_store import CoreMemoryStore

    state = StateMemory(data_dir=tmp_path / "state_inject")
    state.append_fact("User prefers pytest over unittest.")

    episodic = EpisodicMemory(":memory:")
    session_id = "inject_session_001"
    await episodic.store_turn(
        session_id=session_id,
        role="user",
        content="Earlier the user asked about router cascades.",
    )
    await episodic.store_turn(
        session_id=session_id,
        role="assistant",
        content="Router cascades were explained.",
    )

    provider = _MockHermesProvider(
        responses=[ProviderResponse(content="Memory-aware answer.", finish_reason="stop", model="mock-hermes-v2")]
    )
    engine = HermesAgentEngine(
        router=_MockRouter(provider),
        episodic_memory=episodic,
        state_memory=state,
        vector_search=_StubVectorSearch(),
    )

    core_store = CoreMemoryStore(db_path=tmp_path / "core_inject.db", markdown_dir=tmp_path / "core_md")
    try:
        result = await engine.run(prompt="What test runner do I prefer?", session_id=session_id)
        assert result.completed is True
        if engine._background_tasks:
            await asyncio.gather(*list(engine._background_tasks), return_exceptions=True)

        effective = provider.captured_system_prompts[0] or ""
        assert "pytest over unittest" in effective
        assert "<memory>" not in effective
        assert "distance=" not in effective
        assert any("router cascades" in (m.content or "") for m in provider.call_history[0])

        await core_store.set_block("preferences", "- Always use pytest.")
        core_provider = _MockHermesProvider(
            responses=[ProviderResponse(content="Core answer.", finish_reason="stop", model="mock-hermes-v2")]
        )
        core_engine = HermesAgentEngine(
            router=_MockRouter(core_provider),
            core_store=core_store,
            episodic_memory=episodic,
        )
        core_res = await core_engine.run(prompt="What runner should we use?", session_id=session_id)
        assert core_res.completed is True
        core_effective = core_provider.captured_system_prompts[0] or ""
        assert "<core_memory>" in core_effective
        assert "Always use pytest." in core_effective
        assert "<memory>" not in core_effective
    finally:
        await core_store.close()
        await episodic.close()


@pytest.mark.asyncio
async def test_engine_memory_persistence() -> None:
    episodic = EpisodicMemory(":memory:")
    session_id = "persist_session_002"
    provider = _MockHermesProvider(
        responses=[ProviderResponse(content="Persistence check answer.", finish_reason="stop", model="mock-hermes-v2")]
    )
    engine = HermesAgentEngine(router=_MockRouter(provider), episodic_memory=episodic)

    try:
        result = await engine.run(prompt="Remember this preference please.", session_id=session_id)
        assert result.completed is True

        turns: List[Dict[str, Any]] = []
        for _ in range(20):
            await asyncio.sleep(0.05)
            turns = await episodic.get_recent_turns(session_id=session_id, limit=10, order="asc")
            if len(turns) >= 2:
                break

        assert len(turns) >= 2
        roles = [t["role"] for t in turns]
        assert "user" in roles
        assert "assistant" in roles
        assert any("Remember this preference" in (t["content"] or "") for t in turns if t["role"] == "user")

        meta = [t for t in turns if t["role"] == "assistant"][-1].get("metadata") or {}
        assert "tool_calls_count" in meta
        assert "model_used" in meta
        assert "latency_ms" in meta

        fts_hits = await episodic.search_fts(query="Remember this preference", session_id=session_id)
        assert len(fts_hits) >= 1
    finally:
        await episodic.close()


@pytest.mark.asyncio
async def test_engine_no_memory_regression() -> None:
    provider = _MockHermesProvider(
        responses=[ProviderResponse(content="Plain answer, no memory.", finish_reason="stop", model="mock-hermes-v2")]
    )
    engine = HermesAgentEngine(router=_MockRouter(provider))
    assert engine.episodic is None
    assert engine.state is None
    assert engine.vector is None

    result = await engine.run(prompt="What is 2 + 2?")
    assert result.completed is True
    assert result.turn_count == 1
    assert result.tool_calls_executed == 0
    assert result.content == "Plain answer, no memory."
    assert result.finish_reason == "stop"

    effective = provider.captured_system_prompts[0] or ""
    assert "<memory>" not in effective
    assert effective == HermesAgentEngine.DEFAULT_SYSTEM_PROMPT


def test_engine_does_not_implicitly_persist_preferences_by_default(tmp_path: Path) -> None:
    state = StateMemory(data_dir=tmp_path)
    engine = HermesAgentEngine(state_memory=state)

    assert engine.preference_learner is None
    assert engine.enable_implicit_learning is False


@pytest.mark.asyncio
async def test_engine_memory_failure_isolation() -> None:
    class BrokenEpisodic:
        async def get_recent_messages(self, session_id: str, limit: int = 5):
            raise RuntimeError("simulated episodic read failure")

        async def store_turn(self, *args, **kwargs):
            raise RuntimeError("simulated episodic write failure")

    class BrokenState:
        def format_prompt_injection(self):
            raise RuntimeError("simulated state failure")

    broken = BrokenEpisodic()
    provider = _MockHermesProvider(
        responses=[ProviderResponse(content="Resilient answer despite broken memory.", finish_reason="stop", model="mock")]
    )
    router = _MockRouter(provider)
    engine = HermesAgentEngine(router=router, episodic_memory=broken)
    result = await engine.run(prompt="Hello with broken memory.", session_id="broken_session_004")
    assert result.completed is True
    assert "Resilient answer" in result.content

    engine2 = HermesAgentEngine(router=router, episodic_memory=broken, state_memory=BrokenState())
    provider.queue_response(ProviderResponse(content="Second resilient answer.", finish_reason="stop", model="mock"))
    result2 = await engine2.run(prompt="Hello again.", session_id="broken_session_005")
    assert result2.completed is True
    assert "Second resilient answer" in result2.content
    if engine._background_tasks or engine2._background_tasks:
        await asyncio.gather(
            *list(engine._background_tasks),
            *list(engine2._background_tasks),
            return_exceptions=True,
        )


# ---------------------------------------------------------------------------
# 5. Implicit Preferences & Preference Tools Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_implicit_preference_learner_stages(tmp_path: Path) -> None:
    ImplicitPreferenceLearner._seen_prefs.clear()
    try:
        sm = StateMemory(data_dir=tmp_path)
        learner = ImplicitPreferenceLearner(state_memory=sm, enable_llm_reflection=False)

        # Stage 1: Direct heuristic extraction
        test_cases = [
            ("No, don't use Chrome, use Brave instead", "Prefers Brave instead of Chrome"),
            ("I prefer dark mode in all editors", "Prefers dark mode in all editors"),
            ("Always format files before saving", "Always format files before saving"),
            ("Never delete the production database", "Never delete the production database"),
            ("From now on, give brief summaries", "Instruction: give brief summaries"),
            ("My name is Alex", "Name is Alex"),
        ]
        for user_msg, expected in test_cases:
            assert learner.extract_heuristically(user_msg) == expected

        # Stage 2: Transient task command filtering (string samples, no file I/O)
        transient_cases = [
            "click button 2",
            "read tests/test_smoke.py",
            "what is 10 + 20?",
            "terminate process 1024",
            "close the active window",
            "scroll down by 500 pixels",
        ]
        for trans_msg in transient_cases:
            assert learner.extract_heuristically(trans_msg) is None

        # Stage 3: Deduplication against USER.md
        assert learner.is_already_known("Communication Style: Direct, concise") is True
        assert learner.is_already_known("Prefers dark mode in all editors") is False

        # Stage 4: Autonomous persistence & dedup
        learned = await learner.learn_from_turn(
            user_message="I prefer using Firefox browser",
            assistant_response="I will use Firefox from now on.",
        )
        assert learned == "Prefers Firefox browser"
        assert "Prefers Firefox browser" in sm.read_user_profile()

        assert (
            await learner.learn_from_turn(
                user_message="I prefer using Firefox browser",
                assistant_response="Understood.",
            )
            is None
        )

        # Stage 5: E2E engine integration
        mock_provider = _MockEngineProvider(["Certainly! I will use Brave instead."])
        engine = HermesAgentEngine(
            state_memory=sm,
            preference_learner=learner,
            enable_implicit_learning=True,
        )

        async def mock_execute(**kwargs):
            return await mock_provider.generate(
                messages=kwargs.get("messages", []),
                system_prompt=kwargs.get("system_prompt"),
            )

        engine.router.execute_with_fallback = mock_execute  # type: ignore

        res1 = await engine.run(prompt="No, don't use Chrome, use Brave instead", session_id="test_pref_session")
        assert res1.completed is True
        if engine._background_tasks:
            await asyncio.gather(*list(engine._background_tasks))

        assert "Prefers Brave instead of Chrome" in sm.read_user_profile()

        mock_provider.responses.append("Here is the search result.")
        res2 = await engine.run(prompt="Search for Python tutorials", session_id="test_pref_session")
        assert res2.completed is True
        assert "Prefers Brave instead of Chrome" in mock_provider.last_system_prompt
    finally:
        ImplicitPreferenceLearner._seen_prefs.clear()


@pytest.mark.asyncio
async def test_implicit_preference_learner_smoke(tmp_path: Path) -> None:
    ImplicitPreferenceLearner._seen_prefs.clear()
    try:
        sm = StateMemory(data_dir=tmp_path)
        learner = ImplicitPreferenceLearner(state_memory=sm, enable_llm_reflection=False)
        assert learner.extract_heuristically("No, don't use Chrome, use Brave instead") == "Prefers Brave instead of Chrome"
        assert learner.extract_heuristically("click button 4") is None
        assert (
            await learner.learn_from_turn(user_message="I prefer using Brave browser", assistant_response="Understood!")
            == "Prefers Brave browser"
        )
        assert "Prefers Brave browser" in sm.read_user_profile()
        assert (
            await learner.learn_from_turn(user_message="I prefer using Brave browser", assistant_response="Already noted.")
            is None
        )
    finally:
        ImplicitPreferenceLearner._seen_prefs.clear()


def test_preference_memory_tools_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    user_file = tmp_path / "USER.md"
    memory_file = tmp_path / "MEMORY.md"
    StateMemory(data_dir=tmp_path)
    assert user_file.exists()
    assert memory_file.exists()

    monkeypatch.setattr("makima.tools.memory.StateMemory", lambda: StateMemory(data_dir=tmp_path))

    try:
        reset_registry()
        reg = get_registry(auto_discover=True)
        legacy_memory_tools = {
            "remember_user_preference", "remember_fact", "forget_user_preference",
            "forget_fact", "get_user_profile", "get_memory_facts",
        }
        assert legacy_memory_tools.isdisjoint({tool.name for tool in reg.list_tools()})

        res1 = remember_user_preference("Prefers VS Code with dark theme and PowerShell")
        assert res1["success"] is True and "dark theme" in res1["message"]
        assert remember_user_preference("Favorite music streaming service is Spotify")["success"] is True
        user_content = user_file.read_text(encoding="utf-8")
        assert "Prefers VS Code with dark theme and PowerShell" in user_content
        assert "Favorite music streaming service is Spotify" in user_content

        profile_res = get_user_profile()
        assert profile_res["success"] is True
        assert "dark theme" in profile_res["content"]
        assert "Spotify" in profile_res["content"]

        fact1 = remember_fact("User's primary project is Makima v2 autonomous desktop agent", category="Projects")
        assert fact1["success"] is True and fact1["category"] == "Projects"
        fact2 = remember_fact("Never install deprecated pyautogui, always use SendInput", category="Engineering Guidelines")
        assert fact2["success"] is True
        mem_content = memory_file.read_text(encoding="utf-8")
        assert "### Projects" in mem_content
        assert "Makima v2 autonomous desktop agent" in mem_content
        assert "### Engineering Guidelines" in mem_content
        assert "SendInput" in mem_content

        facts_res = get_memory_facts()
        assert facts_res["success"] is True and facts_res["count"] >= 2
        assert any("SendInput" in f for f in facts_res["facts"])

        injection = StateMemory(data_dir=tmp_path).format_prompt_injection(tag_format=True)
        assert "<user_profile>" in injection and "dark theme" in injection
        assert "<memory_facts>" in injection and "Makima v2" in injection

        assert forget_user_preference("Spotify")["success"] is True
        assert "Spotify" not in user_file.read_text(encoding="utf-8")
        assert "dark theme" in user_file.read_text(encoding="utf-8")

        assert forget_fact("SendInput")["success"] is True
        assert "SendInput" not in memory_file.read_text(encoding="utf-8")
        assert forget_fact("NonexistentFactXYZ")["success"] is False

        assert remember_user_preference("   ")["success"] is False
        assert remember_fact("")["success"] is False
        assert forget_user_preference("")["success"] is False
        assert forget_fact("  ")["success"] is False
    finally:
        reset_registry()
        get_registry(auto_discover=True)


# ---------------------------------------------------------------------------
# 6. Dynamic Markdown Skills Engine Tests
# ---------------------------------------------------------------------------


def test_skills_frontmatter_parsing_and_serialization(tmp_path: Path) -> None:
    loader = SkillsLoader()
    sample_md = """---
name: code_review_pro
description: Guidelines for adversarial code review.
tags: [review, security, python]
version: 2.1.0
---

# Code Review Process
1. Inspect callee and callers.
2. Verify dynamic path expansion.
3. Check error handling.
"""
    p1 = tmp_path / "sample.md"
    p1.write_text(sample_md, encoding="utf-8")
    skill = loader._parse_file(p1)
    assert skill is not None
    assert skill.name == "code_review_pro"
    assert skill.description == "Guidelines for adversarial code review."
    assert skill.tags == ["review", "security", "python"]
    assert skill.version == "2.1.0"
    assert "1. Inspect callee and callers." in skill.body

    md_text = skill.to_markdown()
    assert "name: code_review_pro" in md_text
    assert "1. Inspect callee and callers." in md_text

    prompt_entry = skill.to_prompt_entry()
    assert "### Skill: code_review_pro" in prompt_entry
    assert "**Tags**: review, security, python" in prompt_entry

    p2 = tmp_path / "fallback.md"
    p2.write_text("# Rust Async Patterns\nAlways use tokio or async-std with bounded channels.\n", encoding="utf-8")
    skill_fallback = loader._parse_file(p2)
    assert skill_fallback is not None
    assert skill_fallback.name == "rust_async_patterns"
    assert "bounded channels" in skill_fallback.body


def test_skills_directory_scanning(tmp_path: Path) -> None:
    skill1_dir = tmp_path / "git_atomic_commits"
    skill1_dir.mkdir()
    (skill1_dir / "SKILL.md").write_text(
        """---
name: git_atomic_commits
description: Enforce small, single-purpose git commits.
tags: [git, vcs]
---
Make sure each commit touches one logical unit of change.
""",
        encoding="utf-8",
    )
    (tmp_path / "python_clean_code.md").write_text(
        """---
name: python_clean_code
description: Writing clean, idiomatic modern Python.
tags: [python, standards]
---
Use type hints, descriptive naming, and clean context managers.
""",
        encoding="utf-8",
    )
    nested_dir = tmp_path / "cloud" / "docker_deploy"
    nested_dir.mkdir(parents=True)
    (nested_dir / "SKILL.md").write_text(
        """---
name: docker_deploy
description: Docker container build and deployment steps.
tags: [docker, devops]
---
Always use multi-stage builds and non-root users.
""",
        encoding="utf-8",
    )

    loader = SkillsLoader(skills_dir=tmp_path)
    skills = loader.load_all()
    assert len(skills) == 3
    assert {"git_atomic_commits", "python_clean_code", "docker_deploy"}.issubset(skills.keys())
    assert loader.get_skill("git_atomic_commits") is not None
    assert loader.get_skill("GIT_ATOMIC_COMMITS") is not None
    assert loader.get_skill("docker_deploy").tags == ["docker", "devops"]


def test_skills_search_and_filtering(tmp_path: Path) -> None:
    (tmp_path / "skill_a.md").write_text(
        """---
name: database_migrations
description: Postgres and Alembic database migration guides.
tags: [database, sql, postgres]
---
Always test downward migrations in staging before production.
""",
        encoding="utf-8",
    )
    (tmp_path / "skill_b.md").write_text(
        """---
name: redis_caching
description: High throughput caching with Redis and Valkey.
tags: [cache, redis, performance]
---
Set explicit TTLs for all cached session keys.
""",
        encoding="utf-8",
    )

    loader = SkillsLoader(skills_dir=tmp_path)
    assert loader.search_skills(query="postgres")[0].name == "database_migrations"
    assert loader.search_skills(query="session keys")[0].name == "redis_caching"
    assert loader.search_skills(tags=["performance"])[0].name == "redis_caching"
    assert len(loader.search_skills(query="redis", tags=["cache"])) == 1
    assert len(loader.search_skills(query="nonexistent_framework")) == 0


def test_skills_system_prompt_generation(tmp_path: Path) -> None:
    (tmp_path / "skill_prompt_1.md").write_text(
        """---
name: security_auditing
description: Security verification guidelines.
tags: [security]
---
Verify zero hardcoded credentials.
""",
        encoding="utf-8",
    )
    (tmp_path / "skill_prompt_2.md").write_text(
        """---
name: testing_strategy
description: Testing guidelines.
tags: [testing]
---
Ensure Callee + All Callers Mandate.
""",
        encoding="utf-8",
    )

    loader = SkillsLoader(skills_dir=tmp_path)
    prompt_sec = loader.build_system_prompt_section()
    assert "## Active Learned Skills" in prompt_sec
    assert "### Skill: security_auditing" in prompt_sec
    assert "### Skill: testing_strategy" in prompt_sec
    assert "Verify zero hardcoded credentials." in prompt_sec

    capped_sec = loader.build_system_prompt_section(max_tokens_estimate=15)
    assert len(capped_sec) < len(prompt_sec)


def test_skill_loader_does_not_expose_autonomous_skill_writer(tmp_path: Path) -> None:
    loader = get_skills_loader(skills_dir=tmp_path, reset=True)
    try:
        assert len(loader.load_all()) == 0
        reg = ToolRegistry(name="test_skills_reg")
        reg.discover("makima.skills")
        assert "save_learned_skill" not in reg
        assert not list(tmp_path.rglob("SKILL.md"))
    finally:
        get_skills_loader(reset=True)
