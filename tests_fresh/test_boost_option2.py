"""
Makima v2 — Phase 2 (Option 2) Boost Automated Verification Suite.
Verifies all 5 architectural boost enhancements:
1. Parallel Tool Affordance in prompts & tool selection policy.
2. Reasoning Token Budget Floor (4096 min) in openai_compatible & engine.
3. Unicode Stream & Sanitization Guard (NFKD, non-breaking hyphen conversion, stream reconfig).
4. Bounded Filesystem Read Slicing (1-indexed start_line, end_line, max_lines, out-of-bounds error handling).
5. Background Task Strong Reference Tracking (_background_tasks retention across engine & daemon loops).
"""

from __future__ import annotations

import asyncio
import gc
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# Core & Provider imports
from makima.config import BackendConfig
from makima.core.engine import (
    EngineResult,
    HermesAgentEngine,
    reconfigure_standard_streams,
)
from makima.core.prompts import DEFAULT_HERMES_SYSTEM_PROMPT
from makima.core.tool_selection_policy import TOOL_SELECTION_GUIDANCE
from makima.gateway.daemon import GatewayDaemon
from makima.provider.adapters.base import Message, ProviderResponse
from makima.provider.adapters.openai_compatible import OpenAICompatibleProvider
from makima.tools.filesystem import (
    FileOutOfBoundsError,
    get_directory_tree,
    read_file,
    search_files,
    set_workspace_dir,
)


# ===========================================================================
# 1. Parallel Tool Affordance Tests
# ===========================================================================

def test_parallel_tool_affordance_prompt_and_policy() -> None:
    """Verify that both prompt and tool selection guidance instruct parallel execution for independent queries."""
    # 1. Prompts loop rules
    assert "Parallel Tool Affordance:" in DEFAULT_HERMES_SYSTEM_PROMPT
    assert "mutually independent read/query operations" in DEFAULT_HERMES_SYSTEM_PROMPT
    assert "single parallel batch rather than sequential single-tool turns" in DEFAULT_HERMES_SYSTEM_PROMPT

    # 2. Tool selection policy guidance
    assert "Parallel Tool Affordance:" in TOOL_SELECTION_GUIDANCE
    assert "mutually independent read/query operations" in TOOL_SELECTION_GUIDANCE
    assert "single parallel batch rather than sequential single-tool turns" in TOOL_SELECTION_GUIDANCE
    assert "Reserve sequential execution for stateful" in TOOL_SELECTION_GUIDANCE


# ===========================================================================
# 2. Reasoning Token Budget Floor Tests
# ===========================================================================

class TestReasoningTokenBudgetFloor:
    """Verifies effective 4096 completion token floor for reasoning-enabled models."""

    def test_openai_compatible_reasoning_detection(self) -> None:
        # Reasoning models
        reasoning_configs = [
            BackendConfig(name="deepseek", adapter="openai", model="deepseek-reasoner", api_key="test"),
            BackendConfig(name="deepseek_r1", adapter="openai", model="deepseek/deepseek-r1", api_key="test"),
            BackendConfig(name="qwq", adapter="openai", model="qwen/qwq-32b", api_key="test"),
            BackendConfig(name="o1", adapter="openai", model="o1-mini", api_key="test"),
            BackendConfig(name="o3", adapter="openai", model="o3-mini", api_key="test"),
            BackendConfig(name="qwen3_thinking", adapter="openai", model="qwen3-thinking", api_key="test"),
            BackendConfig(name="nemotron", adapter="openai", model="nvidia/nemotron-3.5-lightning:free", api_key="test"),
            BackendConfig(name="nemotron_direct", adapter="openai", model="nemotron-4-340b", api_key="test"),
        ]
        for cfg in reasoning_configs:
            prov = OpenAICompatibleProvider(cfg)
            assert prov._is_reasoning_model() is True, f"Failed for {cfg.model}"

        # Non-reasoning models
        standard_cfg = BackendConfig(name="llama", adapter="openai", model="llama-3.3-70b-versatile", api_key="test")
        prov_std = OpenAICompatibleProvider(standard_cfg)
        assert prov_std._is_reasoning_model() is False
        assert prov_std._is_reasoning_model({"enable_thinking": True}) is True

    def test_openai_compatible_max_tokens_floor(self) -> None:
        reasoning_cfg = BackendConfig(name="r1", adapter="openai", model="deepseek-r1", api_key="test")
        prov_r1 = OpenAICompatibleProvider(reasoning_cfg)

        # When max_tokens is None, reasoning floor elevated to 4096
        assert prov_r1._resolve_effective_max_tokens(None) == 4096
        # When max_tokens < 4096 (e.g. 512), elevated to 4096
        assert prov_r1._resolve_effective_max_tokens(512) == 4096
        # When max_tokens >= 4096, preserved
        assert prov_r1._resolve_effective_max_tokens(8192) == 8192

        # Non-reasoning model
        std_cfg = BackendConfig(name="groq", adapter="openai", model="llama-3.3-70b", api_key="test")
        prov_std = OpenAICompatibleProvider(std_cfg)
        assert prov_std._resolve_effective_max_tokens(None) is None
        assert prov_std._resolve_effective_max_tokens(512) == 512
        assert prov_std._resolve_effective_max_tokens(8192) == 8192

    def test_engine_resolve_effective_max_tokens(self) -> None:
        assert HermesAgentEngine._resolve_effective_max_tokens(None, model_name="deepseek-reasoner") == 4096
        assert HermesAgentEngine._resolve_effective_max_tokens(256, model_name="o3-mini") == 4096
        assert HermesAgentEngine._resolve_effective_max_tokens(10000, model_name="o1-preview") == 10000
        assert HermesAgentEngine._resolve_effective_max_tokens(None, model_name="nvidia/nemotron-3.5-lightning:free") == 4096
        assert HermesAgentEngine._resolve_effective_max_tokens(512, model_name="nemotron-4-340b") == 4096

        # Non-reasoning model without enable_thinking
        assert HermesAgentEngine._resolve_effective_max_tokens(None, model_name="gpt-4o", enable_thinking=False) is None
        assert HermesAgentEngine._resolve_effective_max_tokens(256, model_name="gpt-4o", enable_thinking=False) == 256

        # Non-reasoning model with enable_thinking=True
        assert HermesAgentEngine._resolve_effective_max_tokens(None, model_name="gpt-4o", enable_thinking=True) == 4096
        assert HermesAgentEngine._resolve_effective_max_tokens(256, model_name="gpt-4o", enable_thinking=True) == 4096

    @pytest.mark.asyncio
    async def test_openai_compatible_generate_and_stream_inject_token_floor(self) -> None:
        cfg = BackendConfig(name="deepseek", adapter="openai", model="deepseek-reasoner", api_key="dummy_key")
        prov = OpenAICompatibleProvider(cfg)

        mock_resp = MagicMock()
        mock_choice = MagicMock()
        mock_choice.message = MagicMock(content="Reasoned solution", tool_calls=None)
        mock_choice.finish_reason = "stop"
        mock_resp.choices = [mock_choice]
        mock_resp.usage = None

        captured_kwargs: Dict[str, Any] = {}

        async def fake_create(**kwargs: Any) -> Any:
            captured_kwargs.update(kwargs)
            return mock_resp

        mock_client = MagicMock()
        mock_client.chat.completions.create = AsyncMock(side_effect=fake_create)
        prov._client = mock_client

        # Call generate with unspecified max_tokens (None)
        await prov.generate(messages=[Message(role="user", content="Hello")])
        assert captured_kwargs.get("max_tokens") == 4096

        # Call generate with too-low max_tokens (200)
        captured_kwargs.clear()
        await prov.generate(messages=[Message(role="user", content="Hello")], max_tokens=200)
        assert captured_kwargs.get("max_tokens") == 4096

        # Call generate with sufficient max_tokens (8192)
        captured_kwargs.clear()
        await prov.generate(messages=[Message(role="user", content="Hello")], max_tokens=8192)
        assert captured_kwargs.get("max_tokens") == 8192


# ===========================================================================
# 3. Unicode Stream & Sanitization Guard Tests
# ===========================================================================

class TestUnicodeStreamAndSanitizationGuard:
    """Verifies NFKD normalization, non-breaking hyphen conversion, and safe stream reconfiguration."""

    def test_sanitize_unicode_typographic_hyphens_and_glyphs(self) -> None:
        # Non-breaking hyphen \u2011
        text_with_nbh = "makima\u2011agent\u2011v2"
        sanitized = HermesAgentEngine._sanitize_unicode(text_with_nbh)
        assert sanitized == "makima-agent-v2"
        assert "\u2011" not in sanitized
        assert "\u2010" not in sanitized

        # Standard unicode hyphen \u2010
        text_with_hyphen = "step\u2010by\u2010step"
        assert HermesAgentEngine._sanitize_unicode(text_with_hyphen) == "step-by-step"

        # Non-breaking space \u00a0 under NFKD normalizes to space
        text_with_nbsp = "price:\u00a0₹49,999"
        assert HermesAgentEngine._sanitize_unicode(text_with_nbsp) == "price: ₹49,999"

        # Ligatures decompose under NFKD (e.g. \ufb01 'fi')
        text_ligature = "ﬁle"
        assert HermesAgentEngine._sanitize_unicode(text_ligature) == "file"

        # Edge cases: empty and none
        assert HermesAgentEngine._sanitize_unicode("") == ""
        assert HermesAgentEngine._sanitize_unicode(None) == ""

    def test_reconfigure_standard_streams_safety(self) -> None:
        # Safe execution on current platform
        reconfigure_standard_streams()

        # Mocked streams with reconfigure
        mock_stdout = MagicMock()
        mock_stdout.reconfigure = MagicMock()
        mock_stderr = MagicMock()
        mock_stderr.reconfigure = MagicMock(side_effect=Exception("Simulated stream error"))

        with patch("sys.stdout", mock_stdout), patch("sys.stderr", mock_stderr):
            reconfigure_standard_streams()
            mock_stdout.reconfigure.assert_called_once_with(encoding="utf-8", errors="replace")

    @pytest.mark.asyncio
    async def test_engine_run_sanitizes_unicode_output(self) -> None:
        mock_router = MagicMock()
        resp = ProviderResponse(
            content="Yukino response: option\u2011A is valid\u2010checked.\u00a0Done.",
            model="hermes-test",
            finish_reason="stop",
        )
        mock_router.execute_with_fallback = AsyncMock(return_value=resp)

        engine = HermesAgentEngine(router=mock_router)
        res = await engine.run(prompt="Test prompt")

        assert "option-A" in res.content
        assert "valid-checked" in res.content
        assert "\u2011" not in res.content
        assert "\u2010" not in res.content
        assert "\u00a0" not in res.content


# ===========================================================================
# 4. Bounded Filesystem Read Slicing Tests
# ===========================================================================

class TestBoundedFilesystemReadSlicing:
    """Verifies 1-indexed bounded slicing in read_file and out-of-bounds error handling."""

    @pytest.fixture(autouse=True)
    def setup_sandbox(self, tmp_path: Path):
        set_workspace_dir(tmp_path)
        yield
        set_workspace_dir(None)

    def test_read_file_full_content_and_backwards_compatibility(self, tmp_path: Path) -> None:
        sample_path = tmp_path / "sample.txt"
        sample_path.write_text("line 1\nline 2\nline 3\nline 4\nline 5", encoding="utf-8", newline="\n")

        # Full read without slice arguments
        full = read_file("sample.txt")
        assert full == "line 1\nline 2\nline 3\nline 4\nline 5"

        # Explicit encoding parameter
        full_enc = read_file("sample.txt", encoding="utf-8")
        assert full_enc == "line 1\nline 2\nline 3\nline 4\nline 5"

        # Positional integer compatibility read_file(path, 2, 4)
        pos_sliced = read_file("sample.txt", 2, 4)  # type: ignore[arg-type]
        assert pos_sliced == "line 2\nline 3\nline 4\n"

    def test_read_file_bounded_slices(self, tmp_path: Path) -> None:
        lines = [f"line {i}" for i in range(1, 11)]
        (tmp_path / "ten_lines.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

        # 1-indexed range [1, 3]
        s1 = read_file("ten_lines.txt", start_line=1, end_line=3)
        assert s1 == "line 1\nline 2\nline 3\n"

        # Middle range [4, 7]
        s2 = read_file("ten_lines.txt", start_line=4, end_line=7)
        assert s2 == "line 4\nline 5\nline 6\nline 7\n"

        # Slicing with max_lines
        s3 = read_file("ten_lines.txt", start_line=3, max_lines=4)
        assert s3 == "line 3\nline 4\nline 5\nline 6\n"

        # max_lines starting from default line 1
        s4 = read_file("ten_lines.txt", max_lines=2)
        assert s4 == "line 1\nline 2\n"

        # max_lines=0 returns empty string
        s5 = read_file("ten_lines.txt", max_lines=0)
        assert s5 == ""

        # Single line slice [5, 5]
        s6 = read_file("ten_lines.txt", start_line=5, end_line=5)
        assert s6 == "line 5\n"

    def test_read_file_out_of_bounds_errors(self, tmp_path: Path) -> None:
        (tmp_path / "five_lines.txt").write_text("l1\nl2\nl3\nl4\nl5\n", encoding="utf-8", newline="\n")

        # start_line < 1
        with pytest.raises(FileOutOfBoundsError):
            read_file("five_lines.txt", start_line=0)
        assert issubclass(FileOutOfBoundsError, (IndexError, ValueError))

        # end_line < 1
        with pytest.raises(FileOutOfBoundsError):
            read_file("five_lines.txt", end_line=0)

        # max_lines < 0
        with pytest.raises(FileOutOfBoundsError):
            read_file("five_lines.txt", max_lines=-5)

        # start_line > end_line
        with pytest.raises(FileOutOfBoundsError):
            read_file("five_lines.txt", start_line=4, end_line=2)

        # start_line > total_lines
        with pytest.raises(FileOutOfBoundsError) as exc_info:
            read_file("five_lines.txt", start_line=10)
        assert "out of bounds" in str(exc_info.value)

        # end_line > total_lines
        with pytest.raises(FileOutOfBoundsError) as exc_info2:
            read_file("five_lines.txt", start_line=1, end_line=10)
        assert "out of bounds" in str(exc_info2.value)

    def test_read_file_empty_file_handling(self, tmp_path: Path) -> None:
        (tmp_path / "empty.txt").write_text("", encoding="utf-8")

        # Full read of empty file returns empty string
        assert read_file("empty.txt") == ""

        # Reading line 1 of empty file returns empty string
        assert read_file("empty.txt", start_line=1, end_line=1) == ""

        # max_lines on empty file returns empty string
        assert read_file("empty.txt", max_lines=5) == ""

        # Reading line 2 of empty file raises FileOutOfBoundsError
        with pytest.raises(FileOutOfBoundsError):
            read_file("empty.txt", start_line=2)

        # end_line > 1 on empty file raises FileOutOfBoundsError
        with pytest.raises(FileOutOfBoundsError):
            read_file("empty.txt", end_line=10)

        with pytest.raises(FileOutOfBoundsError):
            read_file("empty.txt", start_line=1, end_line=10)

        with pytest.raises(FileOutOfBoundsError):
            read_file("empty.txt", end_line=2)

    def test_get_directory_tree_and_search_files(self, tmp_path: Path) -> None:
        sub = tmp_path / "sub"
        sub.mkdir()
        (sub / "hello.py").write_text("def hello():\n    return 'world'\n", encoding="utf-8")
        (tmp_path / "root.txt").write_text("root file\n", encoding="utf-8")

        # Directory tree generation
        tree = get_directory_tree(".")
        assert "sub/" in tree
        assert "hello.py" in tree
        assert "root.txt" in tree

        # Non-existent directory raises FileNotFoundError
        with pytest.raises(FileNotFoundError):
            get_directory_tree("non_existent_folder")

        # Target path pointing to a file raises NotADirectoryError
        with pytest.raises(NotADirectoryError):
            get_directory_tree("root.txt")

        # search_files finds matching pattern
        matches = search_files(query="return 'world'", path=".")
        assert len(matches) == 1
        assert matches[0]["file"] == "sub/hello.py"
        assert matches[0]["line"] == 2


# ===========================================================================
# 5. Background Task Strong Reference Tracking Tests
# ===========================================================================

class TestBackgroundTaskStrongReferenceTracking:
    """Verifies that all background tasks are strongly referenced in _background_tasks to prevent GC termination."""

    @pytest.mark.asyncio
    async def test_engine_create_background_task_retains_reference(self) -> None:
        mock_router = MagicMock()
        engine = HermesAgentEngine(router=mock_router)

        completed = False

        async def worker():
            nonlocal completed
            await asyncio.sleep(0.05)
            completed = True

        task = engine.create_background_task(worker(), name="test_engine_worker")
        assert task in engine._background_tasks
        assert not task.done()

        # Trigger garbage collection aggressively
        gc.collect()

        # Wait for task completion
        await engine.wait_background_tasks(timeout=2.0)
        assert completed is True
        assert task not in engine._background_tasks

    @pytest.mark.asyncio
    async def test_gateway_daemon_create_background_task_and_stop_drain(self) -> None:
        daemon = GatewayDaemon()
        assert hasattr(daemon, "_background_tasks")
        assert isinstance(daemon._background_tasks, set)

        executed_steps: List[str] = []

        async def long_daemon_task():
            try:
                executed_steps.append("started")
                await asyncio.sleep(10.0)
                executed_steps.append("finished")
            except asyncio.CancelledError:
                executed_steps.append("cancelled")
                raise

        task = daemon.create_background_task(long_daemon_task(), name="long_daemon_job")
        assert task in daemon._background_tasks
        await asyncio.sleep(0.02)
        assert "started" in executed_steps

        # Stop daemon should cleanly drain and cancel background tasks without unhandled exceptions
        await daemon.stop()
        assert "cancelled" in executed_steps
        assert len(daemon._background_tasks) == 0

    def test_websocket_endpoints_track_background_tasks(self) -> None:
        from makima.api import voice_ws, ws

        assert hasattr(ws, "_background_tasks")
        assert isinstance(ws._background_tasks, set)

        assert hasattr(voice_ws, "_background_tasks")
        assert isinstance(voice_ws._background_tasks, set)


# ===========================================================================
# 6. Full Engine Integration Verification
# ===========================================================================

@pytest.mark.asyncio
async def test_engine_run_integrates_token_floor_and_sanitization() -> None:
    """End-to-end run test checking reasoning token floor propagation and unicode sanitization."""
    mock_router = MagicMock()
    captured_kwargs: Dict[str, Any] = {}

    async def fake_execute(**kwargs: Any) -> ProviderResponse:
        captured_kwargs.update(kwargs)
        return ProviderResponse(
            content="Final answer: non\u2011breaking hyphens converted successfully.",
            model="hermes-agent",
            finish_reason="stop",
        )

    mock_router.execute_with_fallback = AsyncMock(side_effect=fake_execute)

    engine = HermesAgentEngine(router=mock_router)
    result: EngineResult = await engine.run(
        prompt="Explain step by step how to build a distributed system",
        thinking_mode="on",
        max_tokens=256,  # Should be elevated to at least 4096 by reasoning floor
    )

    # 1. Verify reasoning token floor was passed to router
    assert captured_kwargs.get("max_tokens") == 4096

    # 2. Verify unicode sanitization occurred on output
    assert "non-breaking" in result.content
    assert "\u2011" not in result.content
    assert result.completed is True
