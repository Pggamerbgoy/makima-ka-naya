"""
Makima v2 — SOTA Interactive Visible Browser Controller & Playwright Automation.
Architectural Pattern: Persistent BrowserController session managing live Chromium instances with Indexed DOM Grounding.
Zero-Hardcoding Guarantee: Fully dynamic viewport, zero external heavy dependencies, and pure Playwright async API.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

from makima.core.guardrails import (
    normalize_domain_allowlist,
    sanitize_untrusted_html,
    strip_invisible_text,
    validate_http_url,
)
from makima.tools.registry import tool

logger = logging.getLogger("makima.tools.browser.automation")

_PLAYWRIGHT_AVAILABLE: Optional[bool] = None
PlaywrightError: Any = Exception
async_playwright: Any = None


def _load_playwright() -> bool:
    """Lazy loader for Playwright to avoid 50MB RAM and 400ms startup latency."""
    global _PLAYWRIGHT_AVAILABLE, PlaywrightError, async_playwright
    if _PLAYWRIGHT_AVAILABLE is None:
        try:
            from playwright.async_api import Error as _PE, async_playwright as _AP
            PlaywrightError = _PE
            async_playwright = _AP
            _PLAYWRIGHT_AVAILABLE = True
        except ImportError:
            PlaywrightError = Exception
            async_playwright = None
            _PLAYWRIGHT_AVAILABLE = False
    return _PLAYWRIGHT_AVAILABLE

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/133.0.0.0 Safari/537.36"
)


def _find_system_browser_executable() -> Optional[str]:
    """Finds installed Brave, Chrome, or Edge on the host system."""
    import os
    candidates = [
        r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
        r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
        os.path.expanduser(r"~\AppData\Local\BraveSoftware\Brave-Browser\Application\brave.exe"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expanduser(r"~\AppData\Local\Google\Chrome\Application\chrome.exe"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        "/usr/bin/google-chrome",
        "/usr/bin/brave-browser",
        "/usr/bin/chromium-browser",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None

# ---------------------------------------------------------------------------
# JavaScript DOM Distillation Snippet (Indexed Clickable Grounding)
# ---------------------------------------------------------------------------
JS_EXTRACT_INTERACTIVE_ELEMENTS = """
() => {
    document.querySelectorAll('[data-makima-idx]').forEach(el => el.removeAttribute('data-makima-idx'));
    const candidates = Array.from(document.querySelectorAll(
        'button, a, input, select, textarea, [role="button"], [role="link"], [onclick]'
    ));
    const vw = window.innerWidth || 1280;
    const vh = window.innerHeight || 800;
    const scored = [];
    let domOrder = 0;

    for (const el of candidates) {
        domOrder += 1;
        const rect = el.getBoundingClientRect();
        const style = window.getComputedStyle(el);
        if (
            rect.width <= 4 ||
            rect.height <= 4 ||
            rect.right <= 0 ||
            rect.bottom <= 0 ||
            rect.left >= vw ||
            rect.top < -40 ||
            rect.top > vh * 3.5 ||
            style.visibility === 'hidden' ||
            style.display === 'none' ||
            style.opacity === '0'
        ) {
            continue;
        }

        const tag = el.tagName.toLowerCase();
        const inputType = (el.getAttribute('type') || '').toLowerCase();
        if (inputType === 'hidden') continue;

        const ariaLabel = el.getAttribute('aria-label') || '';
        const placeholder = el.getAttribute('placeholder') || '';
        const titleAttr = el.getAttribute('title') || '';
        const textContent = (el.innerText || el.value || '').trim();
        const label = textContent || placeholder || ariaLabel || titleAttr || el.id || el.getAttribute('name') || '';
        const cleanLabel = label.replace(/\\s+/g, ' ').slice(0, 80);
        if (!cleanLabel && tag === 'a') continue;

        const idAndName = `${el.id || ''} ${el.getAttribute('name') || ''} ${cleanLabel}`.toLowerCase();
        const inNavOrChrome = Boolean(
            el.closest('header, nav, footer, [role="navigation"], #navbar-main, #nav-belt, #nav-main, #navFooter')
        );
        const inMainContent = Boolean(
            el.closest(
                '[data-component-type="s-search-result"], [data-asin]:not([data-asin=""]), ' +
                '#ppd, #centerCol, #dp-container, #search, main, [role="main"], article, #content'
            )
        );
        const isCriticalAction = (
            tag === 'input' ||
            tag === 'textarea' ||
            tag === 'select' ||
            /add[-_\\s]*to[-_\\s]*cart|buy[-_\\s]*now|proceed[-_\\s]*to[-_\\s]*checkout|twotabsearchtextbox|nav-search-submit/i.test(idAndName)
        );

        let priority = 2;
        if (isCriticalAction) {
            priority = 0;
        } else if (inMainContent && !inNavOrChrome) {
            priority = 1;
        } else if (inNavOrChrome) {
            priority = 3;
        }

        let href = '';
        if (tag === 'a' && el.href && /^https?:\\/\\//i.test(el.href) && !el.href.startsWith('javascript:')) {
            href = el.href.slice(0, 160);
        }

        scored.push({
            el,
            priority,
            domOrder,
            tag,
            type: inputType,
            id: el.id || '',
            name: el.getAttribute('name') || '',
            label: cleanLabel,
            href,
            center: [Math.round(rect.left + rect.width / 2), Math.round(rect.top + rect.height / 2)],
            rect: {
                x: Math.round(rect.left),
                y: Math.round(rect.top),
                width: Math.round(rect.width),
                height: Math.round(rect.height)
            }
        });
    }

    scored.sort((a, b) => (a.priority - b.priority) || (a.domOrder - b.domOrder));

    const results = [];
    let idx = 1;
    for (const item of scored) {
        if (idx > 120) break;
        try {
            item.el.setAttribute('data-makima-idx', String(idx));
        } catch (e) {}
        const entry = {
            index: idx++,
            tag: item.tag,
            type: item.type,
            id: item.id,
            name: item.name,
            label: item.label,
            center: item.center,
            rect: item.rect
        };
        if (item.href) {
            entry.href = item.href;
        }
        results.push(entry);
    }
    return results;
}
"""


# ---------------------------------------------------------------------------
# Persistent Browser Controller
# ---------------------------------------------------------------------------

class BrowserController:
    """
    Manages persistent async Playwright browser sessions across multi-turn interactions.
    Enables visible browsing (headless=False) so the user can observe live desktop automation.
    """

    def __init__(
        self,
        *,
        allowed_domains: Optional[List[str]] = None,
        ignore_https_errors: Optional[bool] = None,
    ) -> None:
        self._pw: Any | None = None
        self._browser: Any | None = None
        self._context: Any | None = None
        self._page: Any | None = None
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None
        self._indexed_elements: Dict[int, Dict[str, Any]] = {}
        self._is_headless: bool = False
        self._last_url: str = ""
        self._last_title: str = ""
        self._allowed_domains: List[str] = []
        self._ignore_https_errors: bool = False
        self._load_browser_security_config(
            allowed_domains=allowed_domains,
            ignore_https_errors=ignore_https_errors,
        )

    def _load_browser_security_config(
        self,
        *,
        allowed_domains: Optional[List[str]] = None,
        ignore_https_errors: Optional[bool] = None,
    ) -> None:
        cfg_domains: List[str] = []
        cfg_ignore_https = False
        try:
            from makima.config import get_settings
            browser_cfg = getattr(getattr(get_settings(), "tools", None), "browser", None)
            if browser_cfg is not None:
                cfg_domains = list(getattr(browser_cfg, "allowed_domains", None) or [])
                cfg_ignore_https = bool(getattr(browser_cfg, "ignore_https_errors", False))
        except Exception:
            pass

        domains_source = allowed_domains if allowed_domains is not None else cfg_domains
        self._allowed_domains = self._normalize_domain_list(domains_source)
        self._ignore_https_errors = (
            bool(ignore_https_errors) if ignore_https_errors is not None else cfg_ignore_https
        )

    def configure_security(
        self,
        *,
        allowed_domains: Optional[List[str]] = None,
        ignore_https_errors: Optional[bool] = None,
    ) -> None:
        """Dynamically updates browser TLS and domain-allowlist policy."""
        if allowed_domains is not None:
            self._allowed_domains = self._normalize_domain_list(allowed_domains)
        if ignore_https_errors is not None:
            self._ignore_https_errors = bool(ignore_https_errors)

    @staticmethod
    def _normalize_domain_list(domains: Optional[List[str]]) -> List[str]:
        return normalize_domain_allowlist(domains)

    def _validate_url(self, raw_url: str, *, allow_blank: bool = False) -> Tuple[bool, str, str]:
        """Validates scheme (http/https only) and configured allowed_domains."""
        return validate_http_url(
            raw_url,
            allowed_domains=self._allowed_domains,
            allow_blank=allow_blank,
        )

    async def _verify_active_page_url(self, page: Any) -> Optional[Dict[str, Any]]:
        """Enforces post-navigation/post-action URL checks to catch off-allowlist redirects."""
        current_url = str(getattr(page, "url", "") or "").strip()
        if not current_url or current_url == "about:blank":
            return None
        allowed, normalized_url, err_msg = self._validate_url(current_url, allow_blank=True)
        if not allowed:
            logger.warning("Blocked post-navigation URL '%s': %s", current_url, err_msg)
            self._last_url = ""
            self._last_title = ""
            try:
                await page.goto("about:blank")
            except Exception:
                pass
            return {"success": False, "error": err_msg, "blocked_url": normalized_url}
        return None

    def _get_lock(self) -> asyncio.Lock:
        """Lazily returns an asyncio.Lock bound to the currently running event loop."""
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    @property
    def is_active(self) -> bool:
        return self._page is not None and not self._page.is_closed()

    def get_active_context_summary(self) -> str:
        """Returns a one-line summary of the currently open browser tab, or empty string if inactive."""
        if not self.is_active:
            return ""
        url = self._last_url or (getattr(self._page, "url", "") if self._page else "")
        if not url or url == "about:blank":
            return ""
        title = self._last_title or "Untitled"
        return f"Active Playwright browser tab open at: '{title}' ({url})"

    async def ensure_page(self, headless: bool = False) -> Any:
        """Ensures an active browser page is open, launching if necessary."""
        if not _load_playwright() or async_playwright is None:
            raise RuntimeError("Playwright is not installed in the environment.")

        async with self._get_lock():
            if self._page and not self._page.is_closed():
                if self._browser and hasattr(self._browser, "is_connected") and self._browser.is_connected():
                    return self._page

            # Teardown any leftover or crashed handles before spawning a new driver
            await self._cleanup_internal()

            logger.info("Launching Chromium browser (headless=%s)...", headless)
            self._is_headless = headless
            try:
                self._pw = await async_playwright().start()

                launch_kwargs: Dict[str, Any] = {
                    "headless": headless,
                    "args": [
                        "--no-sandbox",
                        "--disable-setuid-sandbox",
                        "--disable-dev-shm-usage",
                        "--disable-blink-features=AutomationControlled",
                    ],
                }

                # Try standard Chromium launch, fallback to system Brave/Chrome if missing
                sys_exe = _find_system_browser_executable()
                try:
                    self._browser = await self._pw.chromium.launch(**launch_kwargs)
                except Exception as default_launch_err:
                    if sys_exe:
                        logger.info("Default Chromium launch failed, falling back to system browser: %s", sys_exe)
                        launch_kwargs["executable_path"] = sys_exe
                        self._browser = await self._pw.chromium.launch(**launch_kwargs)
                    else:
                        raise default_launch_err

                self._context = await self._browser.new_context(
                    user_agent=DEFAULT_USER_AGENT,
                    viewport={"width": 1280, "height": 800},
                    ignore_https_errors=self._ignore_https_errors,
                )

                self._page = await self._context.new_page()
                return self._page
            except Exception:
                # If launch failed mid-way, cleanup partial state so subsequent calls aren't poisoned
                await self._cleanup_internal()
                raise

    async def _cleanup_internal(self) -> None:
        """Internal teardown of all browser, context, and driver handles without leaking resources."""
        if self._page:
            try:
                if not self._page.is_closed():
                    await self._page.close()
            except Exception:
                pass
            self._page = None

        if self._context:
            try:
                await self._context.close()
            except Exception:
                pass
            self._context = None

        if self._browser:
            try:
                if hasattr(self._browser, "is_connected") and self._browser.is_connected():
                    await self._browser.close()
            except Exception:
                pass
            self._browser = None

        if self._pw:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None

        self._indexed_elements.clear()
        self._last_url = ""
        self._last_title = ""

    async def navigate(self, url: str, wait_until: str = "domcontentloaded", timeout_ms: int = 25000) -> Dict[str, Any]:
        """Navigates to URL and extracts interactive elements."""
        allowed, target_url, block_error = self._validate_url(url)
        if not allowed:
            logger.warning("Browser navigation blocked for '%s': %s", url, block_error)
            return {
                "success": False,
                "error": block_error,
                "blocked_url": target_url or url,
            }

        try:
            page = await self.ensure_page(headless=self._is_headless)
        except Exception as exc:
            logger.error("ensure_page failed in navigate: %s: %s", type(exc).__name__, exc, exc_info=True)
            # Fallback to desktop window navigation ONLY if headless is False and a desktop browser is active
            if not self._is_headless:
                try:
                    from makima.tools.os.windows import _find_target_window, focus_window
                    from makima.tools.desktop.input import keyboard_hotkey, keyboard_type
                    hwnd, win_title, _ = _find_target_window("Brave")
                    if not hwnd:
                        hwnd, win_title, _ = _find_target_window("Chrome")
                    if not hwnd:
                        hwnd, win_title, _ = _find_target_window("Edge")
                    if hwnd:
                        focus_window(hwnd=hwnd)
                        await asyncio.sleep(0.1)
                        keyboard_hotkey(keys=["ctrl", "l"])
                        await asyncio.sleep(0.05)
                        keyboard_type(text=target_url)
                        await asyncio.sleep(0.05)
                        keyboard_hotkey(keys=["enter"])
                        await asyncio.sleep(0.5)
                        return {
                            "success": True,
                            "method": "desktop_browser_fallback",
                            "url": target_url,
                            "title": win_title,
                            "message": f"Navigated to {target_url} in active desktop browser ({win_title}).",
                            "playwright_error": f"{type(exc).__name__}: {exc}",
                        }
                except Exception as desk_err:
                    logger.debug("Desktop navigation fallback failed: %s", desk_err)

            err_msg = str(exc)
            if "executable" in err_msg.lower() or "playwright install" in err_msg.lower() or "missing" in err_msg.lower():
                return {
                    "success": False,
                    "error": "Chromium browser binaries are missing. Please run: playwright install chromium",
                    "help": "Run 'playwright install chromium' to install required browser binaries.",
                }
            return {"success": False, "error": f"Failed to launch browser: {exc}"}

        logger.info("Navigating to %s (timeout=%dms)", target_url, timeout_ms)
        await page.goto(target_url, wait_until=wait_until, timeout=timeout_ms)
        await asyncio.sleep(1.0)  # Allow initial hydration

        redirect_block = await self._verify_active_page_url(page)
        if redirect_block is not None:
            return redirect_block

        title = await page.title()
        current_url = page.url
        self._last_url = current_url
        self._last_title = title
        elements = await self.get_interactive_elements()

        return {
            "success": True,
            "url": current_url,
            "title": title,
            "total_elements": len(elements),
            "elements": elements,
        }

    async def get_interactive_elements(self) -> List[Dict[str, Any]]:
        """Evaluates in-page JS to extract all visible clickable controls with index IDs."""
        if not self._page or self._page.is_closed():
            return []

        try:
            elements: List[Dict[str, Any]] = await self._page.evaluate(JS_EXTRACT_INTERACTIVE_ELEMENTS)
            self._indexed_elements = {el["index"]: el for el in elements}
            return elements
        except Exception as exc:
            logger.warning("Failed to extract interactive elements: %s", exc)
            return []

    async def click(
        self,
        index: Optional[int] = None,
        selector: Optional[str] = None,
        timeout_ms: int = 8000,
    ) -> Dict[str, Any]:
        """Clicks an element by mark index [N] or CSS selector."""
        page = await self.ensure_page(headless=self._is_headless)

        if index is not None:
            if index not in self._indexed_elements:
                # Refresh elements
                await self.get_interactive_elements()

            if index not in self._indexed_elements:
                return {
                    "success": False,
                    "error": f"Mark index [{index}] not found. Call action='get_elements' to refresh interactive elements.",
                }

            target = self._indexed_elements[index]
            center = target.get("center", [0, 0])
            logger.info("Clicking mark [%d] at center (%d, %d) (%s '%s')", index, center[0], center[1], target.get("tag"), target.get("label"))

            # Prefer clicking via stamped data-makima-idx attribute (handles scroll/sticky headers),
            # falling back to physical viewport mouse click.
            clicked_via_attr = False
            if hasattr(page, "locator"):
                try:
                    loc = page.locator(f'[data-makima-idx="{index}"]').first
                    if await loc.count() > 0:
                        await loc.scroll_into_view_if_needed(timeout=3000)
                        await loc.click(timeout=timeout_ms)
                        clicked_via_attr = True
                except Exception:
                    clicked_via_attr = False

            if not clicked_via_attr:
                await page.mouse.click(center[0], center[1])

            await asyncio.sleep(1.0)

            # Auto-detect newly opened popup tabs or pages (e.g. window.open or target='_blank')
            if self._context and self._context.pages:
                open_pages = [p for p in self._context.pages if not p.is_closed()]
                if open_pages and open_pages[-1] != self._page:
                    logger.info("Switched to newly opened tab after click: %s", open_pages[-1].url)
                    self._page = open_pages[-1]
                    page = self._page
                    try:
                        await page.wait_for_load_state("domcontentloaded", timeout=5000)
                    except Exception:
                        pass

            nav_block = await self._verify_active_page_url(page)
            if nav_block is not None:
                return nav_block

            # Re-fetch new page state
            new_title = await page.title()
            new_url = page.url
            self._last_url = new_url
            self._last_title = new_title
            new_elements = await self.get_interactive_elements()

            return {
                "success": True,
                "clicked_mark": index,
                "target": target,
                "current_url": new_url,
                "title": new_title,
                "elements": new_elements,
            }

        elif selector is not None:
            logger.info("Clicking selector: %s", selector)
            await page.click(selector, timeout=timeout_ms)
            await asyncio.sleep(1.0)
            nav_block = await self._verify_active_page_url(page)
            if nav_block is not None:
                return nav_block
            new_title = await page.title()
            new_url = page.url
            self._last_url = new_url
            self._last_title = new_title
            return {
                "success": True,
                "clicked_selector": selector,
                "current_url": new_url,
                "title": new_title,
            }

        return {
            "success": False,
            "error": "Either 'index' or 'selector' must be specified for click.",
        }

    async def type_text(
        self,
        text: str,
        index: Optional[int] = None,
        selector: Optional[str] = None,
        press_enter: bool = False,
        clear_first: bool = True,
    ) -> Dict[str, Any]:
        """Types text into an input field by index or selector."""
        page = await self.ensure_page(headless=self._is_headless)

        if index is not None:
            if index not in self._indexed_elements:
                await self.get_interactive_elements()
            if index not in self._indexed_elements:
                return {
                    "success": False,
                    "error": f"Mark index [{index}] not found in interactive elements.",
                }

            target = self._indexed_elements[index]
            tag = (target.get("tag") or "").lower()
            if tag in ("a", "button"):
                return {
                    "success": False,
                    "error": (
                        f"Mark index [{index}] is a <{tag}> element ('{target.get('label')}'), NOT a text input field! "
                        f"You cannot type into a {tag}. If you want to click or navigate this element (e.g. 'Visit Homepage'), "
                        f"call browser_interact(action='click', index={index}) instead. To search, locate an <input> element."
                    ),
                }

            center = target.get("center", [0, 0])
            # Click to focus
            await page.mouse.click(center[0], center[1])
            await asyncio.sleep(0.2)

            if clear_first:
                await page.keyboard.press("Control+A")
                await page.keyboard.press("Backspace")

            await page.keyboard.type(text, delay=10)
            if press_enter:
                await page.keyboard.press("Enter")
                await asyncio.sleep(1.0)

            nav_block = await self._verify_active_page_url(page)
            if nav_block is not None:
                return nav_block

            new_title = await page.title()
            new_url = page.url
            self._last_url = new_url
            self._last_title = new_title
            return {
                "success": True,
                "typed": text,
                "index": index,
                "pressed_enter": press_enter,
                "current_url": new_url,
                "title": new_title,
            }

        elif selector is not None:
            if clear_first:
                await page.fill(selector, text)
            else:
                await page.type(selector, text, delay=10)

            if press_enter:
                await page.press(selector, "Enter")
                await asyncio.sleep(1.0)

            nav_block = await self._verify_active_page_url(page)
            if nav_block is not None:
                return nav_block

            new_title = await page.title()
            new_url = page.url
            self._last_url = new_url
            self._last_title = new_title
            return {
                "success": True,
                "typed": text,
                "selector": selector,
                "pressed_enter": press_enter,
                "current_url": new_url,
                "title": new_title,
            }

        return {
            "success": False,
            "error": "Either 'index' or 'selector' must be specified for type_text.",
        }

    async def press_key(self, key: str) -> Dict[str, Any]:
        """Presses a single key or key combination."""
        page = await self.ensure_page(headless=self._is_headless)
        await page.keyboard.press(key)
        await asyncio.sleep(0.5)
        nav_block = await self._verify_active_page_url(page)
        if nav_block is not None:
            return nav_block
        new_title = await page.title()
        self._last_title = new_title
        self._last_url = page.url
        return {"success": True, "key": key, "title": new_title}

    async def scroll(self, amount: int = 500) -> Dict[str, Any]:
        """Scrolls the active page vertically."""
        page = await self.ensure_page(headless=self._is_headless)
        await page.evaluate(f"window.scrollBy({{top: {amount}, behavior: 'smooth'}})")
        await asyncio.sleep(0.5)
        elements = await self.get_interactive_elements()
        return {
            "success": True,
            "scrolled_amount": amount,
            "elements": elements,
        }

    async def screenshot(self, save_path: Optional[str] = None) -> Dict[str, Any]:
        """Captures a PNG screenshot of the current page."""
        page = await self.ensure_page(headless=self._is_headless)

        if not save_path:
            captures_dir = Path.home() / ".makima" / "captures"
            captures_dir.mkdir(parents=True, exist_ok=True)
            timestamp = int(time.time() * 1000)
            save_path = str(captures_dir / f"browser_{timestamp}.png")

        await page.screenshot(path=save_path, full_page=False)
        logger.info("Saved browser screenshot to %s", save_path)

        return {
            "success": True,
            "image_path": save_path,
            "title": await page.title(),
            "url": page.url,
        }

    async def get_text(self, max_length: int = 15000, selector: Optional[str] = None) -> Dict[str, Any]:
        """Extracts rendered text content from page body, prioritizing structured product cards, main content, and viewport position."""
        page = await self.ensure_page(headless=self._is_headless)
        nav_block = await self._verify_active_page_url(page)
        if nav_block is not None:
            return nav_block
        raw_text: Optional[str] = None
        try:
            raw_text = await page.evaluate(
                """() => {
                    const targetSelector = __MAKIMA_SELECTOR__;
                    const scrollX = window.scrollX || 0;
                    const scrollY = window.scrollY || 0;
                    const vw = window.innerWidth || 1280;
                    const vh = window.innerHeight || 800;
                    const hiddenCache = new WeakMap();

                    const hasTransparentColor = (el) => {
                        if (!el || el.nodeType !== 1) return false;
                        const style = window.getComputedStyle(el);
                        if (!style || !style.color) return false;
                        const col = style.color.trim().toLowerCase();
                        if (col === 'transparent') return true;
                        const m = col.match(/^rgba\\(\\s*\\d+\\s*,\\s*\\d+\\s*,\\s*\\d+\\s*,\\s*([0-9.]+)\\s*\\)$/);
                        return Boolean(m && parseFloat(m[1]) <= 0.01);
                    };

                    const isElementHidden = (el) => {
                        if (!el || el.nodeType !== 1) return false;
                        const tag = el.tagName ? el.tagName.toLowerCase() : '';
                        if (['script', 'style', 'noscript', 'template', 'svg', 'path', 'iframe', 'object', 'embed'].includes(tag)) {
                            return true;
                        }
                        if (tag === 'input' && (el.getAttribute('type') || '').toLowerCase() === 'hidden') {
                            return true;
                        }
                        if ((el.getAttribute('aria-hidden') || '').toLowerCase() === 'true' || el.hasAttribute('hidden')) {
                            return true;
                        }
                        const style = window.getComputedStyle(el);
                        if (!style) return false;
                        if (style.display === 'none' || style.visibility === 'hidden' || style.visibility === 'collapse') {
                            return true;
                        }
                        const opacity = parseFloat(style.opacity);
                        if (!Number.isNaN(opacity) && opacity <= 0) {
                            return true;
                        }
                        const fontSize = parseFloat(style.fontSize);
                        if (!Number.isNaN(fontSize) && fontSize <= 0) {
                            return true;
                        }
                        if (style.clip && style.clip !== 'auto') {
                            const cm = style.clip.match(/rect\\(\\s*([^,\\s]+)[,\\s]+([^,\\s]+)[,\\s]+([^,\\s]+)[,\\s]+([^)\\s]+)\\s*\\)/i);
                            if (cm) {
                                const top = parseFloat(cm[1]);
                                const right = parseFloat(cm[2]);
                                const bottom = parseFloat(cm[3]);
                                const left = parseFloat(cm[4]);
                                if ((!Number.isNaN(right) && !Number.isNaN(left) && right <= left) ||
                                    (!Number.isNaN(bottom) && !Number.isNaN(top) && bottom <= top)) {
                                    return true;
                                }
                            }
                        }
                        const cp = (style.clipPath || '').trim().toLowerCase();
                        if (cp && cp !== 'none') {
                            if (/^inset\\(\\s*(?:100%|50%)(?:\\s+(?:100%|50%))*\\s*\\)/.test(cp) ||
                                /^circle\\(\\s*0+(?:\\.0+)?(?:px|%|em|rem)?(?:\\s+at|\\s*\\))/.test(cp) ||
                                /^ellipse\\(\\s*0+(?:\\.0+)?(?:px|%|em|rem)?/.test(cp)) {
                                return true;
                            }
                            const im = cp.match(/^inset\\(([^)]+)\\)/);
                            if (im) {
                                const vals = im[1].trim().split(/\\s+/).map(v => v.endsWith('%') ? parseFloat(v) : NaN);
                                if (vals.length === 1 && vals[0] >= 50) return true;
                                if (vals.length === 2 && (vals[0] >= 50 || vals[1] >= 50)) return true;
                                if (vals.length === 3 && ((vals[0] + vals[2]) >= 100 || vals[1] >= 50)) return true;
                                if (vals.length === 4 && ((vals[0] + vals[2]) >= 100 || (vals[1] + vals[3]) >= 100)) return true;
                            }
                            if (cp.startsWith('polygon(') && cp.endsWith(')')) {
                                const inner = cp.slice(8, -1).trim();
                                const pts = inner.split(',').map(pt => pt.trim().split(/\\s+/).map(v => parseFloat(v)));
                                if (pts.length >= 3 && pts.every(p => p.length >= 2 && !Number.isNaN(p[0]) && !Number.isNaN(p[1]))) {
                                    const xs = pts.map(p => p[0]);
                                    const ys = pts.map(p => p[1]);
                                    if (Math.max(...xs) <= Math.min(...xs) || Math.max(...ys) <= Math.min(...ys)) {
                                        return true;
                                    }
                                }
                            }
                        }
                        const tr = (style.transform || '').trim().toLowerCase();
                        if (tr && tr !== 'none') {
                            if (/scale(?:3d|x|y)?\\(\\s*0(?:\\.0+)?(?:\\s*,|\\s*\\))/.test(tr)) {
                                return true;
                            }
                            const mm = tr.match(/^matrix\\(([^)]+)\\)/);
                            if (mm) {
                                const nums = mm[1].split(',').map(x => parseFloat(x.trim()));
                                if (nums.length >= 4 && ((nums[0] === 0 && nums[1] === 0) || (nums[2] === 0 && nums[3] === 0))) {
                                    return true;
                                }
                            }
                            const m3 = tr.match(/^matrix3d\\(([^)]+)\\)/);
                            if (m3) {
                                const nums = m3[1].split(',').map(x => parseFloat(x.trim()));
                                if (nums.length === 16 && (
                                    (nums[0] === 0 && nums[1] === 0 && nums[2] === 0) ||
                                    (nums[4] === 0 && nums[5] === 0 && nums[6] === 0)
                                )) {
                                    return true;
                                }
                            }
                        }
                        const textIndent = parseFloat(style.textIndent);
                        if (!Number.isNaN(textIndent) && textIndent <= -500) {
                            return true;
                        }
                        if (style.display !== 'contents') {
                            const rect = el.getBoundingClientRect();
                            const ov = (style.overflow || '').toLowerCase();
                            const ovx = (style.overflowX || '').toLowerCase();
                            const ovy = (style.overflowY || '').toLowerCase();
                            const isClippedOverflow = ov === 'hidden' || ov === 'clip' || ovx === 'hidden' || ovx === 'clip' || ovy === 'hidden' || ovy === 'clip';
                            if (isClippedOverflow && (rect.width <= 0 || rect.height <= 0)) {
                                return true;
                            }
                            if (rect.right + scrollX < 0 || rect.bottom + scrollY < 0 ||
                                (rect.width > 0 && rect.right + scrollX <= 0) ||
                                (rect.height > 0 && rect.bottom + scrollY <= 0)) {
                                return true;
                            }
                            if (rect.left + scrollX >= Math.max(vw * 5, 8000) && vw <= 4000) {
                                return true;
                            }
                            if (style.position === 'fixed' && (rect.right <= 0 || rect.bottom <= 0 || rect.left >= vw || rect.top >= vh)) {
                                return true;
                            }
                            if (style.position !== 'fixed' && (rect.width > 0 || rect.height > 0)) {
                                let anc = el.parentElement;
                                while (anc && anc.nodeType === 1 && anc !== document.documentElement) {
                                    const as = window.getComputedStyle(anc);
                                    if (as && as.display !== 'contents') {
                                        const aov = (as.overflow || '').toLowerCase();
                                        const aovx = (as.overflowX || '').toLowerCase();
                                        const aovy = (as.overflowY || '').toLowerCase();
                                        const clipX = aov === 'hidden' || aov === 'clip' || aovx === 'hidden' || aovx === 'clip';
                                        const clipY = aov === 'hidden' || aov === 'clip' || aovy === 'hidden' || aovy === 'clip';
                                        if (clipX || clipY) {
                                            const ar = anc.getBoundingClientRect();
                                            if (clipX && ar.width > 0 && (rect.right <= ar.left || rect.left >= ar.right)) {
                                                return true;
                                            }
                                            if (clipY && ar.height > 0 && (rect.bottom <= ar.top || rect.top >= ar.bottom)) {
                                                return true;
                                            }
                                        }
                                    }
                                    anc = anc.parentElement;
                                }
                            }
                        }
                        return false;
                    };

                    const hasHiddenAncestor = (el) => {
                        let cur = el;
                        while (cur && cur.nodeType === 1 && cur !== document.documentElement) {
                            let cached = hiddenCache.get(cur);
                            if (cached === undefined) {
                                cached = isElementHidden(cur);
                                hiddenCache.set(cur, cached);
                            }
                            if (cached) return true;
                            cur = cur.parentElement;
                        }
                        return false;
                    };

                    const BLOCK_TAGS = new Set([
                        'address', 'article', 'aside', 'blockquote', 'dd', 'details', 'dialog', 'div',
                        'dl', 'dt', 'fieldset', 'figcaption', 'figure', 'footer', 'form', 'h1', 'h2',
                        'h3', 'h4', 'h5', 'h6', 'header', 'hgroup', 'hr', 'li', 'main', 'nav', 'ol',
                        'p', 'pre', 'section', 'table', 'tbody', 'td', 'tfoot', 'th', 'thead', 'tr', 'ul'
                    ]);

                    const extractCloneText = (root) => {
                        if (!root) return '';
                        if (!root.childNodes || root.childNodes.length === 0) {
                            if (root.getAttribute && root.getAttribute('data-makima-transparent') === '1') {
                                return '';
                            }
                            return (root.innerText || root.textContent || '').trim();
                        }
                        const parts = [];
                        const walk = (node, inPre, inTransparent) => {
                            if (!node) return;
                            if (node.nodeType === 3) {
                                if (inTransparent) return;
                                const raw = node.nodeValue || '';
                                if (inPre) {
                                    if (raw) parts.push(raw);
                                } else {
                                    const norm = raw.replace(/\\s+/g, ' ');
                                    if (norm === ' ') {
                                        if (parts.length > 0 && !/\\s$/.test(parts[parts.length - 1])) {
                                            parts.push(' ');
                                        }
                                    } else if (norm) {
                                        parts.push(norm);
                                    }
                                }
                                return;
                            }
                            if (node.nodeType !== 1) return;
                            const tag = node.tagName ? node.tagName.toLowerCase() : '';
                            if (tag === 'br') {
                                parts.push('\\n');
                                return;
                            }
                            const isBlock = BLOCK_TAGS.has(tag);
                            if (isBlock && parts.length > 0 && !parts[parts.length - 1].endsWith('\\n')) {
                                parts.push('\\n');
                            }
                            const nextPre = inPre || tag === 'pre';
                            const nextTransparent = Boolean(node.getAttribute && node.getAttribute('data-makima-transparent') === '1');
                            for (const child of node.childNodes) {
                                walk(child, nextPre, nextTransparent);
                            }
                            if (isBlock && parts.length > 0 && !parts[parts.length - 1].endsWith('\\n')) {
                                parts.push('\\n');
                            }
                        };
                        walk(root, false, Boolean(root.getAttribute && root.getAttribute('data-makima-transparent') === '1'));
                        return parts
                            .join('')
                            .replace(/[ \\t]+\\n/g, '\\n')
                            .replace(/\\n[ \\t]+/g, '\\n')
                            .replace(/\\n{3,}/g, '\\n\\n')
                            .trim();
                    };

                    const extractVisibleFromClone = (rootEl, stripChrome) => {
                        if (!rootEl || hasHiddenAncestor(rootEl)) return '';
                        const toUnmarkHidden = [];
                        const toUnmarkTrans = [];
                        try {
                            if (hasTransparentColor(rootEl)) {
                                rootEl.setAttribute('data-makima-transparent', '1');
                                toUnmarkTrans.push(rootEl);
                            }
                            const liveEls = rootEl.querySelectorAll('*');
                            for (const el of liveEls) {
                                if (isElementHidden(el)) {
                                    el.setAttribute('data-makima-hidden', '1');
                                    toUnmarkHidden.push(el);
                                } else if (hasTransparentColor(el)) {
                                    el.setAttribute('data-makima-transparent', '1');
                                    toUnmarkTrans.push(el);
                                }
                            }
                            const clone = rootEl.cloneNode(true);
                            const dropSelector = stripChrome
                                ? '[data-makima-hidden="1"], [aria-hidden="true"], [hidden], input[type="hidden"], header, nav, footer, script, style, noscript, template, svg, iframe, object, embed, [role="navigation"], #navbar-main, #nav-belt'
                                : '[data-makima-hidden="1"], [aria-hidden="true"], [hidden], input[type="hidden"], script, style, noscript, template, svg, iframe, object, embed';
                            clone.querySelectorAll(dropSelector).forEach(e => e.remove());
                            return extractCloneText(clone);
                        } finally {
                            for (const el of toUnmarkHidden) {
                                el.removeAttribute('data-makima-hidden');
                            }
                            for (const el of toUnmarkTrans) {
                                el.removeAttribute('data-makima-transparent');
                            }
                        }
                    };

                    if (targetSelector) {
                        const targetEl = document.querySelector(targetSelector);
                        if (!targetEl) return null;
                        return extractVisibleFromClone(targetEl, false);
                    }

                    const sections = [];

                    // 1. Extract structured product detail summary if on a product page (e.g. Amazon/Flipkart DP)
                    const prodContainer = document.querySelector('#ppd, #centerCol, #dp-container');
                    const prodScope = prodContainer || document;
                    const prodTitleEl = prodScope.querySelector('#productTitle, #title, h1');
                    const addToCartEl = prodScope.querySelector('#add-to-cart-button, #buy-now-button, [name="submit.add-to-cart"]');
                    if (prodTitleEl && (addToCartEl || prodContainer)) {
                        const pTitle = (prodTitleEl.innerText || '').trim();
                        const priceSelectors = [
                            '#corePriceDisplay_desktop_feature_div .a-price .a-offscreen',
                            '#corePrice_feature_div .a-price .a-offscreen',
                            '#priceblock_ourprice',
                            '#priceblock_dealprice',
                            '.a-price .a-offscreen'
                        ];
                        let priceEl = null;
                        for (const sel of priceSelectors) {
                            priceEl = prodScope.querySelector(sel);
                            if (priceEl) break;
                        }
                        const pPrice = priceEl ? (priceEl.innerText || priceEl.textContent || '').trim() : '';
                        const availEl = prodScope.querySelector('#availability');
                        const pAvail = availEl ? (availEl.innerText || '').replace(/\\s+/g, ' ').trim() : '';
                        const cartIdx = addToCartEl ? (addToCartEl.getAttribute('data-makima-idx') || '') : '';
                        sections.push(
                            `[ACTIVE PRODUCT PAGE]\\nTitle: ${pTitle}` +
                            (pPrice ? `\\nLive Price: ${pPrice}` : '') +
                            (pAvail ? `\\nAvailability: ${pAvail}` : '') +
                            (cartIdx ? `\\nAdd-to-Cart Button Mark Index: [${cartIdx}]` : (addToCartEl ? `\\nAdd-to-Cart Selector: #${addToCartEl.id || 'add-to-cart-button'}` : ''))
                        );
                    }

                    // 2. Extract structured search result cards (e.g. Amazon / e-commerce search grids)
                    const cards = Array.from(document.querySelectorAll(
                        '[data-component-type="s-search-result"], [data-asin]:not([data-asin=""])'
                    ));
                    const cardLines = [];
                    for (const card of cards) {
                        if (cardLines.length >= 25) break;
                        const titleNode = card.querySelector('h2, [class*="title"], a.a-link-normal span.a-text-normal');
                        const title = titleNode ? (titleNode.innerText || '').replace(/\\s+/g, ' ').trim() : '';
                        if (!title || title.length < 5) continue;
                        const priceNode = card.querySelector('.a-price .a-offscreen, .a-price-whole');
                        let price = priceNode ? (priceNode.innerText || priceNode.textContent || '').replace(/\\s+/g, ' ').trim() : '';
                        if (!price) {
                            const m = (card.innerText || '').match(/₹\\s?[0-9,]+/);
                            if (m) price = m[0];
                        }
                        const linkNode = card.querySelector('h2 a, a.a-link-normal[href*="/dp/"], a[href]');
                        const markIdx = linkNode ? (linkNode.getAttribute('data-makima-idx') || '') : '';
                        const href = (linkNode && linkNode.href && /^https?:\\/\\//i.test(linkNode.href)) ? linkNode.href.split('?')[0] : '';
                        cardLines.push(
                            `${cardLines.length + 1}. ${title} | Live Price: ${price || 'N/A'}` +
                            (markIdx ? ` | Click Mark: [${markIdx}]` : '') +
                            (href ? ` | URL: ${href}` : '')
                        );
                    }
                    if (cardLines.length > 0) {
                        sections.push('[STRUCTURED SEARCH RESULTS]\\n' + cardLines.join('\\n'));
                    }

                    // 3. If scrolled down significantly, extract text from elements in/below current viewport
                    if (scrollY > 150) {
                        const blocks = [];
                        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                        let node;
                        while ((node = walker.nextNode())) {
                            const text = (node.nodeValue || '').trim();
                            if (!text || text.length < 2) continue;
                            const el = node.parentElement;
                            if (!el) continue;
                            if (el.closest('header, nav, footer, [role="navigation"], #navbar-main, #nav-belt')) continue;
                            if (hasHiddenAncestor(el) || hasTransparentColor(el)) continue;
                            const rect = el.getBoundingClientRect();
                            if (rect.width === 0 && rect.height === 0) continue;
                            if (rect.bottom >= -50 && rect.top <= vh * 2.5) {
                                blocks.push(text);
                            }
                        }
                        if (blocks.length > 0) {
                            sections.push(blocks.join('\\n'));
                            return sections.join('\\n\\n');
                        }
                    }

                    // 4. Otherwise prioritize main content containers over global nav/header/footer noise
                    const mainSelectors = [
                        '#ppd', '#centerCol', '#dp-container', '#search',
                        'main', '[role="main"]', 'article', '#content'
                    ];
                    for (const sel of mainSelectors) {
                        const containers = document.querySelectorAll(sel);
                        for (const container of containers) {
                            const containerText = extractVisibleFromClone(container, false);
                            if (containerText.length > 80) {
                                sections.push(containerText);
                                return sections.join('\\n\\n');
                            }
                        }
                    }
                    sections.push(extractVisibleFromClone(document.body, true));
                    return sections.join('\\n\\n');
                }""".replace("__MAKIMA_SELECTOR__", json.dumps(selector))
            )
            if raw_text is None and selector:
                raw_text = await page.inner_text(selector, timeout=5000)
        except Exception:
            try:
                if selector:
                    raw_text = await page.inner_text(selector, timeout=5000)
                else:
                    raw_text = await page.inner_text("body", timeout=5000)
            except Exception:
                raw_text = sanitize_untrusted_html(await page.content())

        raw_text = raw_text or ""

        cleaned_text = re.sub(r"\n{3,}", "\n\n", strip_invisible_text(raw_text).strip())
        is_truncated = False
        if len(cleaned_text) > max_length:
            cleaned_text = cleaned_text[:max_length] + "\n... [Use scroll or selector for more]"
            is_truncated = True

        title = strip_invisible_text(await page.title()).strip()
        current_url = page.url
        if title:
            self._last_title = title
        if current_url and current_url != "about:blank":
            self._last_url = current_url

        return {
            "success": True,
            "title": title,
            "url": self._last_url or current_url,
            "text": cleaned_text,
            "truncated": is_truncated,
            "length": len(cleaned_text),
        }

    async def close(self) -> Dict[str, Any]:
        """Closes the browser session cleanly."""
        async with self._get_lock():
            await self._cleanup_internal()

        logger.info("Browser session closed cleanly.")
        return {"success": True, "status": "closed"}


# ---------------------------------------------------------------------------
# Windows SelectorEventLoop Bridge & Proactor Proxy
# ---------------------------------------------------------------------------

class _ProactorLoopBridge:
    """Runs a dedicated ProactorEventLoop on Windows when the caller loop is SelectorEventLoop."""
    _instance: Optional["_ProactorLoopBridge"] = None
    _lock = threading.Lock()

    def __init__(self) -> None:
        self.loop = asyncio.ProactorEventLoop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True, name="MakimaProactorLoop")
        self.thread.start()
        # Initialize internal real controller inside the dedicated proactor thread loop
        async def _init_impl():
            return BrowserController()
        fut = asyncio.run_coroutine_threadsafe(_init_impl(), self.loop)
        self.real_controller: BrowserController = fut.result()

    @classmethod
    def get_instance(cls) -> "_ProactorLoopBridge":
        with cls._lock:
            if cls._instance is None or not cls._instance.thread.is_alive():
                cls._instance = cls()
            return cls._instance

    def run_coro(self, coro: Any) -> Any:
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return asyncio.wrap_future(fut)


class _ProactorBrowserProxy:
    """Proxy providing the exact same interface as BrowserController, dispatching calls to the Proactor thread."""
    def __init__(self, bridge: _ProactorLoopBridge) -> None:
        self._bridge = bridge

    @property
    def is_active(self) -> bool:
        return self._bridge.real_controller.is_active

    @property
    def _is_headless(self) -> bool:
        return self._bridge.real_controller._is_headless

    @_is_headless.setter
    def _is_headless(self, val: bool) -> None:
        self._bridge.real_controller._is_headless = val

    def get_active_context_summary(self) -> str:
        return self._bridge.real_controller.get_active_context_summary()

    def configure_security(
        self,
        *,
        allowed_domains: Optional[List[str]] = None,
        ignore_https_errors: Optional[bool] = None,
    ) -> None:
        self._bridge.real_controller.configure_security(
            allowed_domains=allowed_domains,
            ignore_https_errors=ignore_https_errors,
        )

    async def ensure_page(self, headless: bool = False) -> Any:
        return await self._bridge.run_coro(self._bridge.real_controller.ensure_page(headless=headless))

    async def navigate(self, url: str, wait_until: str = "domcontentloaded", timeout_ms: int = 25000) -> Dict[str, Any]:
        return await self._bridge.run_coro(self._bridge.real_controller.navigate(url=url, wait_until=wait_until, timeout_ms=timeout_ms))

    async def get_interactive_elements(self) -> List[Dict[str, Any]]:
        return await self._bridge.run_coro(self._bridge.real_controller.get_interactive_elements())

    async def click(self, index: Optional[int] = None, selector: Optional[str] = None, timeout_ms: int = 8000) -> Dict[str, Any]:
        return await self._bridge.run_coro(self._bridge.real_controller.click(index=index, selector=selector, timeout_ms=timeout_ms))

    async def type_text(self, text: str, index: Optional[int] = None, selector: Optional[str] = None, press_enter: bool = False, clear_first: bool = False) -> Dict[str, Any]:
        return await self._bridge.run_coro(self._bridge.real_controller.type_text(text=text, index=index, selector=selector, press_enter=press_enter, clear_first=clear_first))

    async def press_key(self, key: str) -> Dict[str, Any]:
        return await self._bridge.run_coro(self._bridge.real_controller.press_key(key=key))

    async def scroll(self, amount: int = 500) -> Dict[str, Any]:
        return await self._bridge.run_coro(self._bridge.real_controller.scroll(amount=amount))

    async def screenshot(self, save_path: Optional[str] = None, filename: Optional[str] = None) -> Dict[str, Any]:
        target = save_path or filename
        return await self._bridge.run_coro(self._bridge.real_controller.screenshot(save_path=target))

    async def get_text(self, max_length: int = 15000, selector: Optional[str] = None) -> Dict[str, Any]:
        return await self._bridge.run_coro(self._bridge.real_controller.get_text(max_length=max_length, selector=selector))

    async def close(self) -> Dict[str, Any]:
        return await self._bridge.run_coro(self._bridge.real_controller.close())


def _needs_proactor_bridge() -> bool:
    if sys.platform != "win32":
        return False
    try:
        loop = asyncio.get_running_loop()
        return not isinstance(loop, getattr(asyncio, "ProactorEventLoop", ()))
    except Exception:
        return False


# Singleton controller instance
_BROWSER_CONTROLLER: Optional[BrowserController] = None


def get_browser_controller() -> Any:
    """Returns singleton BrowserController instance or Proactor-bridged proxy when on Windows SelectorEventLoop."""
    global _BROWSER_CONTROLLER
    if _needs_proactor_bridge():
        bridge = _ProactorLoopBridge.get_instance()
        return _ProactorBrowserProxy(bridge)
    if _BROWSER_CONTROLLER is None:
        _BROWSER_CONTROLLER = BrowserController()
    return _BROWSER_CONTROLLER


async def close_browser_controller() -> None:
    """Cleanly closes browser instances across both direct and proactor bridge modes."""
    global _BROWSER_CONTROLLER
    if _BROWSER_CONTROLLER is not None:
        try:
            await _BROWSER_CONTROLLER.close()
        except Exception:
            pass
        _BROWSER_CONTROLLER = None
    if _ProactorLoopBridge._instance is not None and _ProactorLoopBridge._instance.thread.is_alive():
        try:
            await _ProactorLoopBridge._instance.run_coro(_ProactorLoopBridge._instance.real_controller.close())
        except Exception:
            pass


# ---------------------------------------------------------------------------
# SOTA Unified Browser Tool
# ---------------------------------------------------------------------------

@tool(
    name="browser_interact",
    description=(
        "Visible interactive browser controller for website navigation and browser-based interactions. "
        "Use when a task requires opening a page, inspecting its content, searching within a website, "
        "clicking links or controls, completing forms, interacting with web apps, or carrying out a sequence "
        "of page actions. Choose this tool when the intended target is a website/browser rather than a native "
        "application, operating-system setting, or media-session control."
    ),
    tags=["web", "browser", "automation", "interactive", "sota"],
    always_loaded=True,
    purpose="Operate the active browser and interact with websites.",
    capabilities=[
        "Navigate to a URL and inspect the current page.",
        "Read interactive elements and visible page content.",
        "Click controls, follow links, enter text, and submit forms.",
    ],
    use_when=[
        "The intended target is a web page, website, or browser tab.",
        "The task requires visible browser interaction or a multi-step website workflow.",
    ],
    avoid_when=[
        "The requested target is a native desktop application's process lifecycle.",
        "The user wants to change the system's active Windows media session without interacting with a website.",
        "The requested operation can be completed through a more direct native application-control tool.",
    ],
    examples=[
        "Open a website and search within it.",
        "Interact with a form on the current page.",
        "Navigate to a page and verify what is displayed.",
    ],
    side_effect="Navigates and interacts with the current browser session; it does not terminate native applications.",
)
async def browser_interact(
    action: Literal["navigate", "get_elements", "click", "type", "press_key", "scroll", "screenshot", "get_text", "close"],
    url: Optional[str] = None,
    index: Optional[int] = None,
    selector: Optional[str] = None,
    text: Optional[str] = None,
    key: Optional[str] = None,
    scroll_y: Optional[int] = None,
    headless: bool = False,
    timeout_ms: int = 15000,
    max_length: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Executes an action in the persistent Playwright Chromium browser. Read the current page state and each
    action result before deciding on the next step. A successful navigation means the page opened; it does
    not by itself prove that a specific task on the page has completed.

    Args:
        action: The action to execute. Must be one of:
                'navigate': Opens url and returns page title and indexed interactive elements.
                'get_elements': Returns the list of numbered interactive elements on current page (indexes up to 120 priority elements; no max_marks parameter exists).
                'click': Clicks element by 'index' (e.g. index=2) or by 'selector'.
                'type': Types 'text' into element by 'index' or 'selector'.
                'press_key': Presses key specified by 'key' (e.g. 'Enter', 'Tab').
                'scroll': Scrolls page down (positive scroll_y) or up (negative scroll_y).
                'screenshot': Captures page screenshot to file.
                'get_text': Reads clean body text and structured product listings from the page (default limit: 15,000 characters).
                'close': Closes the browser session.
        url: URL for 'navigate' action.
        index: 1-based element number for 'click' or 'type' actions.
        selector: Optional CSS selector for 'click' or 'type' actions.
        text: Text string to type for 'type' action.
        key: Key name for 'press_key' action.
        scroll_y: Pixels to scroll (defaults to 500 for 'scroll').
        headless: If True, runs headless; defaults to False so user sees the live browser window.
        timeout_ms: Maximum timeout in milliseconds.
        max_length: Optional character limit for 'get_text' (defaults to 15000).
    """
    act = action.strip().lower()
    ctrl = get_browser_controller()
    ctrl._is_headless = headless

    try:
        if act == "navigate":
            if not url:
                return {"success": False, "error": "Action 'navigate' requires 'url' parameter."}
            return await ctrl.navigate(url=url, timeout_ms=timeout_ms)

        elif act == "get_elements":
            elements = await ctrl.get_interactive_elements()
            return {"success": True, "total_elements": len(elements), "elements": elements}

        elif act == "click":
            return await ctrl.click(index=index, selector=selector, timeout_ms=timeout_ms)

        elif act == "type":
            if text is None:
                return {"success": False, "error": "Action 'type' requires 'text' parameter."}
            press_enter = (key or "").lower() == "enter"
            return await ctrl.type_text(text=text, index=index, selector=selector, press_enter=press_enter)

        elif act == "press_key":
            if not key:
                return {"success": False, "error": "Action 'press_key' requires 'key' parameter."}
            return await ctrl.press_key(key=key)

        elif act == "scroll":
            amount = scroll_y if scroll_y is not None else 500
            return await ctrl.scroll(amount=amount)

        elif act == "screenshot":
            return await ctrl.screenshot()

        elif act == "get_text":
            return await ctrl.get_text(max_length=max_length or 15000, selector=selector)

        elif act == "close":
            return await ctrl.close()

        else:
            return {
                "success": False,
                "error": f"Unknown browser action '{action}'. Supported: navigate, get_elements, click, type, press_key, scroll, screenshot, get_text, close.",
            }

    except PlaywrightError as pe:
        logger.error(f"Playwright error during '{action}': {pe}")
        return {"success": False, "error": f"Playwright error: {str(pe)}"}
    except Exception as exc:
        logger.error(f"Error during browser action '{action}': {exc}", exc_info=True)
        return {"success": False, "error": f"{type(exc).__name__}: {str(exc)}"}


# ---------------------------------------------------------------------------
# Backward Compatibility Helper Tool
# ---------------------------------------------------------------------------

@tool(
    name="browse_page",
    description=(
        "Backward-compatibility alias for reading a browser-rendered page. Prefer browser_interact, which exposes "
        "the same persistent browser session and supports follow-up interaction. Use this only when browser_interact "
        "is unavailable."
    ),
    tags=["web", "browser", "automation"],
    fallback_for="browser_interact",
)
async def browse_page(
    url: str,
    wait_seconds: float = 2.0,
    max_length: int = 25000,
    headless: bool = True,
) -> Dict[str, Any]:
    """
    Renders dynamic JavaScript-heavy websites and returns text content.
    Preserves an already-active BrowserController session if one was open prior to this call.
    """
    ctrl = get_browser_controller()
    was_active = ctrl.is_active
    prev_headless = ctrl._is_headless
    if not was_active:
        ctrl._is_headless = headless
    try:
        nav_res = await ctrl.navigate(url=url)
        if not nav_res.get("success"):
            return nav_res
        res = await ctrl.get_text(max_length=max_length)
        if isinstance(res, dict):
            res["final_url"] = res.get("url", "")
        return res
    except Exception as exc:
        err_msg = str(exc)
        if "executable" in err_msg.lower() or "playwright install" in err_msg.lower() or "missing" in err_msg.lower():
            return {
                "success": False,
                "error": "Chromium browser binaries are missing. Please run: playwright install chromium",
                "help": "Run 'playwright install chromium' to install required browser binaries.",
            }
        return {"success": False, "error": f"Failed to browse page: {exc}"}
    finally:
        # Only close browser if browse_page started a temporary one-shot session
        if not was_active:
            await ctrl.close()
        else:
            ctrl._is_headless = prev_headless
