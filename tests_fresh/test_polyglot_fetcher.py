"""
Makima v2 — Polyglot Web Fetcher End-to-End Test Suite.
Verifies integration between Python Brain and Node.js Web Worker.
"""

import pytest
from makima.tools.browser.fetcher import fetch_web_page, execute_node_fetcher
from makima.tools.web_search import fetch_page
from makima.tools.registry import get_registry


@pytest.mark.asyncio
async def test_node_fetcher_standalone_bridge():
    """Verifies execute_node_fetcher legacy bridge routes safely through the protected Python fetcher."""
    res = await execute_node_fetcher(
        url="https://example.com",
        extract_text=True,
        max_length=2000,
    )
    assert res is not None, "Fetcher bridge returned None"
    assert res["success"] is True
    assert res["status_code"] == 200
    assert "Example Domain" in res["title"]
    assert "documentation examples" in res["text"].lower()
    assert res["length"] > 0
    assert res["error"] is None

    blocked = await execute_node_fetcher(url="http://127.0.0.1:8080/secret")
    assert blocked is not None
    assert blocked["success"] is False
    assert "non-public" in blocked["error"].lower() or "blocked" in blocked["error"].lower()


@pytest.mark.asyncio
async def test_fetch_web_page_live_integration():
    """Verifies fetch_web_page tool through Makima's tool interface."""
    res = await fetch_web_page(url="example.com", extract_text=True)
    assert res["success"] is True
    assert res["status_code"] == 200
    assert "Example Domain" in res["title"]
    assert "example" in res["url"].lower()
    assert res["length"] > 0
    assert res["error"] is None


@pytest.mark.asyncio
async def test_fetch_web_page_truncation():
    """Verifies max_length truncation across the polyglot boundary."""
    res = await fetch_web_page(url="https://example.com", max_length=50)
    assert res["success"] is True
    assert res["truncated"] is True
    assert len(res["text"]) <= 120
    assert "truncated" in res["text"].lower()


@pytest.mark.asyncio
async def test_fetch_web_page_empty_and_invalid_urls():
    """Verifies defensive error handling for bad inputs."""
    res_empty = await fetch_web_page(url="")
    assert res_empty["success"] is False
    assert "empty" in res_empty["error"].lower()

    res_whitespace = await fetch_web_page(url="   ")
    assert res_whitespace["success"] is False
    assert "empty" in res_whitespace["error"].lower()


@pytest.mark.asyncio
async def test_fetch_page_canonical_delegation():
    """Verifies that canonical fetch_page in web_search fetches and extracts clean content."""
    res = await fetch_page(url="https://example.com", extract_text=True, max_chars=500)
    assert res["success"] is True
    assert res["status_code"] == 200
    assert "Example Domain" in res["title"]
    assert res["length"] > 0


@pytest.mark.asyncio
async def test_tool_registry_polyglot_discovery_and_execution():
    """Verifies ToolRegistry auto-discovery and sandboxed execution of fetch_web_page."""
    reg = get_registry()
    tool = reg.get("fetch_web_page")
    assert tool is not None, "fetch_web_page not registered in ToolRegistry!"
    assert "browser" in tool.tags or "web" in tool.tags

    # Execute via ToolRegistry
    result = await reg.execute("fetch_web_page", {"url": "https://example.com", "max_length": 500})
    assert result["success"] is True
    assert result["status_code"] == 200
    assert "Example Domain" in result["title"]
