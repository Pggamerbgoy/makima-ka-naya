"""Opaque-box E2E test harness for Makima v2 (`fresh_e2e/`).

Provides:
- `IsolatedMakimaEnv`: 12+ point temp isolation for env vars and module singletons
  so zero writes ever reach `~/.makima` or the repository `.env`.
- `snapshot_makima_home()` / `assert_no_makima_home_writes()`: mathematical
  contamination guard against `~/.makima`.
- Transport-boundary fakes ONLY (when external APIs/credentials are absent):
  `FakeRouter`, `FakeProvider`, `MockOpenAIClient`, `FakeGeminiLiveSession`,
  Telegram/Discord/WhatsApp/Email transport doubles.
- `create_e2e_app()` & `ManagedServers`: live `uvicorn` + live Vite dev server
  lifecycle management on Windows with deterministic process-tree cleanup.
"""

from __future__ import annotations

import asyncio
import contextlib
import email as _email_stdlib
import gc
import inspect
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Sequence, Tuple, Union

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
CHAT_UI_NEW_DIR = REPO_ROOT / "apps" / "chat_ui_new"
CHAT_UI_NEW_DIST = CHAT_UI_NEW_DIR / "dist"
RUST_ISLAND_DIR = REPO_ROOT / "native" / "makima_island"
RUST_ISLAND_RELEASE_EXE = RUST_ISLAND_DIR / "target" / "release" / "makima_island.exe"
PACKAGED_ISLAND_EXE = REPO_ROOT / "makima" / "overlay" / "bin" / "makima_island.exe"

# Capture the real user ~/.makima BEFORE any IsolatedMakimaEnv mutates HOME/USERPROFILE.
_REAL_MAKIMA_HOME: Path = (Path.home() / ".makima").resolve()


def snapshot_makima_home() -> Dict[str, Tuple[int, int]]:
    """Return {relative_path: (size, mtime_ns)} for every file under real `~/.makima`."""
    root = _REAL_MAKIMA_HOME
    if not root.exists():
        return {}
    snap: Dict[str, Tuple[int, int]] = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for fname in filenames:
            fpath = Path(dirpath) / fname
            try:
                st = fpath.stat()
                rel = str(fpath.relative_to(root)).replace("\\", "/")
                snap[rel] = (int(st.st_size), int(st.st_mtime_ns))
            except OSError:
                continue
    return snap


def assert_no_makima_home_writes(
    before: Dict[str, Tuple[int, int]],
    after: Optional[Dict[str, Tuple[int, int]]] = None,
) -> None:
    """Fail if any file in real `~/.makima` was created, removed, or modified."""
    current = after if after is not None else snapshot_makima_home()
    added = sorted(set(current.keys()) - set(before.keys()))
    removed = sorted(set(before.keys()) - set(current.keys()))
    modified = sorted(
        k for k in set(before.keys()) & set(current.keys()) if before[k] != current[k]
    )
    if added or removed or modified:
        raise AssertionError(
            f"Real ~/.makima contamination detected! added={added}, removed={removed}, modified={modified}"
        )


def pick_free_port(preferred: Optional[int] = None) -> int:
    """Return `preferred` if bindable on 127.0.0.1, else allocate an ephemeral free port."""
    if preferred is not None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.2)
            in_use = probe.connect_ex(("127.0.0.1", preferred)) == 0
        if not in_use:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as binder:
                try:
                    binder.bind(("127.0.0.1", preferred))
                    return preferred
                except OSError:
                    pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class IsolatedMakimaEnv:
    """Full 12+ point temp state & singleton isolation for Makima v2."""

    _ENV_KEYS = (
        "HOME",
        "USERPROFILE",
        "MAKIMA_APP__DATA_DIR",
        "MAKIMA_MEMORY__STATE_DIR",
        "MAKIMA_MEMORY__SQLITE_PATH",
        "MAKIMA_SKILLS__DIRECTORY",
        "MAKIMA_TOOLS__SANDBOX__WORKSPACE_DIR",
        "MAKIMA_GATEWAY__PLATFORMS__WHATSAPP__SESSION_DIR",
        "MAKIMA_STATE_DIR",
        "MAKIMA_UI_STATE_PATH",
        "MAKIMA_SESSION_DB_PATH",
        "MAKIMA_PLUGINS_DIR",
        "MAKIMA_ENV_FILE",
        "MAKIMA_UI_DIST_DIR",
        "MAKIMA_HEADLESS_TEST",
        "MAKIMA_MEMORY__VECTOR_SEARCH__ENABLED",
        "MAKIMA_TOOLS__SELECTION__SYNTHETIC_INDEX_ENABLED",
        "MAKIMA_PORT",
        "MAKIMA_API_PORT",
        "MAKIMA_UI_ALLOWED_ORIGINS",
        "MAKIMA_SERVE_UI",
        "MAKIMA_REQUIRE_WS_TOKEN",
        "MAKIMA_AUTH_TOKEN",
    )

    def __init__(
        self,
        *,
        use_real_ui_dist: bool = False,
        enable_vector: bool = False,
        extra_env: Optional[Dict[str, str]] = None,
    ) -> None:
        self.use_real_ui_dist = use_real_ui_dist
        self.enable_vector = enable_vector
        self.extra_env = dict(extra_env or {})
        self._tmpdir_obj: Optional[tempfile.TemporaryDirectory[str]] = None
        self.root: Path = Path()
        self.home_dir: Path = Path()
        self.data_dir: Path = Path()
        self.state_dir: Path = Path()
        self.sqlite_path: Path = Path()
        self.skills_dir: Path = Path()
        self.workspace_dir: Path = Path()
        self.plugins_dir: Path = Path()
        self.whatsapp_session_dir: Path = Path()
        self.ui_state_path: Path = Path()
        self.session_db_path: Path = Path()
        self.inbox_db_path: Path = Path()
        self.env_file: Path = Path()
        self.ui_dist_dir: Path = Path()
        self._saved_env: Dict[str, Optional[str]] = {}
        self._saved_telemetry: Any = None
        self._saved_island_settings_file: Any = None
        self._saved_proactive_snapshot: Any = None
        self._has_hud_module: bool = False
        self._has_proactive_module: bool = False

    def __enter__(self) -> "IsolatedMakimaEnv":
        self._tmpdir_obj = tempfile.TemporaryDirectory(prefix="makima_e2e_")
        self.root = Path(self._tmpdir_obj.name).resolve()
        self.home_dir = self.root / "home"
        self.data_dir = self.root / "data"
        self.state_dir = self.root / "state"
        self.sqlite_path = self.state_dir / "history.db"
        self.skills_dir = self.root / "skills"
        self.workspace_dir = self.root / "workspace"
        self.plugins_dir = self.root / "plugins"
        self.whatsapp_session_dir = self.root / "whatsapp_session"
        self.ui_state_path = self.state_dir / "ui_state.json"
        self.session_db_path = self.state_dir / "sessions.sqlite3"
        self.inbox_db_path = self.state_dir / "inbox.sqlite3"
        self.env_file = self.root / "env" / ".env"
        self.ui_dist_dir = (
            CHAT_UI_NEW_DIST.resolve()
            if self.use_real_ui_dist
            else (self.root / "ui_dist")
        )

        for d in (
            self.home_dir,
            self.data_dir,
            self.state_dir,
            self.skills_dir,
            self.workspace_dir,
            self.plugins_dir,
            self.whatsapp_session_dir,
            self.env_file.parent,
        ):
            d.mkdir(parents=True, exist_ok=True)
        if not self.use_real_ui_dist:
            self.ui_dist_dir.mkdir(parents=True, exist_ok=True)
            (self.ui_dist_dir / "index.html").write_text(
                "<!doctype html><html><body>NEURIX AI E2E Stub</body></html>",
                encoding="utf-8",
            )

        all_keys = set(self._ENV_KEYS) | set(self.extra_env.keys())
        for k in all_keys:
            self._saved_env[k] = os.environ.get(k)

        overrides: Dict[str, str] = {
            "HOME": str(self.home_dir),
            "USERPROFILE": str(self.home_dir),
            "MAKIMA_APP__DATA_DIR": str(self.data_dir),
            "MAKIMA_MEMORY__STATE_DIR": str(self.state_dir),
            "MAKIMA_MEMORY__SQLITE_PATH": str(self.sqlite_path),
            "MAKIMA_SKILLS__DIRECTORY": str(self.skills_dir),
            "MAKIMA_TOOLS__SANDBOX__WORKSPACE_DIR": str(self.workspace_dir),
            "MAKIMA_GATEWAY__PLATFORMS__WHATSAPP__SESSION_DIR": str(self.whatsapp_session_dir),
            "MAKIMA_STATE_DIR": str(self.state_dir),
            "MAKIMA_UI_STATE_PATH": str(self.ui_state_path),
            "MAKIMA_SESSION_DB_PATH": str(self.session_db_path),
            "MAKIMA_PLUGINS_DIR": str(self.plugins_dir),
            "MAKIMA_ENV_FILE": str(self.env_file),
            "MAKIMA_UI_DIST_DIR": str(self.ui_dist_dir),
            "MAKIMA_HEADLESS_TEST": "true",
            "MAKIMA_MEMORY__VECTOR_SEARCH__ENABLED": "true" if self.enable_vector else "false",
            "MAKIMA_TOOLS__SELECTION__SYNTHETIC_INDEX_ENABLED": "false",
        }
        overrides.update(self.extra_env)
        for k, v in overrides.items():
            os.environ[k] = v

        try:
            self._apply_singleton_resets()
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def _apply_singleton_resets(self) -> None:
        from makima.config import get_settings
        from makima.core import telemetry as telemetry_mod
        from makima.gateway.inbox import get_inbox_manager
        from makima.skills.loader import get_skills_loader
        from makima.tools.filesystem import safe_io

        get_settings(force_reload=True)
        safe_io.set_workspace_dir(self.workspace_dir)
        get_inbox_manager(db_path=self.inbox_db_path)
        get_skills_loader(skills_dir=self.skills_dir, reset=True)

        self._saved_telemetry = getattr(telemetry_mod, "_TELEMETRY", None)
        telemetry_mod._TELEMETRY = telemetry_mod.StructuredTelemetry(log_dir=self.state_dir)

        try:
            from makima.overlay import hud_native_island

            self._has_hud_module = True
            self._saved_island_settings_file = hud_native_island.SETTINGS_FILE
            hud_native_island.SETTINGS_FILE = self.data_dir / "island_settings.json"
        except Exception:
            self._has_hud_module = False

        try:
            from makima.sentinel import proactive_daemon

            self._has_proactive_module = True
            self._saved_proactive_snapshot = getattr(proactive_daemon, "_prev_snapshot", None)
            proactive_daemon._prev_snapshot = None
        except Exception:
            self._has_proactive_module = False

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        try:
            from makima.core import telemetry as telemetry_mod
            from makima.gateway.inbox import reset_inbox_manager
            from makima.skills.loader import get_skills_loader
            from makima.tools.filesystem import safe_io

            safe_io.set_workspace_dir(None)
            reset_inbox_manager()
            get_skills_loader(reset=True)
            bg_tasks = getattr(telemetry_mod, "_background_tasks", None)
            if isinstance(bg_tasks, set):
                for t in list(bg_tasks):
                    try:
                        t.cancel()
                    except Exception:
                        pass
            telemetry_mod._TELEMETRY = self._saved_telemetry

            if self._has_hud_module:
                try:
                    from makima.overlay import hud_native_island

                    hud_native_island.SETTINGS_FILE = self._saved_island_settings_file
                except Exception:
                    pass

            if self._has_proactive_module:
                try:
                    from makima.sentinel import proactive_daemon

                    proactive_daemon._prev_snapshot = self._saved_proactive_snapshot
                except Exception:
                    pass
        finally:
            for k, old in self._saved_env.items():
                if old is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = old
            try:
                from makima.config import get_settings

                get_settings(force_reload=True)
            except Exception:
                pass
            gc.collect()
            if self._tmpdir_obj is not None:
                try:
                    self._tmpdir_obj.cleanup()
                except Exception:
                    shutil.rmtree(self.root, ignore_errors=True)

    def env_dict(self) -> Dict[str, str]:
        """Return the isolated environment mapping suitable for child subprocesses."""
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT)
        return env

    def build_engine(
        self,
        *,
        router: Optional[Any] = None,
        max_turns: int = 10,
        skills_loader: Optional[Any] = None,
        with_episodic: bool = True,
    ) -> Any:
        """Build a fast, isolated `HermesAgentEngine` with zero ONNX/network overhead."""
        from makima.config import ToolSelectionConfig
        from makima.core.engine import HermesAgentEngine
        from makima.memory import EpisodicMemory, StateMemory
        from makima.memory.core_store import CoreMemoryStore
        from makima.skills.loader import get_skills_loader
        from makima.tools.selection import ToolSelectionService

        active_router = router or FakeRouter()
        episodic = EpisodicMemory(db_path=self.sqlite_path, fts_enabled=True) if with_episodic else None
        state_mem = StateMemory(data_dir=self.data_dir)
        core_store = CoreMemoryStore(
            db_path=self.state_dir / "core_memory.db",
            markdown_dir=self.data_dir,
        )
        skills = skills_loader or get_skills_loader(skills_dir=self.skills_dir, reset=True)

        # Deterministic in-memory embedding factory skips FastEmbed/ONNX and disk vectors
        selector = ToolSelectionService(
            config=ToolSelectionConfig(enabled=False, synthetic_index_enabled=False),
            embedding_factory=lambda texts: [[0.1] * 8 for _ in texts],
        )

        return HermesAgentEngine(
            router=active_router,
            max_turns=max_turns,
            episodic_memory=episodic,
            state_memory=state_mem,
            core_store=core_store,
            skills_loader=skills,
            tool_selector=selector,
            enable_implicit_learning=False,
        )


# ---------------------------------------------------------------------------
# Transport-Boundary Fakes (LLM Router, Providers, OpenAI Client, Gemini Live)
# ---------------------------------------------------------------------------


@dataclass
class CallRecord:
    task: str
    messages: List[Any]
    system_prompt: Optional[str]
    tools: Optional[List[Dict[str, Any]]]
    temperature: Optional[float]
    max_tokens: Optional[int]
    preferred_backend: Optional[str]
    enable_thinking: Any = None
    force_synthesis: bool = False
    tool_choice: Any = None
    extra_kwargs: Dict[str, Any] = field(default_factory=dict)


class FakeRouter:
    """Deterministic non-ParetoRouter transport fake for fast opaque-box tests.

    NOTE: Intentionally does NOT inherit from `ParetoRouter` so `app.py` lifespan
    skips heavy ONNX/Ollama warmup during E2E runs (`type(router) is not ParetoRouter`).
    """

    def __init__(
        self,
        responses: Optional[Sequence[Any]] = None,
        *,
        model_name: str = "fake-e2e-model",
        context_limit: int = 131072,
        delay_seconds: float = 0.0,
    ) -> None:
        self._scripted: List[Any] = list(responses or [])
        self.model_name = model_name
        self.delay_seconds = delay_seconds
        self.records: List[CallRecord] = []
        self._prompt_versions: Dict[str, int] = {}
        self._providers: Dict[str, Any] = {
            "fake_fast": SimpleNamespace(
                config=SimpleNamespace(
                    model=model_name,
                    context_limit=context_limit,
                    adapter="openai",
                    latency_tier="fast",
                )
            ),
            "nvidia_nim": SimpleNamespace(
                config=SimpleNamespace(
                    model=model_name,
                    context_limit=context_limit,
                    adapter="openai",
                    latency_tier="fast",
                )
            ),
        }

    def get_ranked_candidates(self, task: str = "fast_chat") -> List[Any]:
        return [
            SimpleNamespace(
                name="fake_fast",
                provider=self._providers["fake_fast"],
                is_available=True,
                cascade_rank=0,
            )
        ]

    async def initialize(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def execute_with_fallback(
        self,
        task: str = "fast_chat",
        messages: Optional[List[Any]] = None,
        system_prompt: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: Optional[float] = 0.7,
        max_tokens: Optional[int] = None,
        preferred_backend: Optional[str] = None,
        on_chunk: Optional[Callable[[str], Any]] = None,
        **kwargs: Any,
    ) -> Any:
        from makima.provider.adapters.base import ProviderResponse

        msg_list = list(messages or [])
        rec = CallRecord(
            task=task,
            messages=msg_list,
            system_prompt=system_prompt,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
            preferred_backend=preferred_backend,
            enable_thinking=kwargs.get("enable_thinking"),
            force_synthesis=bool(kwargs.get("force_synthesis", False)),
            tool_choice=kwargs.get("tool_choice"),
            extra_kwargs=dict(kwargs),
        )
        self.records.append(rec)

        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)

        if self._scripted:
            nxt = self._scripted.pop(0)
            if isinstance(nxt, BaseException):
                raise nxt
            if callable(nxt):
                resp = nxt(rec)
                if inspect.isawaitable(resp):
                    resp = await resp
            else:
                resp = nxt
        else:
            last_user = ""
            for m in reversed(msg_list):
                if getattr(m, "role", None) == "user":
                    raw_c = str(getattr(m, "content", "") or "")
                    last_user = raw_c.split("<runtime_context>", 1)[0].strip()
                    break
            ver = self._prompt_versions.get(last_user, 0) + 1
            self._prompt_versions[last_user] = ver
            resp = ProviderResponse(
                content=f"Reply v{ver}: {last_user[:120]}",
                finish_reason="stop",
                model=preferred_backend or self.model_name,
                latency_ms=5.0,
            )

        if on_chunk is not None and getattr(resp, "content", None):
            text = str(resp.content)
            midpoint = max(1, len(text) // 2)
            for piece in (text[:midpoint], text[midpoint:]):
                if piece:
                    cb = on_chunk(piece)
                    if inspect.isawaitable(cb):
                        await cb

        return resp


def _create_fake_provider_class() -> type:
    from makima.provider.adapters.base import BaseProvider, ProviderResponse, StreamChunk

    class FakeProvider(BaseProvider):
        """Scriptable BaseProvider subclass for testing real `ParetoRouter` cascades."""

        def __init__(
            self,
            config: Any,
            *,
            generate_items: Optional[Sequence[Any]] = None,
            stream_items: Optional[Sequence[Sequence[Any]]] = None,
            circuit_breaker: Optional[Any] = None,
        ) -> None:
            super().__init__(config=config, circuit_breaker=circuit_breaker)
            self._generate_items = list(generate_items or [])
            self._stream_items = list(stream_items or [])
            self.calls: List[Dict[str, Any]] = []

        @property
        def is_available(self) -> bool:
            return self.circuit_breaker.is_available

        async def generate(
            self,
            messages: List[Any],
            tools: Optional[List[Dict[str, Any]]] = None,
            system_prompt: Optional[str] = None,
            temperature: float = 0.7,
            max_tokens: Optional[int] = None,
            **kwargs: Any,
        ) -> ProviderResponse:
            await self._before_call()
            self.calls.append(
                {
                    "mode": "generate",
                    "messages": list(messages),
                    "tools": tools,
                    "system_prompt": system_prompt,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "kwargs": dict(kwargs),
                }
            )
            try:
                if self._generate_items:
                    item = self._generate_items.pop(0)
                    if isinstance(item, BaseException):
                        raise item
                    res = item(messages, system_prompt, kwargs) if callable(item) else item
                else:
                    res = ProviderResponse(content="fake-ok", model=self.name)
                await self._on_success()
                return res
            except Exception as exc:
                await self._on_failure(exc)
                raise

        async def stream(
            self,
            messages: List[Any],
            tools: Optional[List[Dict[str, Any]]] = None,
            system_prompt: Optional[str] = None,
            temperature: float = 0.7,
            max_tokens: Optional[int] = None,
            **kwargs: Any,
        ) -> AsyncIterator[StreamChunk]:
            await self._before_call()
            self.calls.append(
                {
                    "mode": "stream",
                    "messages": list(messages),
                    "tools": tools,
                    "system_prompt": system_prompt,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "kwargs": dict(kwargs),
                }
            )
            script = list(self._stream_items.pop(0)) if self._stream_items else [StreamChunk(delta="fake-stream", finish_reason="stop")]

            async def _gen() -> AsyncIterator[StreamChunk]:
                try:
                    for chunk in script:
                        if isinstance(chunk, BaseException):
                            raise chunk
                        yield chunk
                    await self._on_success()
                except Exception as exc:
                    await self._on_failure(exc)
                    raise

            return _gen()

    return FakeProvider


FakeProvider = _create_fake_provider_class()


def make_mock_openai_client(
    *,
    content: Optional[str] = None,
    reasoning_content: Optional[str] = None,
    reasoning: Optional[str] = None,
    tool_calls: Optional[List[Any]] = None,
    finish_reason: str = "stop",
    stream_chunks: Optional[List[Any]] = None,
) -> Any:
    """Create a transport-level mock OpenAI client for `OpenAICompatibleProvider`."""
    recorded_kwargs: List[Dict[str, Any]] = []

    async def _create(**kwargs: Any) -> Any:
        recorded_kwargs.append(dict(kwargs))
        if kwargs.get("stream"):
            items = list(stream_chunks or [])

            async def _aiter() -> AsyncIterator[Any]:
                for item in items:
                    yield item

            return _aiter()

        msg = SimpleNamespace(
            content=content,
            reasoning_content=reasoning_content,
            reasoning=reasoning,
            tool_calls=tool_calls or [],
        )
        choice = SimpleNamespace(message=msg, finish_reason=finish_reason)
        return SimpleNamespace(choices=[choice], usage=None)

    completions = SimpleNamespace(create=_create)
    chat = SimpleNamespace(completions=completions)
    return SimpleNamespace(chat=chat, recorded_kwargs=recorded_kwargs)


class FakeGeminiLiveSession:
    """Deterministic transport-level patch for `makima.api.voice_ws.GeminiLiveSession`."""

    instances: List["FakeGeminiLiveSession"] = []
    scripted_events: Optional[List[Dict[str, Any]]] = None

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        voice_name: Optional[str] = None,
        system_instruction: Optional[str] = None,
        execution_gateway: Optional[Any] = None,
        enable_google_search: bool = False,
        voice_tool_names: Optional[set[str]] = None,
    ) -> None:
        from makima.voice.gemini_live import get_live_model, get_voice_name

        self.api_key = api_key or "fake-e2e-gemini-key"
        self.model = model or get_live_model()
        self.voice_name = voice_name or get_voice_name()
        self.system_instruction = system_instruction
        self.execution_gateway = execution_gateway
        self.enable_google_search = enable_google_search
        self.voice_tool_names = set(voice_tool_names or ())
        self.is_active: bool = False
        self.audio_chunks: List[bytes] = []
        self.text_prompts: List[str] = []
        self.closed: bool = False
        self._stop_event = asyncio.Event()
        FakeGeminiLiveSession.instances.append(self)

    @classmethod
    def reset(cls) -> None:
        cls.instances.clear()
        cls.scripted_events = None

    async def connect(self) -> None:
        self.is_active = True

    async def send_audio_chunk(self, pcm_bytes: bytes) -> None:
        self.audio_chunks.append(bytes(pcm_bytes))

    async def send_text_prompt(self, text: str) -> None:
        self.text_prompts.append(text)

    async def receive_events(self) -> AsyncIterator[Dict[str, Any]]:
        events = (
            list(FakeGeminiLiveSession.scripted_events)
            if FakeGeminiLiveSession.scripted_events is not None
            else [
                {"type": "transcription", "role": "user", "text": "Hello NEURIX", "finished": True},
                {"type": "audio", "data": b"\x00\x01" * 480, "mime_type": "audio/pcm;rate=24000"},
                {"type": "transcription", "role": "assistant", "text": "Voice check ok.", "finished": True},
                {"type": "turn_complete"},
            ]
        )
        for ev in events:
            if not self.is_active or self._stop_event.is_set():
                break
            await asyncio.sleep(0.01)
            yield ev
        while self.is_active and not self._stop_event.is_set():
            await asyncio.sleep(0.05)

    async def close(self) -> None:
        self.is_active = False
        self.closed = True
        self._stop_event.set()


# ---------------------------------------------------------------------------
# Messaging Gateway Transport Doubles (Telegram, Discord, WhatsApp, Email)
# ---------------------------------------------------------------------------


class FakeTelegramBot:
    def __init__(self, *, bot_id: int = 999001, username: str = "neurix_e2e_bot") -> None:
        self.id = bot_id
        self.username = username
        self.sent_messages: List[Dict[str, Any]] = []
        self.edited_messages: List[Dict[str, Any]] = []
        self.chat_actions: List[Dict[str, Any]] = []
        self.callback_answers: List[Dict[str, Any]] = []
        self._msg_seq = 100

    async def send_message(self, chat_id: Any, text: str, **kwargs: Any) -> Any:
        self._msg_seq += 1
        rec = {"message_id": self._msg_seq, "chat_id": chat_id, "text": text, **kwargs}
        self.sent_messages.append(rec)
        return SimpleNamespace(message_id=self._msg_seq, chat_id=chat_id, text=text)

    async def edit_message_text(self, text: str, chat_id: Any = None, message_id: Any = None, **kwargs: Any) -> Any:
        rec = {"chat_id": chat_id, "message_id": message_id, "text": text, **kwargs}
        self.edited_messages.append(rec)
        return SimpleNamespace(message_id=message_id, chat_id=chat_id, text=text)

    async def send_chat_action(self, chat_id: Any, action: Any) -> None:
        self.chat_actions.append({"chat_id": chat_id, "action": action})


class FakeTelegramMessage:
    def __init__(self, text: str, *, chat_id: int = 1001, message_id: int = 1) -> None:
        self.text = text
        self.chat_id = chat_id
        self.message_id = message_id
        self.reply_to_message = None
        self.replies: List[Dict[str, Any]] = []
        self.edits: List[Dict[str, Any]] = []

    async def reply_text(self, text: str, **kwargs: Any) -> Any:
        rec = {"text": text, **kwargs}
        self.replies.append(rec)
        return SimpleNamespace(message_id=self.message_id + len(self.replies), text=text)

    async def edit_text(self, text: str, **kwargs: Any) -> Any:
        rec = {"text": text, **kwargs}
        self.edits.append(rec)
        return SimpleNamespace(message_id=self.message_id, text=text)


class FakeTelegramCallbackQuery:
    def __init__(self, data: str, user: Any, message: Any) -> None:
        self.data = data
        self.from_user = user
        self.message = message
        self.answers: List[Dict[str, Any]] = []
        self.edits: List[Dict[str, Any]] = []

    async def answer(self, text: Optional[str] = None, show_alert: bool = False) -> None:
        self.answers.append({"text": text, "show_alert": show_alert})

    async def edit_message_text(self, text: str, **kwargs: Any) -> None:
        self.edits.append({"text": text, **kwargs})


class FakeTelegramUpdate:
    def __init__(
        self,
        *,
        user_id: int,
        chat_id: int,
        text: str = "",
        first_name: str = "Tester",
        chat_type: str = "private",
        callback_data: Optional[str] = None,
    ) -> None:
        self.effective_user = SimpleNamespace(
            id=user_id,
            first_name=first_name,
            username=f"user_{user_id}",
        )
        self.effective_chat = SimpleNamespace(id=chat_id, type=chat_type)
        self.effective_message = FakeTelegramMessage(text=text, chat_id=chat_id)
        self.callback_query = (
            FakeTelegramCallbackQuery(callback_data, self.effective_user, self.effective_message)
            if callback_data is not None
            else None
        )


class FakeTelegramContext:
    def __init__(self, bot: Optional[FakeTelegramBot] = None, args: Optional[List[str]] = None) -> None:
        self.bot = bot or FakeTelegramBot()
        self.args = list(args or [])


class FakeDiscordChannel:
    def __init__(self, channel_id: int = 555001) -> None:
        self.id = channel_id
        self.sent: List[Dict[str, Any]] = []

    def typing(self) -> Any:
        @contextlib.asynccontextmanager
        async def _cm() -> AsyncIterator[None]:
            yield

        return _cm()

    async def send(self, content: Optional[str] = None, **kwargs: Any) -> Any:
        rec = {"content": content, **kwargs}
        self.sent.append(rec)
        return SimpleNamespace(id=len(self.sent), content=content, edit=self._noop_edit)

    @staticmethod
    async def _noop_edit(**kwargs: Any) -> None:
        return None


def make_fake_discord_dm_channel(channel_id: int = 555001) -> Any:
    """Create a `discord.DMChannel` instance passing `isinstance(..., discord.DMChannel)`."""
    import discord

    class _FakeDM(discord.DMChannel):  # type: ignore[misc]
        def __init__(self, cid: int) -> None:
            self.id = cid
            self.sent: List[Dict[str, Any]] = []

        def typing(self) -> Any:
            @contextlib.asynccontextmanager
            async def _cm() -> AsyncIterator[None]:
                yield

            return _cm()

        async def send(self, content: Optional[str] = None, **kwargs: Any) -> Any:
            rec = {"content": content, **kwargs}
            self.sent.append(rec)
            return SimpleNamespace(id=len(self.sent), content=content)

    return _FakeDM(channel_id)


class FakeDiscordMessage:
    def __init__(
        self,
        *,
        author_id: int,
        content: str,
        channel: Optional[Any] = None,
        display_name: str = "DiscordUser",
        bot: bool = False,
        mentions: Optional[List[Any]] = None,
    ) -> None:
        self.author = SimpleNamespace(
            id=author_id,
            name=display_name,
            display_name=display_name,
            bot=bot,
        )
        self.content = content
        self.channel = channel if channel is not None else make_fake_discord_dm_channel()
        self.mentions = list(mentions or [])
        self.replies: List[Dict[str, Any]] = []

    async def reply(self, content: Optional[str] = None, **kwargs: Any) -> Any:
        rec = {"content": content, **kwargs}
        self.replies.append(rec)
        return SimpleNamespace(id=len(self.replies), content=content)


class FakeDiscordInteraction:
    def __init__(self, *, user_id: int, channel: Optional[Any] = None) -> None:
        self.user = SimpleNamespace(id=user_id, name=f"user_{user_id}")
        self.channel = channel
        self.responses: List[Dict[str, Any]] = []
        self.edits: List[Dict[str, Any]] = []
        self.response = self._ResponseProxy(self)

    class _ResponseProxy:
        def __init__(self, parent: "FakeDiscordInteraction") -> None:
            self._p = parent

        async def send_message(self, content: Optional[str] = None, **kwargs: Any) -> None:
            self._p.responses.append({"content": content, **kwargs})

        async def edit_message(self, content: Optional[str] = None, **kwargs: Any) -> None:
            self._p.edits.append({"content": content, **kwargs})


class WhatsAppMockTransport:
    """`httpx.MockTransport` recording all Baileys HTTP bridge requests."""

    def __init__(self) -> None:
        self.requests: List[Dict[str, Any]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            body_text = request.content.decode("utf-8", errors="replace") if request.content else ""
            try:
                parsed = json.loads(body_text) if body_text else None
            except Exception:
                parsed = body_text
            self.requests.append(
                {
                    "method": request.method,
                    "url": str(request.url),
                    "headers": dict(request.headers),
                    "json": parsed,
                }
            )
            return httpx.Response(200, json={"ok": True, "id": f"wa_msg_{len(self.requests)}"})

        self.transport = httpx.MockTransport(_handler)

    def make_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self.transport)


class FakeIMAPClient:
    """In-memory IMAP mailbox double for `EmailAdapter(..., imap_factory=...)`."""

    def __init__(self, messages: Optional[List[bytes]] = None) -> None:
        self._messages = list(messages or [])
        self.logged_in = False
        self.logged_out = False

    def login(self, user: str, password: str) -> Tuple[str, List[bytes]]:
        self.logged_in = True
        return "OK", [b"Logged in"]

    def select(self, mailbox: str = "INBOX") -> Tuple[str, List[bytes]]:
        return "OK", [str(len(self._messages)).encode("ascii")]

    def search(self, charset: Optional[str], *criteria: str) -> Tuple[str, List[bytes]]:
        ids = " ".join(str(i + 1) for i in range(len(self._messages))).encode("ascii")
        return "OK", [ids]

    def fetch(self, msg_id: bytes | str, parts: str) -> Tuple[str, List[Any]]:
        idx = int(msg_id) - 1
        raw = self._messages[idx]
        return "OK", [(b"1 (RFC822)", raw)]

    def store(self, msg_id: bytes | str, command: str, flags: str) -> Tuple[str, List[Any]]:
        return "OK", []

    def logout(self) -> Tuple[str, List[bytes]]:
        self.logged_out = True
        return "BYE", [b"Logout"]


class FakeSMTPClient:
    """In-memory SMTP recorder double for `EmailAdapter(..., smtp_factory=...)`."""

    def __init__(self, sink: Optional[List[Dict[str, Any]]] = None) -> None:
        self.sent: List[Dict[str, Any]] = sink if sink is not None else []

    def __enter__(self) -> "FakeSMTPClient":
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def starttls(self) -> None:
        return None

    def login(self, user: str, password: str) -> None:
        return None

    def send_message(self, msg: Any) -> None:
        parsed_body = ""
        if msg.is_multipart():
            for part in msg.walk():
                if part.get_content_type() == "text/plain":
                    parsed_body = str(part.get_payload(decode=True) or b"", "utf-8", "replace")
                    break
        else:
            payload = msg.get_payload(decode=True)
            parsed_body = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(msg.get_payload())
        self.sent.append(
            {
                "from": msg.get("From"),
                "to": msg.get("To"),
                "subject": msg.get("Subject"),
                "in_reply_to": msg.get("In-Reply-To"),
                "body": parsed_body,
            }
        )


def build_rfc822_email(
    *,
    sender: str,
    recipient: str = "makima@localhost",
    subject: str = "Test Query",
    body: str = "Hello NEURIX",
    message_id: str = "<msg-1@example.com>",
) -> bytes:
    msg = _email_stdlib.message.EmailMessage()
    msg["From"] = sender
    msg["To"] = recipient
    msg["Subject"] = subject
    msg["Message-ID"] = message_id
    msg.set_content(body)
    return msg.as_bytes()


# ---------------------------------------------------------------------------
# Live Uvicorn & Vite Server Lifecycle (`create_e2e_app` + `ManagedServers`)
# ---------------------------------------------------------------------------


def create_e2e_app() -> Any:
    """ASGI app factory invoked by live `uvicorn` subprocesses in Tier 4."""
    import makima.api.voice_ws as voice_ws_mod
    from makima.api.app import create_app
    from makima.config import ToolSelectionConfig
    from makima.core.engine import HermesAgentEngine
    from makima.memory import EpisodicMemory, StateMemory
    from makima.memory.core_store import CoreMemoryStore
    from makima.skills.loader import get_skills_loader
    from makima.tools.registry import get_registry
    from makima.tools.selection import ToolSelectionService

    state_dir = Path(os.environ["MAKIMA_STATE_DIR"]).resolve()
    data_dir = Path(os.environ["MAKIMA_APP__DATA_DIR"]).resolve()
    sqlite_path = Path(os.environ["MAKIMA_MEMORY__SQLITE_PATH"]).resolve()
    skills_dir = Path(os.environ["MAKIMA_SKILLS__DIRECTORY"]).resolve()
    ui_state_path = Path(os.environ["MAKIMA_UI_STATE_PATH"]).resolve()
    session_db_path = Path(os.environ["MAKIMA_SESSION_DB_PATH"]).resolve()
    ui_dist_dir = Path(os.environ.get("MAKIMA_UI_DIST_DIR") or CHAT_UI_NEW_DIST).resolve()

    FakeGeminiLiveSession.reset()
    voice_ws_mod.GeminiLiveSession = FakeGeminiLiveSession  # type: ignore[assignment]

    fake_router = FakeRouter()
    selector = ToolSelectionService(
        config=ToolSelectionConfig(enabled=False, synthetic_index_enabled=False),
        embedding_factory=lambda texts: [[0.1] * 8 for _ in texts],
    )
    engine = HermesAgentEngine(
        router=fake_router,
        max_turns=10,
        episodic_memory=EpisodicMemory(db_path=sqlite_path, fts_enabled=True),
        state_memory=StateMemory(data_dir=data_dir),
        core_store=CoreMemoryStore(db_path=state_dir / "core_memory.db", markdown_dir=data_dir),
        skills_loader=get_skills_loader(skills_dir=skills_dir, reset=True),
        tool_selector=selector,
        enable_implicit_learning=False,
    )
    registry = get_registry(auto_discover=True)

    return create_app(
        engine=engine,
        registry=registry,
        ui_state_path=ui_state_path,
        ui_dist_path=ui_dist_dir,
        session_db_path=session_db_path,
    )


def _kill_process_tree(proc: Optional[subprocess.Popen[Any]]) -> None:
    if proc is None:
        return
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def _wait_http_ok(url: str, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    last_err: Optional[str] = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                if 200 <= resp.status < 400:
                    return
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last_err = str(exc)
        time.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for {url} after {timeout}s (last error: {last_err})")


class ManagedServers:
    """Context manager booting live `uvicorn` + live Vite dev server in isolated env."""

    def __init__(
        self,
        env: IsolatedMakimaEnv,
        *,
        prefer_default_ports: bool = True,
        start_vite: bool = True,
    ) -> None:
        self.env = env
        self.prefer_default_ports = prefer_default_ports
        self.start_vite = start_vite
        self.api_port: int = 0
        self.vite_port: int = 0
        self.api_url: str = ""
        self.vite_url: str = ""
        self._uvicorn_proc: Optional[subprocess.Popen[Any]] = None
        self._vite_proc: Optional[subprocess.Popen[Any]] = None
        self._uvicorn_log: Optional[Path] = None
        self._vite_log: Optional[Path] = None

    def __enter__(self) -> "ManagedServers":
        self.api_port = pick_free_port(8080 if self.prefer_default_ports else None)
        self.vite_port = pick_free_port(5173 if self.prefer_default_ports else None) if self.start_vite else 0
        self.api_url = f"http://127.0.0.1:{self.api_port}"
        self.vite_url = f"http://127.0.0.1:{self.vite_port}" if self.start_vite else ""

        origins = [
            f"http://127.0.0.1:{self.api_port}",
            f"http://localhost:{self.api_port}",
        ]
        if self.start_vite:
            origins.extend(
                [
                    f"http://127.0.0.1:{self.vite_port}",
                    f"http://localhost:{self.vite_port}",
                ]
            )

        child_env = self.env.env_dict()
        child_env["MAKIMA_PORT"] = str(self.api_port)
        child_env["MAKIMA_API_PORT"] = str(self.api_port)
        child_env["MAKIMA_UI_ALLOWED_ORIGINS"] = ",".join(origins)
        child_env["MAKIMA_UI_DIST_DIR"] = str(CHAT_UI_NEW_DIST.resolve())
        child_env["MAKIMA_SERVE_UI"] = "1"
        child_env["PYTHONIOENCODING"] = "utf-8"

        self._uvicorn_log = self.env.state_dir / "uvicorn_e2e.log"
        uvicorn_fh = open(self._uvicorn_log, "w", encoding="utf-8")
        creation_flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
        try:
            self._uvicorn_proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "fresh_e2e.harness:create_e2e_app",
                    "--factory",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(self.api_port),
                    "--log-level",
                    "warning",
                ],
                cwd=str(REPO_ROOT),
                env=child_env,
                stdout=uvicorn_fh,
                stderr=subprocess.STDOUT,
                creationflags=creation_flags,
            )
        finally:
            uvicorn_fh.close()

        try:
            _wait_http_ok(f"{self.api_url}/health", timeout=30.0)
        except Exception as exc:
            log_tail = self._uvicorn_log.read_text(encoding="utf-8", errors="replace")[-2000:]
            _kill_process_tree(self._uvicorn_proc)
            raise RuntimeError(f"uvicorn failed to start on {self.api_url}: {exc}\nLog:\n{log_tail}") from exc

        if self.start_vite:
            self._vite_log = self.env.state_dir / "vite_e2e.log"
            vite_bin = CHAT_UI_NEW_DIR / "node_modules" / "vite" / "bin" / "vite.js"
            if vite_bin.is_file():
                vite_cmd = [
                    "node",
                    str(vite_bin),
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(self.vite_port),
                    "--strictPort",
                ]
                vite_cwd = str(CHAT_UI_NEW_DIR)
            else:
                npm_exe = "npm.cmd" if sys.platform == "win32" else "npm"
                vite_cmd = [
                    npm_exe,
                    "--prefix",
                    str(CHAT_UI_NEW_DIR),
                    "run",
                    "dev",
                    "--",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(self.vite_port),
                    "--strictPort",
                ]
                vite_cwd = str(REPO_ROOT)

            vite_fh = open(self._vite_log, "w", encoding="utf-8")
            try:
                self._vite_proc = subprocess.Popen(
                    vite_cmd,
                    cwd=vite_cwd,
                    env=child_env,
                    stdout=vite_fh,
                    stderr=subprocess.STDOUT,
                    creationflags=creation_flags,
                )
            finally:
                vite_fh.close()

            try:
                _wait_http_ok(f"{self.vite_url}/", timeout=30.0)
            except Exception as exc:
                log_tail = self._vite_log.read_text(encoding="utf-8", errors="replace")[-2000:]
                _kill_process_tree(self._vite_proc)
                _kill_process_tree(self._uvicorn_proc)
                raise RuntimeError(f"Vite failed to start on {self.vite_url}: {exc}\nLog:\n{log_tail}") from exc

        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        _kill_process_tree(self._vite_proc)
        _kill_process_tree(self._uvicorn_proc)
