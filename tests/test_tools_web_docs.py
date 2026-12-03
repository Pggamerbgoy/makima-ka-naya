"""Consolidated offline tests for documents, PDF/MarkItDown, web search, browser, and media tools.

Replaces:
  - tests/verify_documents.py
  - tests/verify_markitdown.py
  - tests/test_pdf_tools.py
  - tests/live/verify_web_search.py (offline/mocked portions + security/edge regressions)
  - tests/live/verify_browser.py (offline/mocked portions + URL/allowlist validation)
  - tests/live/verify_media_player.py (mocked YoutubeSearch + offline Spotify/validation)
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import docx
import httpx
import openpyxl
import pypdf
import pytest
from starlette.testclient import TestClient

from makima.api.app import create_app
from makima.tools import get_registry, reset_registry
from makima.tools.browser import browse_page, browser_interact, fetch_web_page, search_web
from makima.tools.browser.automation import BrowserController
from makima.tools.documents import (
    convert_docx_to_pdf,
    create_excel_sheet,
    create_pdf_document,
    create_powerpoint,
    create_word_document,
    read_document,
    read_excel_sheet,
    read_powerpoint,
    read_word_document,
)
from makima.tools.filesystem.safe_io import BoundaryTraversalError, set_workspace_dir
from makima.tools.media import play_song
from makima.tools.media.play_song import _play_youtube
from makima.tools.web_search import (
    _fetch_ddg_instant_answer,
    _fetch_wiki_summary,
    _search_bing,
    _search_ddg_html,
    _search_hackernews,
    fetch_page,
    web_search,
)


@pytest.fixture
def isolated_doc_workspace(tmp_path: Path):
    set_workspace_dir(tmp_path.resolve())
    try:
        yield tmp_path.resolve()
    finally:
        set_workspace_dir(None)


@pytest.fixture(autouse=True)
def _restore_registry():
    yield
    reset_registry()


# ---------------------------------------------------------------------------
# 1. Office Documents & Boundary Clamping (verify_documents)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_excel_word_powerpoint_and_registry(isolated_doc_workspace: Path) -> None:
    tmp_dir = isolated_doc_workspace

    # Excel
    headers = ["ID", "Product Name", "Category", "Unit Price", "Stock Qty", "Last Updated"]
    rows = [
        [101, "Neural Processor A1", "Hardware", 1250.50, 45, date(2026, 1, 15)],
        [102, "Vision Sensor Pro", "Sensors", 420.00, 120, date(2026, 2, 1)],
        [103, "Makima Core License", "Software", 8900.00, 10, date(2026, 3, 10)],
    ]
    res_xl = create_excel_sheet("finance/products.xlsx", headers=headers, rows=rows, sheet_title="Inventory Q1")
    assert res_xl["status"] == "success" and res_xl["rows_count"] == 3 and res_xl["columns_count"] == 6
    assert (tmp_dir / "finance" / "products.xlsx").is_file() and res_xl["file_size_bytes"] > 0

    read_xl = read_excel_sheet("finance/products.xlsx", sheet_title="Inventory Q1")
    assert read_xl["headers"] == headers and len(read_xl["rows"]) == 3
    assert read_xl["rows"][0]["Product Name"] == "Neural Processor A1"
    assert len(read_excel_sheet("finance/products.xlsx", max_rows=1)["rows"]) == 1

    # Word
    sections = [
        {"heading": "Executive Overview", "level": 1, "text": "Makima v2 autonomous assistant."},
        {"heading": "Core Capabilities", "level": 2, "bullets": ["Hermes while-loop", "Workspace clamping"]},
        {
            "heading": "Performance Metrics",
            "level": 2,
            "table": {
                "headers": ["Metric", "v1 Baseline", "v2 Hermes", "Improvement"],
                "rows": [["Cold Start Latency", "1200ms", "140ms", "8.5x faster"]],
            },
        },
    ]
    res_doc = create_word_document("docs/architecture_spec.docx", title="Makima Architecture Specification", sections=sections)
    assert res_doc["status"] == "success" and res_doc["sections_count"] == 3 and res_doc["tables_count"] == 1
    assert (tmp_dir / "docs" / "architecture_spec.docx").is_file()

    read_doc = read_word_document("docs/architecture_spec.docx")
    assert len(read_doc["paragraphs"]) > 0 and len(read_doc["tables"]) == 1
    assert read_doc["tables"][0]["rows"][0][0] == "Cold Start Latency"
    md = read_doc["markdown"]
    assert "# Makima Architecture Specification" in md
    assert "- Hermes while-loop" in md
    assert "| Metric | v1 Baseline | v2 Hermes | Improvement |" in md

    # PowerPoint
    slides_content = [
        {"title": "Autonomous Execution", "bullets": ["Tool calling loops"], "notes": "Emphasize convergence."},
        {"title": "Zero-Cost Ecosystem", "bullets": ["Ollama local models"], "notes": "Zero cost guarantee."},
    ]
    res_ppt = create_powerpoint("slides/deck.pptx", title="Makima v2 Launch", subtitle="Architecture", slides=slides_content)
    assert res_ppt["status"] == "success" and res_ppt["slides_count"] == 3
    assert (tmp_dir / "slides" / "deck.pptx").is_file()

    read_ppt = read_powerpoint("slides/deck.pptx")
    assert read_ppt["slides_count"] == 3
    assert read_ppt["slides"][0]["title"] == "Makima v2 Launch"
    assert "Emphasize convergence." in read_ppt["slides"][1]["notes"]
    assert any("Ollama local models" in c for c in read_ppt["slides"][2]["contents"])

    # Boundary clamping
    for evil in ("../escape.xlsx", "../../outside.docx", os.path.abspath(str(tmp_dir.parent / "escape.xlsx"))):
        for fn in (
            lambda p=evil: create_excel_sheet(p, ["Col"], [["Val"]]),
            lambda p=evil: read_excel_sheet(p),
            lambda p=evil: create_word_document(p, "Title", [{"text": "evil"}]),
            lambda p=evil: read_word_document(p),
            lambda p=evil: create_powerpoint(p, "Title"),
            lambda p=evil: read_powerpoint(p),
        ):
            with pytest.raises((BoundaryTraversalError, PermissionError)):
                fn()

    # ToolRegistry schemas + execution
    reg = get_registry(auto_discover=True)
    for t_name in ("create_excel_sheet", "read_excel_sheet", "create_word_document", "read_word_document", "create_powerpoint", "read_powerpoint"):
        assert t_name in reg
        assert reg[t_name].to_schema()["function"]["name"] == t_name
        assert reg[t_name].to_schema(format="gemini")["name"] == t_name

    dyn_res = await reg.execute(
        "create_excel_sheet",
        {"file_path": "dyn/dynamic_sheet.xlsx", "headers": ["Metric", "Score"], "rows": [["Accuracy", 0.99]], "sheet_title": "Eval"},
    )
    assert dyn_res["status"] == "success" and (tmp_dir / "dyn" / "dynamic_sheet.xlsx").is_file()


# ---------------------------------------------------------------------------
# 2. Universal Document Ingestion / MarkItDown & PDF (verify_markitdown, test_pdf_tools)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_markitdown_multi_format_truncation_security_and_registry(isolated_doc_workspace: Path) -> None:
    tmp_dir = isolated_doc_workspace

    # CSV
    csv_path = tmp_dir / "data" / "employees.csv"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    csv_path.write_text("Name,Role,Department\nAlice,AI Engineer,Core\n", encoding="utf-8")
    res_csv = read_document(str(csv_path))
    assert res_csv["status"] == "success" and res_csv["format"] == ".csv" and "|" in res_csv["markdown"]

    # TXT
    txt_path = tmp_dir / "notes.txt"
    txt_path.write_text("# Project Notes\n- Point 1", encoding="utf-8")
    res_txt = read_document(str(txt_path))
    assert res_txt["format"] == ".txt" and "Project Notes" in res_txt["markdown"]

    # DOCX
    doc_path = tmp_dir / "spec.docx"
    doc = docx.Document()
    doc.add_heading("Architecture Spec", level=1)
    doc.add_paragraph("MarkItDown extraction.")
    doc.save(str(doc_path))
    assert "Architecture Spec" in read_document(str(doc_path))["markdown"]

    # PDF via native generator (valid xref/text extraction)
    pdf_out = tmp_dir / "whitepaper.pdf"
    create_pdf_document(
        file_path="whitepaper.pdf",
        title="Universal Ingestion Paper",
        sections=[{"heading": "Intro", "text": "Hello from Universal Document Ingestion!"}],
    )
    res_pdf = read_document(str(pdf_out))
    assert res_pdf["status"] == "success" and res_pdf["format"] == ".pdf"
    assert "Universal" in res_pdf["markdown"]

    # XLSX
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Financials"
    ws.append(["Quarter", "Revenue"])
    ws.append(["Q1 2026", "$150,000"])
    xlsx_path = tmp_dir / "financials.xlsx"
    wb.save(str(xlsx_path))
    assert "Revenue" in read_document(str(xlsx_path))["markdown"]

    # HTML
    html_path = tmp_dir / "index.html"
    html_path.write_text("<html><body><h1>Deployment Guide</h1></body></html>", encoding="utf-8")
    assert "Deployment Guide" in read_document(str(html_path))["markdown"]

    # Truncation
    long_path = tmp_dir / "long.txt"
    long_path.write_text("A" * 500, encoding="utf-8")
    trunc = read_document(str(long_path), max_chars=100)
    assert trunc["truncated"] is True and trunc["char_count"] == 100 and trunc["total_chars"] == 500

    # Security + missing file
    with pytest.raises((BoundaryTraversalError, PermissionError)):
        read_document(r"C:\Windows\System32\drivers\etc\hosts")
    with pytest.raises(FileNotFoundError):
        read_document(str(tmp_dir / "missing.pdf"))

    # Registry
    reset_registry()
    reg = get_registry(auto_discover=True)
    assert reg.has("read_document") and "documents" in reg.get("read_document").tags
    dyn = await reg.execute("read_document", {"file_path": str(txt_path)})
    assert dyn["status"] == "success" and "Project Notes" in dyn["markdown"]


def test_pdf_creation_conversion_and_workspace_endpoint(isolated_doc_workspace: Path) -> None:
    tmp_path = isolated_doc_workspace

    res = create_pdf_document(
        file_path="test_doc.pdf",
        title="Test Native PDF Document",
        sections=[
            {"heading": "Introduction", "level": 1, "text": "Native PDF body.", "bullets": ["B1", "B2"]},
            {"heading": "Table", "level": 2, "table": {"headers": ["Item", "Status"], "rows": [["Task A", "Complete"]]}},
        ],
    )
    assert res["status"] == "created"
    reader = pypdf.PdfReader(str(tmp_path / "test_doc.pdf"))
    assert "Test Native PDF Document" in reader.pages[0].extract_text()

    create_word_document(file_path="sample.docx", title="Word Sample Document", sections=[{"heading": "S1", "text": "Body"}])
    conv = convert_docx_to_pdf(docx_path="sample.docx", pdf_path="converted.pdf")
    assert conv["status"] == "converted"
    assert "Word Sample Document" in pypdf.PdfReader(str(tmp_path / "converted.pdf")).pages[0].extract_text()

    create_pdf_document(
        file_path="reports/summary.pdf",
        title="Summary Report",
        sections=[{"heading": "Status", "text": "All systems operational"}],
    )
    app = create_app(ui_state_path=tmp_path / "ui.json", session_db_path=tmp_path / "sess.db")
    with TestClient(app) as client:
        resp = client.get("/api/workspace/files/reports/summary.pdf")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/pdf"
        assert "inline" in resp.headers.get("content-disposition", "")
        assert resp.content.startswith(b"%PDF")
        assert client.get("/api/workspace/files/reports/missing.pdf").status_code == 404
        assert client.get("/api/workspace/files/%2e%2e/secret.txt").status_code in (403, 404)


# ---------------------------------------------------------------------------
# 3. Web Search, Fetcher & Browser Automation (mocked / offline)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_web_search_ddg_ad_skip_guards_and_mocked_fetch() -> None:
    reset_registry()
    reg = get_registry(auto_discover=True)
    for name in ("web_search", "fetch_page", "fetch_web_page", "search_web", "browse_page", "browser_interact"):
        assert reg.has(name)

    schema_map = {name: reg.get(name).to_schema(format="openai")["function"] for name in ("web_search", "fetch_page", "fetch_web_page", "search_web", "browse_page")}
    assert "query" in str(schema_map["web_search"])
    assert "url" in str(schema_map["fetch_page"])
    assert "properties" in schema_map["fetch_web_page"]["parameters"]

    assert await web_search("", max_results=3) == []
    empty_dict = await web_search("  ", return_dict=True)
    assert isinstance(empty_dict, dict) and empty_dict.get("results", []) == []

    res_empty_browser = await search_web(query="   ")
    assert res_empty_browser["success"] is False and "cannot be empty" in res_empty_browser["error"]

    assert "deep_web_research" not in reg
    assert "search_in_native_browser" not in reg

    # _search_ddg_html ad skipping regression + clean URL unwrapping
    ddg_html = """
    <div class="result result--ad">
      <h2 class="result__title"><a href="https://duckduckgo.com/y.js?ad_provider=foo">Buy Now Ad</a></h2>
      <a class="result__snippet">Sponsored result</a>
    </div>
    <div class="result">
      <h2 class="result__title"><a href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org%2F3%2F">Python 3 Docs</a></h2>
      <a class="result__snippet">Official Python documentation</a>
    </div>
    """
    mock_client = MagicMock()
    mock_post_resp = httpx.Response(200, text=ddg_html, request=httpx.Request("POST", "https://html.duckduckgo.com/html/"))
    mock_client.post = AsyncMock(return_value=mock_post_resp)

    with patch("makima.tools.web_search.get_shared_client", AsyncMock(return_value=mock_client)):
        candidates = await _search_ddg_html("python docs", limit=5)
    assert len(candidates) == 1
    assert candidates[0]["title"] == "Python 3 Docs"
    assert candidates[0]["url"] == "https://docs.python.org/3"

    # Regression: verify quote_plus-using search sources execute cleanly without NameError
    async def fake_source_get(url: str, **kwargs):
        if "api.duckduckgo.com" in url:
            return httpx.Response(
                200,
                json={"Heading": "Python", "AbstractText": "Python programming language reference summary.", "AbstractURL": "https://python.org"},
                request=httpx.Request("GET", url),
            )
        if "en.wikipedia.org/api/rest_v1" in url:
            return httpx.Response(404, request=httpx.Request("GET", url))
        if "action=opensearch" in url:
            return httpx.Response(
                200,
                json=["python", ["Python"], ["Python high-level programming language overview."], ["https://en.wikipedia.org/wiki/Python"]],
                request=httpx.Request("GET", url),
            )
        if "www.bing.com" in url:
            bing_html = '<li class="b_algo"><h2><a href="https://example.org/py">Python Guide</a></h2><p>Concise Python guide.</p></li>'
            return httpx.Response(200, text=bing_html, request=httpx.Request("GET", url))
        if "hn.algolia.com" in url:
            return httpx.Response(
                200,
                json={"hits": [{"objectID": "123", "title": "Python 3.14 Release Notes", "url": "https://docs.python.org/3.14/", "points": 420, "num_comments": 55}]},
                request=httpx.Request("GET", url),
            )
        return httpx.Response(404, request=httpx.Request("GET", url))

    mock_src_client = MagicMock()
    mock_src_client.get = AsyncMock(side_effect=fake_source_get)
    with patch("makima.tools.web_search.get_shared_client", AsyncMock(return_value=mock_src_client)):
        ddg_ia = await _fetch_ddg_instant_answer("python language")
        wiki_res = await _fetch_wiki_summary("python language")
        bing_res = await _search_bing("python docs", limit=3)
        hn_res = await _search_hackernews("python release", limit=3)
    assert ddg_ia and ddg_ia["source"] == "duckduckgo_instant"
    assert wiki_res and wiki_res["source"] == "wikipedia"
    assert bing_res and bing_res[0]["source"] == "bing"
    assert hn_res and hn_res[0]["source"] == "hackernews"

    # fetch_web_page + fetch_page offline mocked HTML + truncation + ConnectError
    html_body = "<html><head><title>Example Domain</title></head><body><main><p>Example Domain content line.</p></main></body></html>"

    async def fake_get(url: str, **kwargs):
        if "nonexistent" in url or "invalid" in url:
            raise httpx.ConnectError("DNS resolution failed")
        return httpx.Response(
            200,
            text=html_body,
            headers={"content-type": "text/html; charset=utf-8"},
            request=httpx.Request("GET", url),
        )

    mock_client.get = AsyncMock(side_effect=fake_get)
    with patch("makima.tools.web_search.get_shared_client", AsyncMock(return_value=mock_client)):
        ok_res = await fetch_web_page(url="example.com", extract_text=True)
        assert ok_res["success"] is True and ok_res["status_code"] == 200
        assert "Example Domain" in ok_res["title"] and "Example Domain" in ok_res["text"]

        trunc_res = await fetch_page(url="https://example.com", max_length=15)
        assert trunc_res["success"] is True and trunc_res["truncated"] is True

        err_res = await fetch_page("https://this-domain-does-not-exist-makima-test.invalid")
        assert err_res["success"] is False and err_res["error"]

    # fetch_page rejects disallowed .history redirect hops, returns final_url, closes responses, and blocks non-public IPs
    closed_responses = 0

    class FakeRedirectResp:
        def __init__(self, url: str, status_code: int = 200, text: str = "", history=None):
            self.url = url
            self.status_code = status_code
            self.text = text
            self.headers = {"content-type": "text/html; charset=utf-8"}
            self.history = history or []

        async def aclose(self):
            nonlocal closed_responses
            closed_responses += 1

    redir_client = MagicMock()

    async def redir_get(url: str, **kwargs):
        if "hop-evil" in url:
            return FakeRedirectResp(
                "https://example.com/final",
                history=[FakeRedirectResp("https://evil.example/bounce")],
                text="<html><body><p>Bounced payload</p></body></html>",
            )
        return FakeRedirectResp(
            "https://example.com/redirected-404",
            status_code=404,
            text="<html><body>Missing</body></html>",
        )

    redir_client.get = AsyncMock(side_effect=redir_get)
    with patch("makima.tools.web_search.get_shared_client", AsyncMock(return_value=redir_client)), patch(
        "makima.tools.web_search._get_allowed_browser_domains", return_value=["example.com"]
    ):
        hop_res = await fetch_page("https://example.com/hop-evil")
        assert hop_res["success"] is False
        assert "allowed_domains" in hop_res["error"]

        not_found_res = await fetch_page("https://example.com/start")
        assert not_found_res["success"] is False
        assert not_found_res["status_code"] == 404
        assert not_found_res["url"] == "https://example.com/redirected-404"
        assert not_found_res["truncated"] is False

    assert closed_responses == 2

    metadata_ssrf = await fetch_page("http://169.254.169.254/latest/meta-data/")
    assert metadata_ssrf["success"] is False
    assert "non-public" in metadata_ssrf["error"].lower()


@pytest.mark.asyncio
async def test_browser_controller_security_and_playwright_fallback() -> None:
    ctrl = BrowserController(allowed_domains=["example.com", "*.docs.python.org"])
    assert ctrl._validate_url("file:///C:/Windows/win.ini")[0] is False
    assert ctrl._validate_url("javascript:alert(1)")[0] is False
    assert ctrl._validate_url("https://evil.org/phish")[0] is False
    assert ctrl._validate_url("example.com")[0] is True
    assert ctrl._validate_url("https://sub.docs.python.org/library")[0] is True

    unknown_action = await browser_interact(action="nonexistent_action")
    assert unknown_action["success"] is False

    # Missing Chromium binary graceful remediation (no real browser launched)
    with patch("makima.tools.browser.automation._load_playwright", return_value=True), patch(
        "makima.tools.browser.automation.async_playwright"
    ) as mock_pw_factory:
        mock_pw = AsyncMock()
        mock_pw.chromium.launch = AsyncMock(
            side_effect=Exception("Executable doesn't exist at C:\\path\\chrome.exe. Please run: playwright install")
        )
        mock_pw_factory.return_value.start = AsyncMock(return_value=mock_pw)
        res = await browse_page(url="https://example.com")
    assert res["success"] is False
    assert "Chromium browser binaries are missing" in res["error"]
    assert "playwright install chromium" in res["help"]


# ---------------------------------------------------------------------------
# 4. Media Playback Resolution (mocked YoutubeSearch & offline Spotify/validation)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_media_player_resolution_validation_and_registry() -> None:
    # Strategy 1: YoutubeSearch mocked (zero network call)
    mock_ys_cls = MagicMock()
    mock_ys_cls.return_value.to_dict.return_value = [
        {"id": "dQw4w9WgXcQ", "title": "Never Gonna Give You Up", "channel": "Rick Astley", "duration": "3:33"}
    ]
    with patch("youtube_search.YoutubeSearch", mock_ys_cls):
        yt = play_song("Never Gonna Give You Up", platform="youtube", auto_open=False)
    assert yt["status"] == "success" and yt["platform"] == "youtube"
    assert yt["opened"] is False and yt["auto_open"] is False
    assert yt["videoId"] == "dQw4w9WgXcQ" and yt["video_id"] == "dQw4w9WgXcQ"
    assert yt["url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

    # Strategy 2 fallback: YoutubeSearch raises -> regex extraction on mocked HTTP pool
    mock_yt_http = MagicMock()
    mock_yt_http.get.return_value = httpx.Response(
        200,
        text='"videoId":"abc12345678","title":{"runs":[{"text":"Fallback Song"}]}',
        request=httpx.Request("GET", "https://www.youtube.com/results"),
    )
    with patch("youtube_search.YoutubeSearch", side_effect=RuntimeError("lib unavailable")), patch(
        "makima.core.http_pool.get_shared_sync_client", return_value=mock_yt_http
    ):
        yt_fb = _play_youtube("fallback track", auto_open=False)
    assert yt_fb["video_id"] == "abc12345678" and yt_fb["title"] == "Fallback Song"

    # Spotify URI + URL offline resolution
    sp = play_song("Blinding Lights The Weeknd", platform="spotify", auto_open=False)
    assert sp["status"] == "success" and sp["platform"] == "spotify" and sp["opened"] is False
    assert sp["uri"] == "spotify:search:Blinding Lights The Weeknd"
    assert sp["url"].startswith("https://open.spotify.com/search/")

    # Argument validation errors
    with pytest.raises(ValueError, match="empty"):
        play_song("", platform="youtube", auto_open=False)
    with pytest.raises(ValueError, match="empty"):
        play_song("   ", platform="youtube", auto_open=False)
    with pytest.raises(ValueError, match="Unsupported"):
        play_song("Test Query", platform="unsupported_platform", auto_open=False)

    # Registry execution (mocked)
    reset_registry()
    reg = get_registry(auto_discover=True)
    assert reg.has("play_song")
    tool_obj = reg.get("play_song")
    assert "media" in tool_obj.tags and "music" in tool_obj.tags

    with patch("youtube_search.YoutubeSearch", mock_ys_cls):
        dyn = await reg.execute("play_song", {"query": "Bohemian Rhapsody Queen", "platform": "youtube", "auto_open": False})
    assert dyn["status"] == "success" and dyn["opened"] is False and "youtube.com" in dyn["url"]
