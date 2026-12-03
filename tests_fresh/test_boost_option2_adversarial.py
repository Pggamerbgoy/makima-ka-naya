"""
Makima v2 — Phase 2 (Option 2) Boost Adversarial & Edge-Case Verification Suite.
Deep adversarial stress-testing across:
1. Mixed CRLF/LF line slicing, non-newline EOF, Indic unicode text, directory traversal in read_file.
2. Case-insensitive reasoning model token floor enforcement across generate() and stream().
3. Stress testing Unicode sanitization across Devanagari, markdown codeblocks, and JSON strings.
4. Concurrency stress testing on background task tracking with aggressive gc.collect() loops and error handling.
"""

from __future__ import annotations

import asyncio
import gc
from pathlib import Path
from typing import Any, Dict
from unittest.mock import AsyncMock, MagicMock

import pytest

from makima.config import BackendConfig
from makima.core.engine import HermesAgentEngine
from makima.gateway.daemon import GatewayDaemon
from makima.provider.adapters.base import Message
from makima.provider.adapters.openai_compatible import OpenAICompatibleProvider
from makima.tools.filesystem import (
    BoundaryTraversalError,
    FileOutOfBoundsError,
    read_file,
    set_workspace_dir,
)


# ===========================================================================
# 1. Adversarial Slicing & File Boundary Tests
# ===========================================================================

class TestAdversarialFilesystemSlicing:
    @pytest.fixture(autouse=True)
    def setup_sandbox(self, tmp_path: Path):
        set_workspace_dir(tmp_path)
        yield
        set_workspace_dir(None)

    def test_read_file_mixed_crlf_lf_and_no_trailing_newline(self, tmp_path: Path) -> None:
        mixed_content = "line 1\r\nline 2\nline 3\r\nline 4"
        (tmp_path / "mixed.txt").write_bytes(mixed_content.encode("utf-8"))

        # Read middle slice lines 2 to 3
        res = read_file("mixed.txt", start_line=2, end_line=3)
        assert "line 2\n" in res
        assert "line 3" in res

        # Read last line (which has no trailing newline)
        last = read_file("mixed.txt", start_line=4, end_line=4)
        assert last == "line 4"

    def test_read_file_indic_unicode_content(self, tmp_path: Path) -> None:
        hindi_content = "पहली पंक्ति\nदूसरी पंक्ति\nतीसरी पंक्ति\n"
        (tmp_path / "hindi.txt").write_text(hindi_content, encoding="utf-8", newline="\n")

        res = read_file("hindi.txt", start_line=2, end_line=2)
        assert res == "दूसरी पंक्ति\n"

    def test_read_file_max_lines_exceeding_total_lines(self, tmp_path: Path) -> None:
        (tmp_path / "three.txt").write_text("a\nb\nc\n", encoding="utf-8", newline="\n")

        # Requesting max_lines=100 from line 2 should gracefully return up to end of file (lines 2 and 3)
        res = read_file("three.txt", start_line=2, max_lines=100)
        assert res == "b\nc\n"

        # max_lines=100 from line 1
        res1 = read_file("three.txt", max_lines=100)
        assert res1 == "a\nb\nc\n"

    def test_read_file_boundary_traversal_rejection(self, tmp_path: Path) -> None:
        with pytest.raises(BoundaryTraversalError):
            read_file("../../outside.txt")

    def test_read_file_streaming_large_line_count(self, tmp_path: Path) -> None:
        # Create a file with 10,000 lines
        large_path = tmp_path / "large_file.txt"
        with open(large_path, "w", encoding="utf-8", newline="\n") as f:
            for i in range(1, 10001):
                f.write(f"Line {i:05d}: some payload content here\n")

        # Read middle bounded slice [5000, 5003]
        sliced = read_file("large_file.txt", start_line=5000, end_line=5003)
        expected = (
            "Line 05000: some payload content here\n"
            "Line 05001: some payload content here\n"
            "Line 05002: some payload content here\n"
            "Line 05003: some payload content here\n"
        )
        assert sliced == expected

        # Read with max_lines from line 9998
        tail_slice = read_file("large_file.txt", start_line=9998, max_lines=2)
        assert tail_slice == (
            "Line 09998: some payload content here\n"
            "Line 09999: some payload content here\n"
        )

        # Out-of-bounds start line on large file
        with pytest.raises(FileOutOfBoundsError):
            read_file("large_file.txt", start_line=10001)

        # Out-of-bounds end line on large file
        with pytest.raises(FileOutOfBoundsError):
            read_file("large_file.txt", start_line=1, end_line=10005)


# ===========================================================================
# 2. Adversarial Reasoning Token Floor Tests
# ===========================================================================

class TestAdversarialReasoningTokenFloor:
    def test_case_insensitive_and_prefix_model_detection(self) -> None:
        models = [
            "DEEPSEEK-REASONER",
            "DeepSeek/DeepSeek-R1",
            "openai/O1-MINI",
            "openai/O3-MINI",
            "QWEN/QWQ-32B",
            "custom-provider/gpt-oss-reasoning",
            "qwen3-72b-thinking",
            "NVIDIA/NEMOTRON-3.5-LIGHTNING:FREE",
            "nemotron-4-340b-instruct",
        ]
        for m in models:
            cfg = BackendConfig(name="test", adapter="openai", model=m, api_key="dummy")
            prov = OpenAICompatibleProvider(cfg)
            assert prov._is_reasoning_model() is True, f"Failed detection for {m}"
            assert prov._resolve_effective_max_tokens(None) == 4096
            assert prov._resolve_effective_max_tokens(10) == 4096

    @pytest.mark.asyncio
    async def test_openai_compatible_stream_injects_token_floor(self) -> None:
        cfg = BackendConfig(name="deepseek", adapter="openai", model="deepseek-reasoner", api_key="dummy")
        prov = OpenAICompatibleProvider(cfg)

        captured_kwargs: Dict[str, Any] = {}

        async def fake_stream_generator():
            chunk = MagicMock()
            chunk.choices = [MagicMock(delta=MagicMock(content="chunk1", tool_calls=None), finish_reason=None)]
            chunk.usage = None
            yield chunk

        mock_client = MagicMock()

        async def fake_create(**kwargs: Any) -> Any:
            captured_kwargs.update(kwargs)
            return fake_stream_generator()

        mock_client.chat.completions.create = AsyncMock(side_effect=fake_create)
        prov._client = mock_client

        # Call stream with max_tokens=150 (< 4096)
        chunks = []
        async for c in prov.stream(messages=[Message(role="user", content="Test")], max_tokens=150):
            chunks.append(c)

        assert captured_kwargs.get("max_tokens") == 4096
        assert len(chunks) > 0


# ===========================================================================
# 3. Adversarial Unicode Sanitization Tests
# ===========================================================================

class TestAdversarialUnicodeSanitization:
    def test_chained_and_mixed_hyphens_with_devanagari_and_json(self) -> None:
        text = '{"status": "ok\u2011pass", "query": "लॉगिन\u2011फॉर्म\u2010चेक\u00a0करना"}'
        sanitized = HermesAgentEngine._sanitize_unicode(text)

        assert "\u2011" not in sanitized
        assert "\u2010" not in sanitized
        assert "\u00a0" not in sanitized
        assert "ok-pass" in sanitized
        assert "लॉगिन-फॉर्म-चेक करना" in sanitized

    def test_markdown_code_block_preservation_with_hyphens(self) -> None:
        code_text = "Here is the code:\n```bash\ngit commit \u2011m 'fix\u2011typo'\n```"
        sanitized = HermesAgentEngine._sanitize_unicode(code_text)

        assert "git commit -m 'fix-typo'" in sanitized
        assert "\u2011" not in sanitized

    def test_all_typographic_dashes_and_zero_width_chars(self) -> None:
        # figure dash \u2012, en-dash \u2013, em-dash \u2014, horizontal bar \u2015, minus \u2212, fullwidth \uff0d
        # zero-width space \u200b, BOM \ufeff
        text = "range: 10\u201320, item\u2014desc, fig\u2012num, bar\u2015test, minus\u22125, wide\uff0dhyphen\u200bhidden\ufeffdone"
        sanitized = HermesAgentEngine._sanitize_unicode(text)

        assert "10-20" in sanitized
        assert "item-desc" in sanitized
        assert "fig-num" in sanitized
        assert "bar-test" in sanitized
        assert "minus-5" in sanitized
        assert "wide-hyphen" in sanitized
        assert "hiddendone" in sanitized
        assert "\u200b" not in sanitized
        assert "\ufeff" not in sanitized


# ===========================================================================
# 4. Stress Testing Background Task Strong Reference Tracking
# ===========================================================================

class TestAdversarialBackgroundTaskTracking:
    @pytest.mark.asyncio
    async def test_engine_50_concurrent_tasks_gc_stress(self) -> None:
        mock_router = MagicMock()
        engine = HermesAgentEngine(router=mock_router)

        counter = 0
        task_lock = asyncio.Lock()

        async def worker_task(idx: int):
            nonlocal counter
            await asyncio.sleep(0.01 + (idx % 5) * 0.005)
            async with task_lock:
                counter += 1

        # Spawn 50 background tasks
        tasks = []
        for i in range(50):
            t = engine.create_background_task(worker_task(i), name=f"stress_{i}")
            tasks.append(t)

        assert len(engine._background_tasks) == 50

        # Repeatedly force aggressive Python garbage collection while tasks are in flight
        for _ in range(5):
            gc.collect()
            await asyncio.sleep(0.01)

        await engine.wait_background_tasks(timeout=5.0)

        assert counter == 50
        assert len(engine._background_tasks) == 0

    @pytest.mark.asyncio
    async def test_engine_background_task_exception_resilience(self) -> None:
        mock_router = MagicMock()
        engine = HermesAgentEngine(router=mock_router)

        async def failing_worker():
            await asyncio.sleep(0.01)
            raise RuntimeError("Background worker intentional failure")

        task = engine.create_background_task(failing_worker(), name="failing_task")
        assert task in engine._background_tasks

        # Let task fail
        await asyncio.sleep(0.03)

        # Confirm task is done and removed from _background_tasks set even on exception
        assert task.done()
        assert task not in engine._background_tasks
        # Confirm task raised the exception when inspected
        with pytest.raises(RuntimeError):
            task.result()

    @pytest.mark.asyncio
    async def test_gateway_daemon_50_concurrent_tasks_drain(self) -> None:
        daemon = GatewayDaemon()
        executed_count = 0
        cancelled_count = 0
        lock = asyncio.Lock()

        async def daemon_worker():
            nonlocal executed_count, cancelled_count
            async with lock:
                executed_count += 1
            try:
                await asyncio.sleep(30.0)
            except asyncio.CancelledError:
                async with lock:
                    cancelled_count += 1
                raise

        for i in range(50):
            daemon.create_background_task(daemon_worker(), name=f"daemon_worker_{i}")

        assert len(daemon._background_tasks) == 50
        await asyncio.sleep(0.02)
        assert executed_count == 50

        # Stop daemon
        await daemon.stop()
        assert cancelled_count == 50
        assert len(daemon._background_tasks) == 0
