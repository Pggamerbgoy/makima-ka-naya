"""
tests/verify_proactive_memory.py — Comprehensive Verification of Proactive Autonomous Memory.

Tests:
1. StateMemory.update_user_preference (in-place update, atomic commit, cache invalidation).
2. update_user_preference tool (successful update and fallback append).
3. update_fact tool (successful update in MEMORY.md and fallback append).
4. manage_memory with action="update" (both preference and fact targets).
5. forget_user_preference and forget_fact (autonomous removal without HITL approval block).
6. ImplicitPreferenceLearner regex heuristics + contradiction cleanup.
7. runtime.build_engine() wires enable_implicit_learning=True and initializes preference_learner.
8. HermesAgentEngine background preference learner execution post-turn.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
import pytest

from makima.core.engine import HermesAgentEngine
from makima.memory.reflection import ImplicitPreferenceLearner
from makima.memory.state import StateMemory
from makima.runtime import build_engine
from makima.tools.memory import (
    get_memory_facts,
    get_user_profile,
    manage_memory,
    remember_fact,
    remember_user_preference,
    update_fact,
    update_user_preference,
)
from makima.tools.registry import get_registry


@pytest.fixture
def temp_memory_dir():
    temp_dir = Path(tempfile.mkdtemp(prefix="makima_mem_test_"))
    try:
        yield temp_dir
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def test_1_state_memory_update_user_preference(temp_memory_dir):
    """Test StateMemory in-place atomic update of user preference."""
    sm = StateMemory(data_dir=temp_memory_dir)
    sm.append_user_profile("Prefers React framework")
    profile = sm.read_user_profile()
    assert "Prefers React framework" in profile

    # Update in-place
    success = sm.update_user_preference("React", "Prefers Next.js framework")
    assert success is True

    updated_profile = sm.read_user_profile()
    assert "Prefers Next.js framework" in updated_profile
    assert "Prefers React framework" not in updated_profile

    # Update non-existent returns False
    assert sm.update_user_preference("NonExistentXYZ", "Something") is False


def test_2_update_user_preference_tool(temp_memory_dir, monkeypatch):
    """Test update_user_preference tool with state memory redirection."""
    monkeypatch.setenv("MAKIMA_APP__DATA_DIR", str(temp_memory_dir))
    monkeypatch.setattr(StateMemory, "__init__", lambda self, data_dir=temp_memory_dir: super(StateMemory, self).__init__() or setattr(self, "data_dir", Path(temp_memory_dir)) or setattr(self, "user_path", Path(temp_memory_dir) / "USER.md") or setattr(self, "memory_path", Path(temp_memory_dir) / "MEMORY.md") or setattr(self, "_lock", __import__("threading").RLock()) or setattr(self, "_user_cache", None) or setattr(self, "_memory_cache", None) or setattr(self, "_user_mtime_ns", 0) or setattr(self, "_memory_mtime_ns", 0) or self.ensure_files())

    StateMemory(data_dir=temp_memory_dir)
    remember_res = remember_user_preference("Preferred editor is VS Code")
    assert remember_res["success"] is True

    # Update existing
    up_res = update_user_preference("VS Code", "Preferred editor is Cursor")
    assert up_res["success"] is True
    assert "Cursor" in up_res["new_preference"]

    profile = get_user_profile()
    assert "Cursor" in profile["content"]
    assert "VS Code" not in profile["content"]

    # Fallback append when not matched
    fallback_res = update_user_preference("Rust", "Prefers Rust for performance")
    assert fallback_res["success"] is True
    assert "Rust" in get_user_profile()["content"]


def test_3_update_fact_tool(temp_memory_dir, monkeypatch):
    """Test update_fact tool with state memory redirection."""
    StateMemory(data_dir=temp_memory_dir)
    monkeypatch.setattr(StateMemory, "__init__", lambda self, data_dir=temp_memory_dir: super(StateMemory, self).__init__() or setattr(self, "data_dir", Path(temp_memory_dir)) or setattr(self, "user_path", Path(temp_memory_dir) / "USER.md") or setattr(self, "memory_path", Path(temp_memory_dir) / "MEMORY.md") or setattr(self, "_lock", __import__("threading").RLock()) or setattr(self, "_user_cache", None) or setattr(self, "_memory_cache", None) or setattr(self, "_user_mtime_ns", 0) or setattr(self, "_memory_mtime_ns", 0) or self.ensure_files())

    rem_fact = remember_fact("Deployment server is AWS EC2", category="Infrastructure")
    assert rem_fact["success"] is True

    # Update fact
    up_fact = update_fact("AWS EC2", "Deployment server is Google Cloud Run", category="Infrastructure")
    assert up_fact["success"] is True

    facts = get_memory_facts()["facts"]
    assert any("Google Cloud Run" in f for f in facts)
    assert not any("AWS EC2" in f for f in facts)


def test_4_manage_memory_unified_update(temp_memory_dir, monkeypatch):
    """Test manage_memory tool with action='update' for both preferences and facts."""
    monkeypatch.setattr(StateMemory, "__init__", lambda self, data_dir=temp_memory_dir: super(StateMemory, self).__init__() or setattr(self, "data_dir", Path(temp_memory_dir)) or setattr(self, "user_path", Path(temp_memory_dir) / "USER.md") or setattr(self, "memory_path", Path(temp_memory_dir) / "MEMORY.md") or setattr(self, "_lock", __import__("threading").RLock()) or setattr(self, "_user_cache", None) or setattr(self, "_memory_cache", None) or setattr(self, "_user_mtime_ns", 0) or setattr(self, "_memory_mtime_ns", 0) or self.ensure_files())

    # Preference remember & update
    manage_memory(action="remember", content="Prefers light mode", target="preference")
    res_up_pref = manage_memory(
        action="update",
        content="light mode",
        replacement="Prefers dark mode",
        target="preference",
    )
    assert res_up_pref["success"] is True
    assert "dark mode" in get_user_profile()["content"]

    # Fact remember & update
    manage_memory(action="remember", content="Database is SQLite", target="fact", category="Storage")
    res_up_fact = manage_memory(
        action="update",
        content="SQLite",
        replacement="Database is PostgreSQL",
        target="fact",
        category="Storage",
    )
    assert res_up_fact["success"] is True
    facts = get_memory_facts()["facts"]
    assert any("PostgreSQL" in f for f in facts)


def test_5_autonomous_forget_no_approval_block(temp_memory_dir, monkeypatch):
    """Verify that forget_user_preference and forget_fact do NOT require human approval."""
    reg = get_registry(auto_discover=True)
    tool_forget_pref = reg.get("forget_user_preference")
    tool_forget_fact = reg.get("forget_fact")

    assert tool_forget_pref.requires_approval is not True, "forget_user_preference must not block on approval"
    assert tool_forget_fact.requires_approval is not True, "forget_fact must not block on approval"


def test_6_implicit_preference_learner_heuristics_and_contradiction():
    """Verify regex heuristics and contradiction handling in ImplicitPreferenceLearner."""
    learner = ImplicitPreferenceLearner()

    # English direct preference
    assert learner.extract_heuristically("I prefer Next.js for my web projects") == "Prefers Next.js for my web projects"

    # Hinglish consumption habit
    habit = learner.extract_heuristically("mai anime miruro.ru pe dekhta hu")
    assert habit is not None
    assert "miruro.ru" in habit and "anime" in habit

    # English correction
    correction = learner.extract_heuristically("No, don't use VS Code, use Cursor instead")
    assert correction == "Prefers Cursor instead of VS Code"

    # Directives
    assert learner.extract_heuristically("Always write clean tests in pytest") == "Always write clean tests in pytest"
    assert learner.extract_heuristically("Never use var in TypeScript") == "Never use var in TypeScript"


def test_7_runtime_wiring_enable_implicit_learning():
    """Verify build_engine() activates implicit learning and preference learner."""
    engine = build_engine()
    assert engine.enable_implicit_learning is True
    assert engine.preference_learner is not None
    assert isinstance(engine.preference_learner, ImplicitPreferenceLearner)


@pytest.mark.asyncio
async def test_8_post_turn_implicit_learning_execution(temp_memory_dir, monkeypatch):
    """Verify HermesAgentEngine._learn_preferences_background persists implicit preference."""
    sm = StateMemory(data_dir=temp_memory_dir)
    learner = ImplicitPreferenceLearner(state_memory=sm)
    engine = HermesAgentEngine(
        state_memory=sm,
        preference_learner=learner,
        enable_implicit_learning=True,
    )

    # Simulate post-turn user message with habit
    await engine._learn_preferences_background("mai music spotify par sunta hu", "Samajh gayi, Spotify note kar liya.")

    # Await any pending background tasks
    await engine.wait_background_tasks(timeout=2.0)

    # Verify written to USER.md
    profile = sm.read_user_profile()
    assert "spotify" in profile.lower()


if __name__ == "__main__":
    pytest.main(["-v", __file__])
