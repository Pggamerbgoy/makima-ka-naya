"""
Makima v2 — FastAPI Application & REST Endpoints.
Architectural Pattern: Modern FastAPI async server with CORS, telemetry, dynamic ToolRegistry introspection,
and autonomous HermesAgentEngine dispatch.
Zero-Hardcoding Guarantee: Fully dynamic provider status and schema discovery.
"""

from __future__ import annotations

import asyncio
import logging
import json
import mimetypes
import os
import re
import sqlite3
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

import psutil
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import makima
from makima.config import get_settings as get_app_settings
from makima.core.http_pool import close_shared_client, get_shared_client
from makima.api.ws import router as ws_router
from makima.api.voice_ws import router as voice_ws_router
from makima.api.sessions import SessionStore
from makima.core.engine import HermesAgentEngine
from makima.provider.adapters.base import Message
from makima.provider.cache import get_cache_manager
from makima.provider.router import ParetoRouter
from makima.runtime import (
    build_engine,
    build_plugin_manager,
    build_registry,
    rehydrate_combined_session_history,
)
from makima.tools.filesystem.safe_io import (
    BoundaryTraversalError,
    ProtectedCredentialError,
    get_workspace_dir,
    resolve_safe_path,
)
from makima.tools.registry import ToolRegistry, get_registry
from makima.tools.selection import ToolExecutionGateway, classify_tool_risk
from makima.plugins import PluginManifest

logger = logging.getLogger("makima.api.app")


class ChatRequest(BaseModel):
    """Payload for POST /api/chat."""
    prompt: Optional[str] = Field(default=None, description="User prompt string.")
    message: Optional[str] = Field(default=None, description="Alias for prompt.")
    messages: Optional[List[Dict[str, Any]]] = Field(default=None, description="Pre-existing conversation turns.")
    task: Optional[str] = Field(default="fast_chat", description="Task classification for ParetoRouter.")
    preferred_backend: Optional[str] = Field(default=None, description="Preferred backend provider name.")
    backend: Optional[str] = Field(default=None, description="Alias for preferred_backend.")
    system_prompt: Optional[str] = Field(default=None, description="Custom system prompt.")
    temperature: float = Field(default=0.2, ge=0.0, le=2.0, description="Sampling temperature.")
    max_turns: Optional[int] = Field(default=None, ge=1, le=100, description="Maximum execution turns.")
    session_id: Optional[str] = Field(default=None, max_length=160, description="Session to continue.")


class ChatResponse(BaseModel):
    """Response returned from POST /api/chat."""
    content: str
    turn_count: int
    tool_calls_executed: int
    completed: bool
    finish_reason: str
    model_used: str
    latency_ms: float
    messages: List[Dict[str, Any]]
    error: Optional[str] = None


class SettingsPatch(BaseModel):
    """Browser-safe UI settings; provider credentials are intentionally absent."""
    theme: Optional[Literal["dark", "light"]] = None
    persona: Optional[str] = None
    active_backend: Optional[str] = Field(default=None, max_length=160)
    language: Optional[Literal["en", "hi", "auto"]] = None
    max_turns: Optional[int] = Field(default=None, ge=1, le=100)
    temperature: Optional[float] = Field(default=None, ge=0.0, le=2.0)
    response_density: Optional[Literal["compact", "balanced", "detailed"]] = None
    local_session_persistence: Optional[bool] = None
    read_aloud: Optional[bool] = None
    wake_word_enabled: Optional[bool] = None
    jarvis_mode: Optional[bool] = None
    wake_words: Optional[List[str]] = None
    followup_window_s: Optional[float] = Field(default=None, ge=1.0, le=30.0)
    auto_listen_on_start: Optional[bool] = None
    voice_name: Optional[str] = Field(default=None, max_length=64)
    voice_model: Optional[str] = Field(default=None, max_length=128)
    voice_speed: Optional[float] = Field(default=None, ge=0.5, le=2.0)
    ws_url: Optional[str] = Field(default=None, max_length=512)
    system_prompt: Optional[str] = Field(default=None, max_length=8000)
    thinking_mode: Optional[Literal["off", "auto", "on"]] = None


class ConnectorPatch(BaseModel):
    enabled: bool


class ConnectorConfigureRequest(BaseModel):
    credential: str = Field(..., max_length=1024)
    bridge_url: Optional[str] = Field(default=None, max_length=512)
    enabled: bool = True


class ToolEnabledPatch(BaseModel):
    enabled: bool


class PluginDiscoverRequest(BaseModel):
    url: str = Field(..., max_length=1024, description="Website URL or domain to probe")


class PluginInstallRequest(BaseModel):
    id: Optional[str] = None
    name: str
    kind: str = "openapi"
    description: str = ""
    icon: Optional[str] = None
    spec_url: Optional[str] = None
    spec_raw: Optional[Dict[str, Any]] = None
    base_url: Optional[str] = None
    command: Optional[str] = None
    args: List[str] = Field(default_factory=list)
    env: Dict[str, str] = Field(default_factory=dict)
    env_allowlist: List[str] = Field(default_factory=list)
    auth_type: str = "none"
    token: Optional[str] = None
    header_name: Optional[str] = None


class PluginConfigureRequest(BaseModel):
    token: Optional[str] = Field(default=None, max_length=2048)
    header_name: Optional[str] = Field(default=None, max_length=128)
    env: Optional[Dict[str, str]] = None
    env_allowlist: Optional[List[str]] = None


class PluginToggleRequest(BaseModel):
    enabled: bool
    trusted: Optional[bool] = None


class ClaudeImportRequest(BaseModel):
    config: Any


class SessionCreate(BaseModel):
    title: str = Field(default="New session", max_length=180)
    project_id: Optional[str] = Field(default=None, max_length=160)
    active_backend: str = Field(default="", max_length=160)


class SessionPatch(BaseModel):
    title: Optional[str] = Field(default=None, max_length=180)
    project_id: Optional[str] = Field(default=None, max_length=160)
    active_backend: Optional[str] = Field(default=None, max_length=160)
    pinned: Optional[bool] = None
    archived: Optional[bool] = None


def _state_dir() -> Path:
    configured = os.getenv("MAKIMA_STATE_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".makima" / "state"


def _ui_state_path() -> Path:
    """Return the user-scoped state path, overridable for tests and deployments."""
    configured = os.getenv("MAKIMA_UI_STATE_PATH")
    if configured:
        return Path(configured)
    return _state_dir() / "ui_state.json"


def _session_db_path() -> Path:
    configured = os.getenv("MAKIMA_SESSION_DB_PATH")
    if configured:
        return Path(configured)
    return _state_dir() / "sessions.sqlite3"


def _allowed_ui_origins() -> list[str]:
    """Return explicit local origins; provider credentials never cross this boundary."""
    configured = os.getenv("MAKIMA_UI_ALLOWED_ORIGINS", "")
    if configured.strip():
        return [item.strip().rstrip("/") for item in configured.split(",") if item.strip()]

    ports: list[int] = []
    try:
        gateway_cfg = get_app_settings().gateway
        gw_port = int(getattr(gateway_cfg, "port", 8080))
        if 1 <= gw_port <= 65535:
            ports.append(gw_port)
        gw_host = str(getattr(gateway_cfg, "host", "") or "").strip()
    except Exception:
        gw_host = ""

    for env_key in ("MAKIMA_PORT", "PORT"):
        raw_port = os.getenv(env_key, "").strip()
        if raw_port.isdigit():
            parsed_port = int(raw_port)
            if 1 <= parsed_port <= 65535 and parsed_port not in ports:
                ports.append(parsed_port)

    for default_port in (8000, 5173):
        if default_port not in ports:
            ports.append(default_port)

    hosts = ["127.0.0.1", "localhost"]
    if gw_host and gw_host not in {"0.0.0.0", "::", "*"} and gw_host not in hosts:
        hosts.append(gw_host)

    origins: list[str] = []
    for port in ports:
        for host in hosts:
            origin = f"http://{host}:{port}"
            if origin not in origins:
                origins.append(origin)
    return origins


def _ui_dist_path() -> Path:
    configured = os.getenv("MAKIMA_UI_DIST_DIR", "")
    if configured.strip():
        return Path(configured).expanduser().resolve()
    repo_root = Path(__file__).resolve().parents[2]
    new_dist = repo_root / "apps" / "chat_ui_new" / "dist"
    legacy_dist = repo_root / "apps" / "chat_ui" / "dist"
    if new_dist.is_dir() or not legacy_dist.is_dir():
        return new_dist
    return legacy_dist


def _read_ui_state(path: Path) -> Dict[str, Any]:
    try:
        if path.exists():
            value = json.loads(path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError) as exc:
        logger.warning("Ignoring unreadable UI state at %s: %s", path, exc)
    return {}


def _write_ui_state(path: Path, state: Dict[str, Any]) -> None:
    """Persist UI-only state atomically without writing provider credentials."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="ui_state_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _env_file_path() -> Path:
    configured = os.getenv("MAKIMA_ENV_FILE", "")
    if configured.strip():
        return Path(configured).expanduser().resolve()
    return Path(__file__).resolve().parents[2] / ".env"


def _persist_env_key(key: str, value: str) -> None:
    """Saves a credential or setting to the persistent server-side .env file."""
    try:
        import dotenv
        env_path = _env_file_path()
        if not env_path.exists():
            env_path.parent.mkdir(parents=True, exist_ok=True)
            env_path.touch(mode=0o600)
        dotenv.set_key(str(env_path), key, value)
    except Exception as exc:
        logger.warning(f"Could not persist {key} to .env: {exc}")


def _remove_env_key(key: str) -> None:
    """Removes a credential from the persistent server-side .env file."""
    try:
        import dotenv
        env_path = _env_file_path()
        if env_path.exists():
            dotenv.unset_key(str(env_path), key)
    except Exception as exc:
        logger.warning(f"Could not remove {key} from .env: {exc}")


def create_app(
    engine: Optional[HermesAgentEngine] = None,
    registry: Optional[ToolRegistry] = None,
    ui_state_path: Optional[Path] = None,
    ui_dist_path: Optional[Path] = None,
    plugin_manager: Optional[Any] = None,
    session_db_path: Optional[Path] = None,
) -> FastAPI:
    """
    Factory function creating and configuring the Makima v2 FastAPI application.

    Args:
        engine: Optional pre-configured HermesAgentEngine instance.
        registry: Optional pre-configured ToolRegistry instance.

    Returns:
        Configured FastAPI application instance.
    """
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Startup sequence
        # On Windows, disable QuickEdit mode to prevent console mouse clicks from pausing the event loop
        if os.name == "nt":
            try:
                import ctypes
                kernel32 = ctypes.windll.kernel32
                h_in = kernel32.GetStdHandle(-10)
                mode = ctypes.c_ulong()
                if kernel32.GetConsoleMode(h_in, ctypes.byref(mode)):
                    kernel32.SetConsoleMode(h_in, (mode.value & ~0x0040) | 0x0080)
            except Exception:
                pass
        if hasattr(app.state, "plugin_manager") and app.state.plugin_manager:
            try:
                await app.state.plugin_manager.load_all(app.state.registry)
            except Exception as exc:
                logger.warning(f"Error loading plugins on startup: {exc}")

        async def _warmup_runtime() -> None:
            try:
                # Defer slightly so ephemeral TestClient requests complete before loading heavy ONNX models.
                await asyncio.sleep(0.25)
                eng = getattr(app.state, "engine", None)
                reg = getattr(app.state, "registry", None)
                router = getattr(eng, "router", None) if eng is not None else None
                if type(router) is not ParetoRouter:
                    return
                if hasattr(router, "initialize") and not getattr(router, "_initialized", False):
                    await router.initialize()
                selector = getattr(eng, "tool_selector", None) if eng is not None else None
                if selector is not None and reg is not None and hasattr(selector, "warmup"):
                    schemas = reg.get_schemas()
                    meta = {
                        str(getattr(t, "name", "")): t
                        for t in reg.list_tools()
                        if getattr(t, "name", None)
                    }
                    await selector.warmup(schemas, tool_metadata=meta)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Startup warmup skipped cleanly: %s", exc)

        async def _idle_consolidation_loop() -> None:
            try:
                await asyncio.sleep(5.0)
                eng = getattr(app.state, "engine", None)
                router = getattr(eng, "router", None) if eng is not None else None
                consolidator = getattr(eng, "sleep_consolidator", None) if eng is not None else None
                if type(router) is not ParetoRouter or consolidator is None:
                    return
                mem_cfg = getattr(get_app_settings(), "memory", None)
                idle_s = int(
                    getattr(eng, "memory_idle_seconds", None)
                    or getattr(mem_cfg, "consolidation_idle_seconds", 60)
                )
                sweep_minutes = int(getattr(mem_cfg, "consolidation_sweep_minutes", 10))
                sweep_interval_s = max(60, sweep_minutes * 60)
                while True:
                    await asyncio.sleep(sweep_interval_s)
                    await consolidator.sweep_idle_sessions(idle_seconds=idle_s)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Idle sleep-consolidation sweep stopped cleanly: %s", exc)

        warmup_task = asyncio.create_task(_warmup_runtime(), name="neurix_startup_warmup")
        sweep_task = asyncio.create_task(_idle_consolidation_loop(), name="neurix_sleep_consolidation_sweep")
        app.state.active_tasks.add(warmup_task)
        app.state.active_tasks.add(sweep_task)
        warmup_task.add_done_callback(app.state.active_tasks.discard)
        sweep_task.add_done_callback(app.state.active_tasks.discard)
        try:
            yield
        finally:
            for bg_task in (warmup_task, sweep_task):
                if not bg_task.done():
                    bg_task.cancel()
            await asyncio.gather(warmup_task, sweep_task, return_exceptions=True)
        # Teardown sequence
        # 0. Cancel active background execution tasks
        if hasattr(app.state, "active_tasks") and app.state.active_tasks:
            for t in list(app.state.active_tasks):
                if not t.done():
                    t.cancel()

        # 1. Drain & close shared HTTP client pool
        try:
            await close_shared_client()
        except Exception as exc:
            logger.debug(f"Error closing shared HTTP pool: {exc}")

        # 2. Provider client pools
        if hasattr(app.state, "engine") and app.state.engine:
            if hasattr(app.state.engine, "stop_memory_consolidation"):
                try:
                    await app.state.engine.stop_memory_consolidation()
                except Exception as exc:
                    logger.debug(f"Error stopping memory consolidation: {exc}")
            if hasattr(app.state.engine, "router") and app.state.engine.router:
                if hasattr(app.state.engine.router, "close"):
                    try:
                        res = app.state.engine.router.close()
                        if asyncio.iscoroutine(res):
                            await res
                    except Exception as exc:
                        logger.debug(f"Error closing provider router: {exc}")

            # 3. SQLite WAL connections (EpisodicMemory.close())
            if hasattr(app.state.engine, "episodic_memory") and app.state.engine.episodic_memory:
                try:
                    await app.state.engine.episodic_memory.close()
                except Exception as exc:
                    logger.debug(f"Error closing episodic memory: {exc}")
            if getattr(app.state.engine, "core_store", None) is not None:
                try:
                    await app.state.engine.core_store.close()
                except Exception as exc:
                    logger.debug(f"Error closing core memory store: {exc}")
            if getattr(app.state.engine, "vector_search", None) is not None:
                try:
                    await app.state.engine.vector_search.close()
                except Exception as exc:
                    logger.debug(f"Error closing vector memory: {exc}")

        # 4. Browser child processes
        try:
            from makima.tools.browser import automation
            await automation.close_browser_controller()
        except Exception as exc:
            logger.debug(f"Error closing browser controller: {exc}")

        # 5. ConPTY terminal shells
        try:
            from makima.tools.terminal import conpty
            if getattr(conpty, "_conpty_manager_instance", None) is not None:
                conpty._conpty_manager_instance.close_all()
        except Exception as exc:
            logger.debug(f"Error closing ConPTY manager: {exc}")

        # 6. Plugin manager close
        if hasattr(app.state, "plugin_manager") and app.state.plugin_manager:
            try:
                await app.state.plugin_manager.close()
            except Exception as exc:
                logger.debug(f"Error closing plugin manager: {exc}")

    app = FastAPI(
        title="NEURIX AI API",
        version=makima.__version__,
        description="Autonomous Multi-Platform AI Desktop Assistant API Server",
        lifespan=lifespan,
    )

    # State tracking. Only UI preferences and control-plane toggles are stored;
    # provider credentials remain in the server environment/configuration.
    app.state.start_time = time.time()
    app.state.engine = engine or build_engine()
    app.state.registry = registry or build_registry()
    app.state.plugin_manager = plugin_manager or build_plugin_manager()
    app.state.ui_state_path = ui_state_path or _ui_state_path()
    app.state.session_store = SessionStore(Path(session_db_path or os.getenv("MAKIMA_SESSION_DB_PATH", str(_session_db_path()))))
    app.state.allowed_ui_origins = _allowed_ui_origins()
    app.state.active_tasks = set()

    # Load persistent server-side .env if present
    env_path = _env_file_path()
    if env_path.exists():
        try:
            import dotenv
            dotenv.load_dotenv(str(env_path), override=False)
        except Exception as exc:
            logger.warning("Failed to load .env from %s: %s", env_path, exc)
    persisted = _read_ui_state(app.state.ui_state_path)
    app.state.ui_settings = {
        "theme": "dark",
        "persona": "NEURIX AI",
        "active_backend": "",
        "language": "en",
        "max_turns": 30,
        "temperature": 0.7,
        "response_density": "balanced",
        "local_session_persistence": True,
        "read_aloud": False,
        "wake_word_enabled": True,
        "jarvis_mode": True,
        "wake_words": ["neurix", "hey neurix", "neurix ai", "jarvis", "suno neurix"],
        "followup_window_s": 10.0,
        "auto_listen_on_start": True,
        "voice_name": "",
        "voice_model": "",
        "voice_speed": 1.0,
        "ws_url": "/ws",
        "system_prompt": "",
        "thinking_mode": "auto",
    }
    persisted_settings = persisted.get("settings", {})
    if isinstance(persisted_settings, dict):
        app.state.ui_settings.update({
            key: persisted_settings[key]
            for key in app.state.ui_settings
            if key in persisted_settings
        })
    app_connectors = {
        "whatsapp": ("WhatsApp Web", "messaging", "phone", "Send and receive WhatsApp messages through the connected desktop session."),
        "telegram": ("Telegram", "messaging", "token", "Send and receive Telegram bot messages and notifications."),
        "github": ("GitHub", "developer", "token", "Repositories, pull requests, commits, issues, and code review."),
        "gdrive": ("Google Drive & Docs", "productivity", "oauth", "Search, read, and work with cloud documents and files."),
        "gmail": ("Gmail", "messaging", "oauth", "Search mail, draft replies, and prepare messages for approval."),
        "spotify": ("Spotify", "media", "oauth", "Search playlists and control playback on the connected player."),
        "slack": ("Slack", "messaging", "token", "Read channels and prepare channel or direct-message actions."),
        "notion": ("Notion", "productivity", "token", "Search notes, pages, databases, and workspace tasks."),
        "discord": ("Discord", "messaging", "token", "Read and prepare messages for connected Discord servers."),
        "youtube": ("YouTube Data", "media", "api_key", "Search videos, transcripts, and media references."),
        "figma": ("Figma", "developer", "token", "Inspect design files and export referenced assets."),
    }
    app.state.connectors = {
        key: {
            "id": key,
            "name": name,
            "category": category,
            "auth_type": auth_type,
            "enabled": False,
            "configured": False,
            "health": "not_configured",
            "description": desc,
            "supported": True,
            "detail": "Configure this integration in the NEURIX AI backend; secrets are never stored in the browser.",
            "last_checked": None,
        }
        for key, (name, category, auth_type, desc) in app_connectors.items()
    }
    for item in persisted.get("connectors", []):
        if isinstance(item, dict) and item.get("id") in app.state.connectors:
            app.state.connectors[item["id"]].update({
                "enabled": bool(item.get("enabled", True)),
                "configured": bool(item.get("configured", False)),
                "health": str(item.get("health", "unknown")),
                "last_checked": item.get("last_checked"),
                "detail": item.get("detail", ""),
            })

    # Auto-sync connectors state with active environment variables on startup
    if os.getenv("GITHUB_TOKEN"):
        app.state.connectors["github"]["configured"] = True
        app.state.connectors["github"]["health"] = "ready"
        if not app.state.connectors["github"].get("detail") or "Authorization is required" in app.state.connectors["github"]["detail"]:
            app.state.connectors["github"]["detail"] = "Connected via saved token."

    if os.getenv("WHATSAPP_PHONE"):
        app.state.connectors["whatsapp"]["configured"] = True
        app.state.connectors["whatsapp"]["health"] = "ready"
        app.state.connectors["whatsapp"]["detail"] = f"Paired with {os.getenv('WHATSAPP_PHONE')}."

    if os.getenv("DISCORD_BOT_TOKEN"):
        app.state.connectors["discord"]["configured"] = True
        app.state.connectors["discord"]["health"] = "ready"

    if os.getenv("TELEGRAM_BOT_TOKEN"):
        app.state.connectors["telegram"]["configured"] = True
        app.state.connectors["telegram"]["health"] = "ready"

    if os.getenv("SPOTIFY_CLIENT_ID"):
        app.state.connectors["spotify"]["configured"] = True
        app.state.connectors["spotify"]["health"] = "ready"

    app.state.disabled_tools = set(
        str(name) for name in persisted.get("disabled_tools", []) if isinstance(name, str)
    )

    def persist_control_plane() -> None:
        _write_ui_state(app.state.ui_state_path, {
            "settings": dict(app.state.ui_settings),
            "connectors": list(app.state.connectors.values()),
            "disabled_tools": sorted(app.state.disabled_tools),
        })

    # 1. Only the Vite development server is cross-origin; production is same-origin.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app.state.allowed_ui_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    # 2. Include Real-time WebSocket Route
    app.include_router(ws_router)
    app.include_router(voice_ws_router)

    # -----------------------------------------------------------------------
    # REST Endpoints
    # -----------------------------------------------------------------------

    @app.get("/health", tags=["System"])
    async def health_check() -> Dict[str, Any]:
        """Returns server health, application version, and uptime in seconds."""
        uptime = round(time.time() - app.state.start_time, 2)
        return {
            "status": "ok",
            "version": makima.__version__,
            "uptime": uptime,
        }

    @app.get("/api/status", tags=["System"])
    async def system_status(request: Request) -> Dict[str, Any]:
        """Returns live hardware metrics and Pareto provider availability."""
        # System Hardware Telemetry via psutil
        cpu_pct = psutil.cpu_percent(interval=None)
        mem = psutil.virtual_memory()
        mem_used_gb = round(mem.used / (1024**3), 2)
        mem_total_gb = round(mem.total / (1024**3), 2)

        sys_drive = os.getenv("SystemDrive", "C:")
        if not sys_drive.endswith("\\"):
            sys_drive += "\\"
        try:
            disk_pct = psutil.disk_usage(sys_drive).percent
        except Exception:
            disk_pct = 0.0

        # Provider Status from Engine Router
        eng: Optional[HermesAgentEngine] = request.app.state.engine
        router = getattr(eng, "router", None) if eng else None
        if router is None:
            router = ParetoRouter()
        
        if hasattr(router, "discover_live_models"):
            try:
                await router.discover_live_models()
            except Exception as exc:
                logger.debug("Live model discovery during status poll skipped: %s", exc)

        backends_status: Dict[str, Any] = {}

        for name, provider in router._providers.items():
            backend_cfg = provider.config
            is_avail = False
            if provider:
                avail_val = getattr(provider, "is_available", False)
                is_avail = avail_val() if callable(avail_val) else bool(avail_val)

            cb_state = "unknown"
            if provider and hasattr(provider, "circuit_breaker"):
                cb_state = provider.circuit_breaker.state.name

            cache_strat = "none"
            if provider and hasattr(provider, "cache_strategy"):
                cache_strat = getattr(provider.cache_strategy, "value", str(provider.cache_strategy))

            backends_status[name] = {
                "id": name,
                "adapter": backend_cfg.adapter,
                "model": backend_cfg.model,
                "available": is_avail,
                "status": "available" if is_avail else "unavailable",
                "quota_exhausted": cb_state == "OPEN",
                "circuit_breaker": cb_state,
                "latency_tier": backend_cfg.latency_tier,
                "cache_strategy": cache_strat,
            }

        return {
            "status": "operational",
            "system": {
                "cpu_percent": cpu_pct,
                "ram_percent": mem.percent,
                "ram_used_gb": mem_used_gb,
                "ram_total_gb": mem_total_gb,
                "disk_percent": disk_pct,
            },
            "providers": {
                "configured_backends": len(backends_status),
                "backends": backends_status,
                "cache": get_cache_manager().metrics.get_summary(),
            },
            "settings": request.app.state.ui_settings,
        }

    @app.get("/api/settings", tags=["Settings"])
    async def get_settings(request: Request) -> Dict[str, Any]:
        return {"settings": dict(request.app.state.ui_settings)}

    @app.get("/api/sessions", tags=["Sessions"])
    async def list_sessions(request: Request, q: str = "", include_archived: bool = False, limit: int = 100) -> Dict[str, Any]:
        return {"sessions": request.app.state.session_store.list_sessions(q, include_archived, limit)}

    @app.get("/api/sessions/search", tags=["Sessions"])
    async def search_sessions(request: Request, q: str = "", limit: int = 100) -> Dict[str, Any]:
        return {"sessions": request.app.state.session_store.list_sessions(q, True, limit)}

    @app.post("/api/sessions", tags=["Sessions"])
    async def create_session(request: Request, body: SessionCreate) -> Dict[str, Any]:
        return {"session": request.app.state.session_store.create_session(body.title, body.project_id, body.active_backend)}

    @app.get("/api/sessions/{session_id}/export", tags=["Sessions"])
    async def export_session(request: Request, session_id: str) -> Dict[str, Any]:
        exported = request.app.state.session_store.export_session(session_id)
        if exported is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        return exported

    @app.get("/api/sessions/{session_id}", tags=["Sessions"])
    async def get_session(request: Request, session_id: str) -> Dict[str, Any]:
        session = request.app.state.session_store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        return {"session": session}

    @app.patch("/api/sessions/{session_id}", tags=["Sessions"])
    async def patch_session(request: Request, session_id: str, body: SessionPatch) -> Dict[str, Any]:
        session = request.app.state.session_store.update_session(session_id, **body.model_dump(exclude_none=True))
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        return {"session": session}

    @app.delete("/api/sessions/{session_id}", tags=["Sessions"])
    async def delete_session(request: Request, session_id: str) -> Dict[str, Any]:
        if not request.app.state.session_store.delete_session(session_id):
            raise HTTPException(status_code=404, detail="Session not found.")
        return {"deleted": True, "id": session_id}


    @app.post("/api/settings", tags=["Settings"])
    async def update_settings(request: Request, patch: SettingsPatch) -> Dict[str, Any]:
        updates = patch.model_dump(exclude_none=True)
        request.app.state.ui_settings.update(updates)
        persist_control_plane()
        return {"settings": dict(request.app.state.ui_settings), "saved": True}

    @app.get("/api/connectors", tags=["Settings"])
    async def list_connectors(request: Request) -> Dict[str, Any]:
        return {"connectors": list(request.app.state.connectors.values())}

    @app.post("/api/connectors/{connector_id}", tags=["Settings"])
    async def update_connector(request: Request, connector_id: str, patch: ConnectorPatch) -> Dict[str, Any]:
        connector = request.app.state.connectors.get(connector_id)
        if connector is None:
            raise HTTPException(status_code=404, detail=f"Unknown connector '{connector_id}'.")
        previous = connector["enabled"]
        try:
            connector["enabled"] = patch.enabled
            connector["health"] = "ready" if patch.enabled and connector.get("configured") else "not_configured" if patch.enabled else "disabled"
            connector["detail"] = "Connected and ready." if connector.get("configured") else "Enabled, but credentials or OAuth authorization are still required." if patch.enabled else "Integration disabled by user."
            connector["last_checked"] = time.time()
            persist_control_plane()
            return {"connector": dict(connector), "saved": True}
        except Exception:
            connector["enabled"] = previous
            raise

    @app.post("/api/connectors/{connector_id}/check", tags=["Settings"])
    async def check_connector(request: Request, connector_id: str) -> Dict[str, Any]:
        connector = request.app.state.connectors.get(connector_id)
        if connector is None:
            raise HTTPException(status_code=404, detail=f"Unknown connector '{connector_id}'.")
        connector["last_checked"] = time.time()
        connector["health"] = "ready" if connector["enabled"] and connector.get("configured") else "not_configured" if connector["enabled"] else "disabled"
        connector["detail"] = (
            "Integration is connected and ready."
            if connector["enabled"] and connector.get("configured") else "Authorization is required before this integration can run."
            if connector["enabled"] else "Enable the integration before checking its health."
        )
        persist_control_plane()
        return {"connector": dict(connector), "ok": bool(connector["enabled"] and connector.get("configured"))}

    @app.post("/api/connectors/{connector_id}/configure", tags=["Settings"])
    async def configure_connector(request: Request, connector_id: str, body: ConnectorConfigureRequest) -> Dict[str, Any]:
        connector = request.app.state.connectors.get(connector_id)
        if connector is None:
            raise HTTPException(status_code=404, detail=f"Unknown connector '{connector_id}'.")

        cred = body.credential.strip()
        if not cred:
            raise HTTPException(status_code=400, detail="Credential or token cannot be empty.")

        username_display = ""
        # Specific connector verification logic
        if connector_id == "github":
            try:
                client = await get_shared_client()
                gh_res = await client.get(
                    "https://api.github.com/user",
                    headers={
                        "Authorization": f"Bearer {cred}",
                        "User-Agent": "NEURIX-AI-Desktop-Assistant",
                        "Accept": "application/vnd.github+json",
                    },
                    timeout=8.0,
                )
                if gh_res.status_code == 200:
                    gh_data = gh_res.json()
                    login = gh_data.get("login", "")
                    username_display = f"@{login}"
                elif gh_res.status_code == 401:
                    raise HTTPException(status_code=400, detail="Invalid GitHub token (401 Unauthorized). Check permissions at github.com/settings/tokens.")
                else:
                    raise HTTPException(status_code=400, detail=f"GitHub API error ({gh_res.status_code}): {gh_res.text[:120]}")
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Could not reach GitHub API to verify token: {exc}")

            os.environ["GITHUB_TOKEN"] = cred
            connector["detail"] = f"Connected as {username_display}."
            _persist_env_key("GITHUB_TOKEN", cred)

        elif connector_id == "whatsapp":
            os.environ["WHATSAPP_PHONE"] = cred
            _persist_env_key("WHATSAPP_PHONE", cred)
            if body.bridge_url:
                os.environ["WHATSAPP_BRIDGE_URL"] = body.bridge_url.strip()
                _persist_env_key("WHATSAPP_BRIDGE_URL", body.bridge_url.strip())
            connector["detail"] = f"Paired with {cred}."

        elif connector_id in ("discord", "telegram"):
            env_var = "DISCORD_BOT_TOKEN" if connector_id == "discord" else "TELEGRAM_BOT_TOKEN"
            os.environ[env_var] = cred
            _persist_env_key(env_var, cred)
            connector["detail"] = f"Token configured ({cred[:4]}...{cred[-4:] if len(cred) > 8 else ''})."

        elif connector_id == "spotify":
            os.environ["SPOTIFY_CLIENT_ID"] = cred
            _persist_env_key("SPOTIFY_CLIENT_ID", cred)
            connector["detail"] = "Client ID configured."

        else:
            connector["detail"] = "Credential configured."

        connector["enabled"] = True
        connector["configured"] = True
        connector["health"] = "ready"
        connector["last_checked"] = time.time()
        persist_control_plane()

        return {
            "ok": True,
            "connector": dict(connector),
            "message": f"Successfully authorized {connector['name']}!" + (f" ({username_display})" if username_display else ""),
        }

    @app.post("/api/connectors/{connector_id}/disconnect", tags=["Settings"])
    async def disconnect_connector(request: Request, connector_id: str) -> Dict[str, Any]:
        connector = request.app.state.connectors.get(connector_id)
        if connector is None:
            raise HTTPException(status_code=404, detail=f"Unknown connector '{connector_id}'.")

        connector["configured"] = False
        connector["health"] = "not_configured"
        connector["detail"] = "Authorization is required before this integration can run."
        connector["last_checked"] = time.time()

        if connector_id == "github":
            os.environ.pop("GITHUB_TOKEN", None)
            _remove_env_key("GITHUB_TOKEN")
        elif connector_id == "whatsapp":
            os.environ.pop("WHATSAPP_PHONE", None)
            _remove_env_key("WHATSAPP_PHONE")
            os.environ.pop("WHATSAPP_BRIDGE_URL", None)
            _remove_env_key("WHATSAPP_BRIDGE_URL")
        elif connector_id == "discord":
            os.environ.pop("DISCORD_BOT_TOKEN", None)
            _remove_env_key("DISCORD_BOT_TOKEN")
        elif connector_id == "telegram":
            os.environ.pop("TELEGRAM_BOT_TOKEN", None)
            _remove_env_key("TELEGRAM_BOT_TOKEN")
        elif connector_id == "spotify":
            os.environ.pop("SPOTIFY_CLIENT_ID", None)
            _remove_env_key("SPOTIFY_CLIENT_ID")

        persist_control_plane()
        return {"ok": True, "connector": dict(connector), "message": f"{connector['name']} disconnected."}

    @app.get("/api/tools", tags=["Tools"])
    async def list_tools(request: Request) -> Dict[str, Any]:
        """Returns list of registered tools and their synthesized JSON schemas."""
        reg: ToolRegistry = request.app.state.registry or get_registry(auto_discover=True)
        # The UI must show disabled primary tools so they can be re-enabled, while
        # revealing their conditional fallbacks if the primary is currently disabled.
        all_tool_objects = reg.list_tools()
        disabled_names = set(request.app.state.disabled_tools)
        enabled_names = {
            tool.name for tool in all_tool_objects if tool.name not in disabled_names
        }
        visible_tool_objects = [
            tool for tool in all_tool_objects
            if not getattr(tool, "fallback_for", None)
            or str(tool.fallback_for) not in enabled_names
        ]
        schemas = [tool.to_schema(format="openai") for tool in visible_tool_objects]
        tools = []
        tool_objects = {tool.name: tool for tool in all_tool_objects}
        for schema in schemas:
            fn = schema.get("function", {})
            name = fn.get("name", "")
            tool = tool_objects.get(name)
            description = fn.get("description", "")
            text = f"{name} {description}".lower()
            risk_info = classify_tool_risk(name, None, tool_obj=tool)
            is_destructive = bool(risk_info.get("destructive"))
            tags = list(getattr(tool, "tags", []) or [])
            category = tags[0] if tags else ("system" if any(x in text for x in ("file", "desktop", "shell")) else "general")
            tools.append({
                **schema,
                "enabled": name not in request.app.state.disabled_tools,
                "category": category,
                "is_destructive": is_destructive,
                "risk_level": risk_info.get("risk_level", "low"),
                "requires_approval": bool(risk_info.get("requires_approval")),
                "live": True,
                "source": "native",
                "status": "disabled" if name in request.app.state.disabled_tools else "ready",
            })
        return {
            "tools": tools,
            "count": len(schemas),
        }

    @app.post("/api/tools/{tool_name}/enabled", tags=["Tools"])
    async def update_tool_enabled(request: Request, tool_name: str, patch: ToolEnabledPatch) -> Dict[str, Any]:
        reg: ToolRegistry = request.app.state.registry or get_registry(auto_discover=True)
        if tool_name not in reg.list_names():
            raise HTTPException(status_code=404, detail=f"Unknown tool '{tool_name}'.")
        if patch.enabled:
            request.app.state.disabled_tools.discard(tool_name)
        else:
            request.app.state.disabled_tools.add(tool_name)
        persist_control_plane()
        return {"name": tool_name, "enabled": patch.enabled, "saved": True}

    @app.post("/api/tools/{tool_name}/check", tags=["Tools"])
    async def check_tool(request: Request, tool_name: str) -> Dict[str, Any]:
        reg: ToolRegistry = request.app.state.registry or get_registry(auto_discover=True)
        if tool_name not in reg.list_names():
            raise HTTPException(status_code=404, detail=f"Unknown tool '{tool_name}'.")
        return {
            "name": tool_name,
            "ok": tool_name not in request.app.state.disabled_tools,
            "enabled": tool_name not in request.app.state.disabled_tools,
            "status": "ready" if tool_name not in request.app.state.disabled_tools else "disabled",
        }

    def _serialize_plugin(manifest: PluginManifest) -> Dict[str, Any]:
        """Serialize PluginManifest for UI without leaking secret tokens."""
        data = manifest.to_dict()
        header_name = (manifest.auth_config or {}).get("header_name")
        if header_name:
            data["header_name"] = str(header_name)
        return data

    @app.get("/api/plugins", tags=["Plugins"])
    async def list_plugins(request: Request) -> Dict[str, Any]:
        """List all installed plugins (Local, MCP, OpenAPI actions)."""
        pm = request.app.state.plugin_manager
        items = pm.manifests()
        return {
            "plugins": [_serialize_plugin(m) for m in items],
            "count": len(items),
        }

    @app.get("/api/plugins/catalog", tags=["Plugins"])
    async def get_catalog(url: Optional[str] = None) -> Dict[str, Any]:
        """Returns the curated 1-click marketplace catalog or fetches from a custom registry URL."""
        from makima.plugins import fetch_external_catalog, get_marketplace_catalog
        if url and url.strip():
            target_url = url.strip()
            try:
                items = await fetch_external_catalog(target_url)
                return {
                    "catalog": items,
                    "count": len(items),
                    "source": target_url,
                }
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Failed to fetch registry from '{target_url}': {e}")

        items = get_marketplace_catalog()
        return {
            "catalog": items,
            "count": len(items),
            "source": "official",
        }

    @app.post("/api/plugins/discover", tags=["Plugins"])
    async def discover_plugin(body: PluginDiscoverRequest) -> Dict[str, Any]:
        """Probes a website or domain for ChatGPT plugin manifests or OpenAPI specifications."""
        from makima.plugins import discover_plugin_or_api
        res = await discover_plugin_or_api(body.url)
        return res.to_dict()

    @app.post("/api/plugins/install", tags=["Plugins"])
    async def install_plugin(request: Request, body: PluginInstallRequest) -> Dict[str, Any]:
        """Installs a plugin from discovery result, marketplace, or custom spec."""
        pm = request.app.state.plugin_manager
        reg: ToolRegistry = request.app.state.registry or get_registry(auto_discover=True)
        from makima.plugins import PluginManifest
        
        plugin_id = body.id or body.name.lower().replace(" ", "_")
        auth_cfg = {}
        if body.header_name and body.header_name.strip():
            auth_cfg["header_name"] = body.header_name.strip()

        target_env = dict(body.env or {})
        token_to_save = body.token.strip() if body.token and body.token.strip() else None

        manifest = PluginManifest(
            id=plugin_id,
            name=body.name,
            kind=body.kind,
            enabled=True,
            trusted=True,
            description=body.description,
            icon=body.icon,
            spec_url=body.spec_url,
            spec_raw=body.spec_raw,
            base_url=body.base_url,
            command=body.command,
            args=tuple(body.args),
            env=target_env or None,
            env_allowlist=tuple(body.env_allowlist or ()),
            auth_type=body.auth_type,
            auth_config=auth_cfg,
        )

        try:
            saved = pm.save_manifest(manifest, secret_token=token_to_save)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await pm.load_all(reg)
        refreshed = pm.get_manifest(saved.id or saved.name) or saved
        return {
            "ok": True,
            "plugin": _serialize_plugin(refreshed),
            "message": f"Plugin '{body.name}' installed and activated.",
        }

    @app.post("/api/plugins/{plugin_id}/toggle", tags=["Plugins"])
    async def toggle_plugin(request: Request, plugin_id: str, body: PluginToggleRequest) -> Dict[str, Any]:
        """Toggles enablement (and explicit user trust when enabling) of an installed plugin."""
        pm = request.app.state.plugin_manager
        try:
            manifest = pm.get_manifest(plugin_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not manifest:
            raise HTTPException(status_code=404, detail=f"Plugin '{plugin_id}' not found.")

        next_trusted = (
            body.trusted
            if body.trusted is not None
            else (True if body.enabled else manifest.trusted)
        )
        updated = PluginManifest(
            **{**manifest.__dict__, "enabled": body.enabled, "trusted": next_trusted}
        )
        try:
            saved = pm.save_manifest(updated)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        reg: ToolRegistry = request.app.state.registry or get_registry(auto_discover=True)
        await pm.load_all(reg)
        refreshed = pm.get_manifest(saved.id or saved.name) or saved
        return {"ok": True, "plugin": _serialize_plugin(refreshed), "enabled": body.enabled}

    @app.post("/api/plugins/{plugin_id}/configure", tags=["Plugins"])
    async def configure_plugin(request: Request, plugin_id: str, body: PluginConfigureRequest) -> Dict[str, Any]:
        """Updates credentials or environment variables for a plugin."""
        pm = request.app.state.plugin_manager
        try:
            manifest = pm.get_manifest(plugin_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not manifest:
            raise HTTPException(status_code=404, detail=f"Plugin '{plugin_id}' not found.")

        updated_auth = dict(manifest.auth_config)
        if body.header_name is not None:
            cleaned_header = body.header_name.strip()
            if cleaned_header:
                updated_auth["header_name"] = cleaned_header
            else:
                updated_auth.pop("header_name", None)

        updated_env = dict(manifest.env or {})
        if body.env:
            updated_env.update(body.env)

        updated_allowlist = (
            tuple(body.env_allowlist)
            if body.env_allowlist is not None
            else tuple(getattr(manifest, "env_allowlist", ()) or ())
        )

        updated = PluginManifest(
            **{
                **manifest.__dict__,
                "auth_config": updated_auth,
                "env": updated_env or None,
                "env_allowlist": updated_allowlist,
            }
        )
        cleaned_token = body.token.strip() if body.token and body.token.strip() else None
        try:
            saved = pm.save_manifest(updated, secret_token=cleaned_token)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        reg: ToolRegistry = request.app.state.registry or get_registry(auto_discover=True)
        await pm.load_all(reg)
        refreshed = pm.get_manifest(saved.id or saved.name) or saved
        return {"ok": True, "plugin": _serialize_plugin(refreshed), "message": "Credentials updated successfully."}

    @app.delete("/api/plugins/{plugin_id}", tags=["Plugins"])
    async def uninstall_plugin(request: Request, plugin_id: str) -> Dict[str, Any]:
        """Uninstalls and removes a plugin."""
        pm = request.app.state.plugin_manager
        try:
            deleted = pm.delete_manifest(plugin_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Plugin '{plugin_id}' not found.")
        return {"ok": True, "message": f"Plugin '{plugin_id}' uninstalled."}

    @app.post("/api/plugins/import/claude", tags=["Plugins"])
    async def import_claude(request: Request, body: ClaudeImportRequest) -> Dict[str, Any]:
        """Imports MCP servers from a Claude Desktop config JSON (staged untrusted until enabled)."""
        from makima.plugins import import_claude_desktop_config
        manifests = import_claude_desktop_config(body.config)
        pm = request.app.state.plugin_manager
        reg: ToolRegistry = request.app.state.registry or get_registry(auto_discover=True)
        saved_manifests = []
        for m in manifests:
            try:
                saved_manifests.append(pm.save_manifest(m))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        await pm.load_all(reg)
        return {
            "ok": True,
            "imported_count": len(saved_manifests),
            "plugins": [_serialize_plugin(m) for m in saved_manifests],
            "message": (
                f"Imported {len(saved_manifests)} MCP server(s) from Claude Desktop config. "
                "Enable each server in the Installed tab to approve and connect."
            ),
        }

    @app.post("/api/plugins/sync", tags=["Plugins"])
    async def sync_plugins(request: Request) -> Dict[str, Any]:
        """Refreshes and synchronizes all active plugins and tools."""
        pm = request.app.state.plugin_manager
        reg: ToolRegistry = request.app.state.registry or get_registry(auto_discover=True)
        loaded = await pm.load_all(reg)
        return {"ok": True, "loaded": loaded}

    @app.get("/api/voice/capabilities", tags=["Voice"])
    async def voice_capabilities() -> Dict[str, Any]:
        from makima.config import get_settings
        from makima.voice.gemini_live import get_live_model, get_live_models_catalog, get_fallback_live_catalog
        configured_settings = get_settings()
        api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not api_key and hasattr(configured_settings, "providers") and hasattr(configured_settings.providers, "backends"):
            g_backend = configured_settings.providers.backends.get("gemini")
            if g_backend:
                api_key = getattr(g_backend, "api_key", None)

        has_server_key = bool(api_key)
        current_model = get_live_model()
        live_catalog = await get_live_models_catalog(api_key=api_key) if has_server_key else []
        if not live_catalog:
            live_catalog = get_fallback_live_catalog()

        return {
            "model": current_model,
            "live_models": live_catalog,
            "server_ready": has_server_key,
            "voices": ["Aoede", "Kore", "Puck", "Fenrir", "Charon"],
            "input_sample_rate_hz": 16000,
            "output_sample_rate_hz": 24000,
            "credentials_exposed": False,
        }

    @app.get("/api/diagnostics", tags=["System"])
    async def diagnostics(request: Request) -> Dict[str, Any]:
        """Return exportable, credential-free control-plane diagnostics."""
        from makima.core.telemetry import get_telemetry
        tel = get_telemetry()
        return {
            "health": await health_check(),
            "settings": dict(request.app.state.ui_settings),
            "connectors": list(request.app.state.connectors.values()),
            "disabled_tools": sorted(request.app.state.disabled_tools),
            "telemetry": tel.get_recent(100),
            "credentials_exposed": False,
        }

    @app.get("/api/telemetry", tags=["System"])
    async def get_telemetry_events(n: int = 50) -> Dict[str, Any]:
        """Returns the last N telemetry events from the in-memory ring buffer."""
        from makima.core.telemetry import get_telemetry
        tel = get_telemetry()
        events = tel.get_recent(max(1, min(500, n)))
        return {
            "events": events,
            "count": len(events),
            "buffer_total": tel.get_event_count(),
        }

    @app.post("/api/chat", response_model=ChatResponse, tags=["Chat"])
    async def chat_endpoint(request: Request, body: ChatRequest) -> ChatResponse:
        """Executes an autonomous Hermes turn or conversation run."""
        eng: Optional[HermesAgentEngine] = request.app.state.engine
        if eng is None:
            # Lazy initialize engine
            eng = build_engine(registry=request.app.state.registry)
            request.app.state.engine = eng

        effective_prompt = body.prompt or body.message
        if not effective_prompt and not body.messages:
            raise HTTPException(
                status_code=400,
                detail="Either 'prompt' or non-empty 'messages' must be provided.",
            )

        try:
            reg = request.app.state.registry or get_registry(auto_discover=True)
            # REST chat must enforce the same disabled-tool state and shared
            # execution guardrails as WebSocket chat and Gemini Live voice.
            execution_gateway = ToolExecutionGateway(
                reg,
                lambda: getattr(request.app.state, "disabled_tools", set()),
                approval_policy="fail_closed",
            )
            ui_cfg = getattr(request.app.state, "ui_settings", {}) or {}
            active_task = body.task or "fast_chat"
            raw_backend = (
                body.preferred_backend
                or body.backend
                or ui_cfg.get("active_backend")
                or None
            )
            preferred_backend = (
                str(raw_backend).strip()
                if raw_backend and str(raw_backend).strip().lower() != "auto"
                else None
            )

            # Parse messages if provided, otherwise rehydrate combined EpisodicMemory + SessionStore
            parsed_messages: Optional[List[Message]] = None
            if body.messages:
                parsed_messages = [
                    Message(
                        role=m.get("role", "user"),
                        content=m.get("content", ""),
                        name=m.get("name"),
                        tool_call_id=m.get("tool_call_id"),
                    )
                    for m in body.messages
                ]
            elif body.session_id:
                session = request.app.state.session_store.get_session(body.session_id)
                if session is None:
                    try:
                        request.app.state.session_store.create_session(
                            title=(effective_prompt or "API Chat")[:60],
                            session_id=body.session_id,
                        )
                    except sqlite3.IntegrityError:
                        pass
                try:
                    parsed_messages = await rehydrate_combined_session_history(
                        engine=eng,
                        session_store=request.app.state.session_store,
                        session_id=body.session_id,
                        current_prompt=effective_prompt,
                        active_task=active_task,
                        preferred_backend=preferred_backend,
                        tool_schemas=execution_gateway.get_schemas(),
                        strip_empty_store=False,
                    )
                except Exception as rehydrate_exc:
                    logger.warning("REST session history rehydration failed for '%s': %s", body.session_id, rehydrate_exc)
                    parsed_messages = []

            user_message_id = f"message_{uuid.uuid4().hex}"
            if body.session_id and effective_prompt:
                if request.app.state.session_store.get_session(body.session_id) is None:
                    try:
                        request.app.state.session_store.create_session(
                            title=effective_prompt[:60],
                            session_id=body.session_id,
                        )
                    except sqlite3.IntegrityError:
                        pass
                request.app.state.session_store.add_message(
                    body.session_id,
                    user_message_id,
                    "user",
                    effective_prompt,
                    metadata={"operation": "chat"},
                )
            result = await eng.run(
                prompt=effective_prompt,
                messages=parsed_messages,
                system_prompt=body.system_prompt or ui_cfg.get("system_prompt") or None,
                tools=execution_gateway,
                tool_executor=execution_gateway.execute,
                task=active_task,
                temperature=body.temperature,
                max_turns=body.max_turns,
                preferred_backend=preferred_backend,
                session_id=body.session_id,
                thinking_mode=ui_cfg.get("thinking_mode"),
                history_preloaded=bool(parsed_messages or body.messages is not None),
            )

            if body.session_id:
                rest_tool_trace: list[str] = []
                for msg_item in result.messages:
                    if getattr(msg_item, "tool_calls", None):
                        for tc in msg_item.tool_calls or []:
                            tc_args = getattr(tc, "arguments", {}) or {}
                            key_parts = [
                                f"{k}='{str(tc_args[k]).strip()[:80]}'"
                                for k in ("action", "url", "query", "selector", "index")
                                if k in tc_args and tc_args[k] is not None
                            ]
                            rest_tool_trace.append(f"{tc.name}({', '.join(key_parts)})")
                request.app.state.session_store.add_message(
                    body.session_id,
                    f"assistant_{uuid.uuid4().hex}",
                    "assistant",
                    result.content,
                    parent_message_id=user_message_id,
                    metadata={
                        "model": result.model_used,
                        "finish_reason": result.finish_reason,
                        "tool_trace": rest_tool_trace[:12],
                    },
                )

            serialized_messages = [
                {
                    "role": m.role,
                    "content": m.content,
                    "name": m.name,
                    "tool_call_id": m.tool_call_id,
                    "tool_calls": [tc.model_dump() for tc in m.tool_calls] if m.tool_calls else None,
                }
                for m in result.messages
            ]

            return ChatResponse(
                content=result.content,
                turn_count=result.turn_count,
                tool_calls_executed=result.tool_calls_executed,
                completed=result.completed,
                finish_reason=result.finish_reason,
                model_used=result.model_used,
                latency_ms=result.latency_ms,
                messages=serialized_messages,
                error=result.error,
            )
        except Exception as exc:
            logger.exception("Error executing chat request: %s", exc)
            raise HTTPException(status_code=500, detail="NEURIX AI could not complete this request.")

    @app.get("/api/workspace/files/{file_path:path}", tags=["Files"])
    async def serve_workspace_file(file_path: str) -> FileResponse:
        """Serve generated documents and workspace artifacts inline with traversal protection."""
        if not file_path or "\x00" in file_path:
            raise HTTPException(status_code=403, detail="Invalid workspace file path.")
        normalized_rel = file_path.replace("\\", "/")
        candidate = Path(file_path)
        if (
            candidate.is_absolute()
            or candidate.drive
            or candidate.anchor
            or re.match(r"^[A-Za-z]:", file_path)
            or normalized_rel.startswith("/")
            or ".." in normalized_rel.split("/")
        ):
            raise HTTPException(status_code=403, detail="Workspace path traversal is not permitted.")
        try:
            ws_dir = get_workspace_dir().resolve()
            target = resolve_safe_path(file_path, workspace_dir=ws_dir)
        except (BoundaryTraversalError, ProtectedCredentialError, ValueError) as exc:
            raise HTTPException(status_code=403, detail=str(exc))

        if not target.exists() or not target.is_file():
            raise HTTPException(status_code=404, detail="Workspace file not found.")

        suffix = target.suffix.lower()
        if suffix == ".pdf":
            media_type = "application/pdf"
        elif suffix in {".html", ".htm"}:
            media_type = "text/html; charset=utf-8"
        else:
            media_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"

        safe_name = target.name.replace('"', "").replace("\r", "").replace("\n", "") or "artifact"
        return FileResponse(
            path=str(target),
            media_type=media_type,
            filename=safe_name,
            content_disposition_type="inline",
        )

    # API and WebSocket routes above take precedence over the built command deck.
    # A missing frontend build must never block an API-only deployment.
    dist = (ui_dist_path or _ui_dist_path()).resolve()
    if os.getenv("MAKIMA_SERVE_UI", "1").lower() not in {"0", "false", "no"}:
        if dist.is_dir() and (dist / "index.html").is_file():
            app.mount("/", StaticFiles(directory=str(dist), html=True), name="makima-ui")
        else:
            @app.get("/", response_class=HTMLResponse, include_in_schema=False)
            async def ui_fallback_guidance() -> HTMLResponse:
                return HTMLResponse(
                    content=(
                        "<!doctype html><html><head><meta charset='utf-8'>"
                        "<title>NEURIX AI Backend Server Active</title></head>"
                        "<body style='font-family:system-ui,sans-serif;padding:2rem;background:#0d0b18;color:#f3effa'>"
                        "<h1>NEURIX AI Backend Server Active</h1>"
                        "<p>The API server is running, but the frontend build output was not found.</p>"
                        "<p>Build the UI bundle with: <code>npm run build --prefix apps/chat_ui_new</code></p>"
                        "</body></html>"
                    ),
                    status_code=200,
                )

    return app
