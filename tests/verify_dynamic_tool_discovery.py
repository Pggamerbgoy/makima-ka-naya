"""
tests/verify_dynamic_tool_discovery.py — Verification of Zero-Hardcoding Dynamic Tool Discovery,
Multi-Intent Decomposition, Disk-Cached Synthetic Intent Indexing, and Multi-Turn Schema Hydration.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List

import pytest

import makima.tools.selection as selection_mod
from makima.config import ToolSelectionConfig
from makima.core.engine import HermesAgentEngine
from makima.provider.adapters.base import ProviderResponse, ToolCall
from makima.provider.router import ParetoRouter
from makima.tools.discovery import discover_tools, reset_discovery_scope, set_discovery_scope
from makima.tools.registry import CapabilityToolRegistry, get_registry
from makima.tools.selection import ToolSelectionService


def _schema(name: str, description: str) -> Dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": {}},
        },
    }


def test_1_zero_hardcoded_baseline_tools() -> None:
    """Confirm no hardcoded ESSENTIAL_CORE_TOOLS / BASELINE_TOOLS exist in selection module."""
    assert not hasattr(selection_mod, "ESSENTIAL_CORE_TOOLS")
    assert not hasattr(selection_mod, "BASELINE_TOOLS")


def test_2_discover_tools_ranked_queries_and_exact_names() -> None:
    """Verify discover_tools returns relevance-ranked results and deterministic exact name hydration."""
    empty_res = discover_tools()
    assert empty_res["success"] is False

    # Semantic query ranking must put app launching at top rather than registry index order.
    res_q = discover_tools(queries=["launch desktop application chrome"])
    assert res_q["success"] is True
    assert "launch_application" in res_q["discovered_tools"]
    assert res_q["discovered_tools"][0] == "launch_application"
    assert res_q["tools"][0]["score"] >= res_q["tools"][-1]["score"]

    # Exact name lookup from directory
    res_n = discover_tools(names=["summarize_inbox", "browser_interact"])
    assert res_n["success"] is True
    assert set(res_n["discovered_tools"]) == {"summarize_inbox", "browser_interact"}
    assert "discover_tools" not in res_n["discovered_tools"]


def test_3_discover_tools_respects_capability_scope_isolation() -> None:
    """Verify discover_tools cannot leak restricted/disabled tools outside the scoped catalog."""
    full_reg = get_registry(auto_discover=True)
    chat_reg = CapabilityToolRegistry(full_reg, profile="chat")
    chat_schemas = chat_reg.get_all_schemas()
    chat_meta = {t.name: t for t in chat_reg.list_tools()}

    token = set_discovery_scope(chat_schemas, chat_meta)
    try:
        res = discover_tools(
            names=["execute_command", "launch_application"],
            queries=["run shell command execute terminal"],
        )
        assert "execute_command" not in res.get("discovered_tools", [])
        assert "launch_application" not in res.get("discovered_tools", [])
    finally:
        reset_discovery_scope(token)


def test_4_heuristic_decomposition_preserves_genitives() -> None:
    """Verify clause decomposition splits conjunctions cleanly without breaking Hindi genitives ('top ke msg')."""
    intents = ToolSelectionService.decompose_intents_heuristic(
        "chrome pe gmail kholo aur top ke msg summarize karo phir notification dikhao"
    )
    assert len(intents) >= 3
    assert any("top ke msg summarize karo" in item for item in intents)
    assert not any(item == "top" or item == "msg" for item in intents)

    # Telemetry prefix lines should not become standalone sub-intents
    telemetry_query = (
        "Recent tool activity: [{\"tool\": \"get_volume\"}]\n"
        "Recent observed result (get_volume): {\"volume\": 30}\n"
        "Open notepad and check disk space"
    )
    tel_intents = ToolSelectionService.decompose_intents_heuristic(telemetry_query)
    assert not any(item.startswith("Recent tool activity:") for item in tel_intents[1:])
    assert "Open notepad" in tel_intents
    assert "check disk space" in tel_intents


@pytest.mark.asyncio
async def test_5_per_intent_isolated_quotas_and_honest_low_confidence() -> None:
    """Verify isolated per-intent quotas rescue multi-intent recall while keeping honest low-confidence fail-open."""

    class DualIntentEmbedding:
        def embed(self, texts: Iterable[str]) -> List[List[float]]:
            out = []
            for t in texts:
                if t.startswith("User request and current task context:"):
                    if "open browser" in t:
                        out.append([1.0, 0.0, 0.0])
                    elif "summarize emails" in t:
                        out.append([0.0, 1.0, 0.0])
                    else:
                        # Combined full query dominated by email
                        out.append([0.1, 0.99, 0.0])
                elif "Tool name: open_browser" in t:
                    out.append([1.0, 0.0, 0.0])
                elif "Tool name: read_mail_" in t:
                    out.append([0.0, 1.0, 0.0])
                else:
                    out.append([0.0, 0.0, 1.0])
            return out

    schemas = [_schema("open_browser", "Open browser")] + [
        _schema(f"read_mail_{i:02d}", f"Email reader variant {i}") for i in range(10)
    ] + [_schema(f"noise_{i:02d}", "Unrelated tool") for i in range(5)]

    cfg = ToolSelectionConfig(
        enabled=True,
        max_candidates=4,
        minimum_candidates=4,
        high_confidence_candidates=4,
        medium_confidence_candidates=4,
        per_intent_candidates=2,
        minimum_similarity=0.5,
        llm_intent_decomposition=False,
    )
    selector = ToolSelectionService(cfg, embedding_factory=lambda _m: DualIntentEmbedding())

    selected = await selector.select_schemas(schemas, "open browser and summarize emails")
    names = {item["function"]["name"] for item in selected or []}
    assert len(names) == 4
    # Despite 10 competing read_mail_* tools scoring 0.99 on full query, isolated quota preserves open_browser!
    assert "open_browser" in names
    assert any(name.startswith("read_mail_") for name in names)

    # Low-confidence fail-open must still return ALL schemas on multi-intent noise!
    class LowConfidenceEmbedding:
        def embed(self, texts: Iterable[str]) -> List[List[float]]:
            return [[1.0, 0.0] if t.startswith("User request") else [0.0, 1.0] for t in texts]

    fail_open_sel = ToolSelectionService(cfg, embedding_factory=lambda _m: LowConfidenceEmbedding())
    fail_open_res = await fail_open_sel.select_schemas(schemas, "unrelated phrase one and unrelated phrase two")
    assert fail_open_res == schemas


@pytest.mark.asyncio
async def test_6_synthetic_intent_index_disk_cache_and_enrichment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify ensure_synthetic_index batches once, caches to disk atomically, skips on cache hit, and enriches embeddings."""
    cache_file = tmp_path / "tool_intent_index.json"
    calls: List[str] = []

    class FakeLiveProvider:
        is_available = True
        config = SimpleNamespace(model="fake-fast")

    fake_router = object.__new__(ParetoRouter)
    fake_router._providers = {"fast": FakeLiveProvider()}

    async def fake_execute(self_or_task=None, **kwargs: Any) -> ProviderResponse:
        calls.append("llm_call")
        return ProviderResponse(
            content=json.dumps({
                "launch_application": ["chrome kholo", "open chrome browser", "start app"],
                "read_file": ["file padho", "inspect local document"],
            }),
            model="fake-fast",
        )

    # Make execute_with_fallback look like unmocked ParetoRouter.execute_with_fallback check pass
    monkeypatch.setattr(
        selection_mod,
        "_is_live_pareto_router",
        lambda r: r is fake_router,
    )
    fake_router.execute_with_fallback = fake_execute  # type: ignore[method-assign]

    schemas = [
        _schema("launch_application", "Start desktop program"),
        _schema("read_file", "Read text file"),
    ]
    selector = ToolSelectionService(intent_index_path=cache_file)

    added_1 = await selector.ensure_synthetic_index(schemas, fake_router)
    assert added_1 == 2
    assert len(calls) == 1
    assert cache_file.exists()

    # Second run with identical schemas hits disk cache with 0 LLM calls
    selector2 = ToolSelectionService(intent_index_path=cache_file)
    added_2 = await selector2.ensure_synthetic_index(schemas, fake_router)
    assert added_2 == 0
    assert len(calls) == 1

    # Verify enriched text includes cached Hinglish intents
    enriched_map = selector2._synthetic_intents_map(schemas)
    assert "chrome kholo" in enriched_map["launch_application"]

    # Ranked retrieval with real embeddings matches Hinglish query 'chrome kholo' directly to launch_application!
    ranked = selector2.rank_schemas(schemas, "chrome kholo", top_k=1)
    assert ranked[0][0]["function"]["name"] == "launch_application"


@pytest.mark.asyncio
async def test_7_engine_persistent_hydration_and_compact_directory() -> None:
    """
    Verify HermesAgentEngine:
    1. Keeps `discover_tools` attached alongside narrowed shortlist + injects transient <available_tool_directory>.
    2. Hydrates discovered tool schema on Turn 2 AND keeps it hydrated on Turn 3.
    3. Keeps stored user messages unpolluted by <available_tool_directory>.
    """
    all_schemas = [_schema("discover_tools", "Discover and load tools on demand.")]
    all_schemas.append(_schema("a_weather", "Check weather forecast."))
    all_schemas.extend(_schema(f"filler_{i:02d}", f"Filler utility {i}.") for i in range(35))
    all_schemas.append(_schema("z_chrome_launcher", "Launch desktop browser such as Chrome."))

    class FixedNarrowSelector:
        async def select_schemas(self, available: List[Dict[str, Any]], query: str, *, tool_metadata: Any = None) -> List[Dict[str, Any]]:
            return [next(s for s in available if s["function"]["name"] == "a_weather")]

    seen_tools_per_turn: List[set[str]] = []
    seen_user_contents: List[str] = []

    class MultiTurnRouter:
        def __init__(self) -> None:
            self.turn = 0

        def get_ranked_candidates(self, _task: str = "fast_chat") -> List[Any]:
            return []

        async def execute_with_fallback(self, **kwargs: Any) -> ProviderResponse:
            self.turn += 1
            seen_tools_per_turn.append({s["function"]["name"] for s in (kwargs.get("tools") or [])})
            user_msg = next(m for m in kwargs["messages"] if m.role == "user")
            seen_user_contents.append(user_msg.content or "")

            if self.turn == 1:
                return ProviderResponse(
                    content="",
                    tool_calls=[ToolCall(id="d1", name="discover_tools", arguments={"names": ["z_chrome_launcher"]})],
                    finish_reason="tool_calls",
                    model="mock",
                )
            if self.turn == 2:
                return ProviderResponse(
                    content="",
                    tool_calls=[ToolCall(id="c1", name="z_chrome_launcher", arguments={})],
                    finish_reason="tool_calls",
                    model="mock",
                )
            return ProviderResponse(content="Done via hydrated z_chrome_launcher.", finish_reason="stop", model="mock")

    router = MultiTurnRouter()
    engine = HermesAgentEngine(
        router=router,  # type: ignore[arg-type]
        tool_selector=FixedNarrowSelector(),
        enable_implicit_learning=False,
        max_turns=5,
    )

    executed: List[str] = []

    async def executor(name: str, args: Dict[str, Any]) -> Any:
        executed.append(name)
        if name == "discover_tools":
            return discover_tools(**args)
        return {"success": True, "launched": "chrome"}

    res = await engine.run(
        prompt="Open chrome and do stuff",
        tools=all_schemas,
        tool_executor=executor,
    )

    assert res.completed is True
    assert executed == ["discover_tools", "z_chrome_launcher"]

    # Turn 1 had a_weather + discover_tools (no z_chrome_launcher yet)
    assert seen_tools_per_turn[0] == {"a_weather", "discover_tools"}
    # Turn 2 and Turn 3 both keep z_chrome_launcher hydrated persistently!
    assert "z_chrome_launcher" in seen_tools_per_turn[1]
    assert "z_chrome_launcher" in seen_tools_per_turn[2]

    # <available_tool_directory> was visible transiently to LLM on Turn 1 & Turn 2 without polluting saved history
    assert "<available_tool_directory>" in seen_user_contents[0]
    assert "<available_tool_directory>" in seen_user_contents[1]
    assert "z_chrome_launcher" in seen_user_contents[0]
    stored_user = next(m for m in res.messages if m.role == "user")
    assert "<available_tool_directory>" not in (stored_user.content or "")


def test_8_weak_match_discovery_surfaces_composition_hint_within_scope() -> None:
    """Weak compound queries surface composition_hint + scoped primitives without bypassing CapabilityToolRegistry."""
    full_reg = get_registry(auto_discover=True)
    # Multi-view chunking exposes execute_command's declared zip/sha256 capability with high confidence.
    res_strong = discover_tools(queries=["create zip archive and compute sha256 checksum"])
    assert res_strong["success"] is True
    assert res_strong["discovered_tools"][0] == "execute_command"
    assert res_strong["tools"][0]["score"] >= res_strong["tools"][-1]["score"]

    # Genuinely unmapped compound queries (< high_confidence_similarity) still trigger composition_hint + primitives.
    res_weak = discover_tools(queries=["compile protobuf binary schema and compute crc32 checksum"])
    assert res_weak["success"] is True
    assert "composition_hint" in res_weak
    assert "execute_command" in res_weak["discovered_tools"]
    assert res_weak["tools"][0]["score"] >= res_weak["tools"][-1]["score"]

    chat_reg = CapabilityToolRegistry(full_reg, profile="chat")
    chat_schemas = chat_reg.get_all_schemas()
    chat_meta = {t.name: t for t in chat_reg.list_tools()}
    token = set_discovery_scope(chat_schemas, chat_meta)
    try:
        res_chat = discover_tools(queries=["compile protobuf binary schema and compute crc32 checksum"])
        assert "execute_command" not in res_chat.get("discovered_tools", [])
        assert "write_file" not in res_chat.get("discovered_tools", [])
    finally:
        reset_discovery_scope(token)


if __name__ == "__main__":
    pytest.main(["-v", __file__])
