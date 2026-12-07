"""
Makima v2 — Multi-Platform Gateway: Base Adapter Interface.
Architectural Pattern: Abstract Base Class defining universal messaging adapter lifecycle.
Zero-Hardcoding Guarantee: Decoupled from transport specifics, token sources, and platform protocols.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import secrets
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    Awaitable,
    Callable,
    Dict,
    List,
    Literal,
    Optional,
    Set,
    Tuple,
    Union,
)

from makima.core.guardrails import filter_secrets

if TYPE_CHECKING:
    from makima.core.engine import HermesAgentEngine
    from makima.gateway.security import GatewaySecurityManager

logger = logging.getLogger("makima.gateway.adapters.base")

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_NONCE_LENGTH = 6
_SENSITIVE_KEY_TOKENS = (
    "token",
    "password",
    "passwd",
    "secret",
    "api_key",
    "apikey",
    "authorization",
    "auth",
    "credential",
    "private_key",
    "cookie",
)


@dataclass
class PendingApproval:
    """Tracks an active HITL tool approval request awaiting user resolution."""

    platform: str
    chat_id: str
    nonce: str
    requester_id: str
    tool_name: str
    future: asyncio.Future[bool]
    created_at: float
    expires_at: float


@dataclass
class ApprovalResolveResult:
    """Outcome of attempting to resolve a pending HITL approval request."""

    status: Literal["approved", "denied", "forbidden", "expired", "not_found"]
    pending: Optional[PendingApproval] = None
    reason: Optional[str] = None


class ApprovalCoordinator:
    """
    Concurrency-safe coordinator mapping (platform, chat_id, nonce) -> PendingApproval.
    Uses CSPRNG short nonces, constant-time comparisons, strict requester verification,
    and fail-closed timeout/cancellation cleanup.
    """

    def __init__(self, default_timeout_seconds: float = 120.0) -> None:
        self.default_timeout_seconds = max(0.05, float(default_timeout_seconds))
        self._pending: Dict[Tuple[str, str, str], PendingApproval] = {}

    @staticmethod
    def _normalize_platform(platform: Any) -> str:
        return str(platform or "").strip().lower()

    @staticmethod
    def _normalize_chat_id(chat_id: Union[str, int]) -> str:
        return str(chat_id).strip()

    @staticmethod
    def _normalize_nonce(nonce: str) -> str:
        return str(nonce or "").strip().upper()

    @staticmethod
    def _normalize_actor_id(actor_id: Union[str, int]) -> str:
        return str(actor_id).strip()

    @classmethod
    def _make_key(
        cls,
        platform: Any,
        chat_id: Union[str, int],
        nonce: str,
    ) -> Tuple[str, str, str]:
        return (
            cls._normalize_platform(platform),
            cls._normalize_chat_id(chat_id),
            cls._normalize_nonce(nonce),
        )

    def _generate_nonce(self, norm_platform: str, norm_chat_id: str) -> str:
        while True:
            code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_NONCE_LENGTH))
            if (norm_platform, norm_chat_id, code) not in self._pending:
                return code

    def create_pending(
        self,
        platform: str,
        chat_id: Union[str, int],
        requester_id: Union[str, int],
        tool_name: str,
        timeout_seconds: Optional[float] = None,
    ) -> PendingApproval:
        """Creates and registers a new PendingApproval with a CSPRNG 6-char nonce."""
        norm_platform = self._normalize_platform(platform)
        norm_chat_id = self._normalize_chat_id(chat_id)
        norm_requester = self._normalize_actor_id(requester_id)
        nonce = self._generate_nonce(norm_platform, norm_chat_id)

        timeout_s = max(
            0.05,
            float(self.default_timeout_seconds if timeout_seconds is None else timeout_seconds),
        )
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        now = time.monotonic()

        pending = PendingApproval(
            platform=norm_platform,
            chat_id=norm_chat_id,
            nonce=nonce,
            requester_id=norm_requester,
            tool_name=str(tool_name),
            future=future,
            created_at=now,
            expires_at=now + timeout_s,
        )
        self._pending[(norm_platform, norm_chat_id, nonce)] = pending
        return pending

    async def wait_for_pending(
        self,
        pending: PendingApproval,
        timeout_seconds: Optional[float] = None,
    ) -> bool:
        """
        Awaits resolution of a PendingApproval, failing closed (False) on timeout
        and always cleaning up _pending on timeout or cancellation.
        """
        timeout_s = max(
            0.05,
            float(
                (pending.expires_at - time.monotonic())
                if timeout_seconds is None
                else timeout_seconds
            ),
        )
        key = self._make_key(pending.platform, pending.chat_id, pending.nonce)
        try:
            decision = await asyncio.wait_for(pending.future, timeout=timeout_s)
            return bool(decision)
        except asyncio.TimeoutError:
            if not pending.future.done():
                pending.future.cancel()
            elif not pending.future.cancelled():
                return bool(pending.future.result())
            return False
        except asyncio.CancelledError:
            if not pending.future.done():
                pending.future.cancel()
            raise
        finally:
            if self._pending.get(key) is pending:
                self._pending.pop(key, None)

    def resolve(
        self,
        platform: str,
        chat_id: Union[str, int],
        nonce: str,
        actor_id: Union[str, int],
        approved: bool,
    ) -> ApprovalResolveResult:
        """
        Attempts to resolve a pending approval.
        Verifies nonce and requester_id using secrets.compare_digest; on requester mismatch,
        returns 'forbidden' WITHOUT popping _pending so the real requester can still respond.
        """
        norm_platform = self._normalize_platform(platform)
        norm_chat_id = self._normalize_chat_id(chat_id)
        norm_nonce = self._normalize_nonce(nonce)
        norm_actor = self._normalize_actor_id(actor_id)

        if not norm_nonce:
            return ApprovalResolveResult(status="not_found")

        matched_key: Optional[Tuple[str, str, str]] = None
        matched_pending: Optional[PendingApproval] = None
        nonce_bytes = norm_nonce.encode("utf-8")

        for key, candidate in list(self._pending.items()):
            if key[0] == norm_platform and key[1] == norm_chat_id:
                if secrets.compare_digest(candidate.nonce.encode("utf-8"), nonce_bytes):
                    matched_key = key
                    matched_pending = candidate
                    break

        if matched_pending is None or matched_key is None:
            return ApprovalResolveResult(status="not_found")

        now = time.monotonic()
        if matched_pending.future.done() or now >= matched_pending.expires_at:
            self._pending.pop(matched_key, None)
            if not matched_pending.future.done():
                matched_pending.future.set_result(False)
            return ApprovalResolveResult(
                status="expired",
                pending=matched_pending,
                reason="Approval request expired.",
            )

        if not norm_actor or not secrets.compare_digest(
            matched_pending.requester_id.encode("utf-8"),
            norm_actor.encode("utf-8"),
        ):
            return ApprovalResolveResult(
                status="forbidden",
                pending=matched_pending,
                reason="Only the original requester can approve or deny this action.",
            )

        self._pending.pop(matched_key, None)
        decision = bool(approved)
        if not matched_pending.future.done():
            matched_pending.future.set_result(decision)

        return ApprovalResolveResult(
            status="approved" if decision else "denied",
            pending=matched_pending,
        )

    def cancel_pending(self, pending: PendingApproval) -> bool:
        """Cancels and removes a specific PendingApproval if still registered."""
        key = self._make_key(pending.platform, pending.chat_id, pending.nonce)
        removed = False
        if self._pending.get(key) is pending:
            self._pending.pop(key, None)
            removed = True
        if not pending.future.done():
            pending.future.cancel()
        return removed

    def cancel_all(self, platform: Optional[str] = None) -> int:
        """Cancels and removes all pending approvals (optionally scoped to a platform)."""
        norm_platform = self._normalize_platform(platform) if platform is not None else None
        cancelled = 0
        for key, pending in list(self._pending.items()):
            if norm_platform is None or key[0] == norm_platform:
                self._pending.pop(key, None)
                if not pending.future.done():
                    pending.future.cancel()
                cancelled += 1
        return cancelled


def split_message(text: str, max_length: int = 2000) -> List[str]:
    """
    Intelligently splits a message string into chunks adhering to platform length limits
    (e.g. 2000 chars for Discord, 4096 chars for Telegram).
    Splits preferentially at paragraph breaks, line breaks, spaces, or hard boundaries.
    """
    if len(text) <= max_length:
        return [text]

    chunks: List[str] = []
    remaining = text

    while len(remaining) > max_length:
        split_pos = -1

        # 1. Try double newline (paragraph boundary)
        p_idx = remaining.rfind("\n\n", 0, max_length)
        if p_idx != -1 and p_idx >= max_length // 2:
            split_pos = p_idx + 2

        # 2. Try single newline
        if split_pos == -1:
            n_idx = remaining.rfind("\n", 0, max_length)
            if n_idx != -1 and n_idx >= max_length // 2:
                split_pos = n_idx + 1

        # 3. Try space boundary
        if split_pos == -1:
            s_idx = remaining.rfind(" ", 0, max_length)
            if s_idx != -1 and s_idx >= max_length // 2:
                split_pos = s_idx + 1

        # 4. Fallback to hard split
        if split_pos == -1:
            split_pos = max_length

        chunk = remaining[:split_pos].strip()
        if chunk:
            chunks.append(chunk)
        remaining = remaining[split_pos:].lstrip()

    if remaining:
        chunks.append(remaining)

    return chunks


class BaseAdapter(ABC):
    """
    Universal abstract base class for external messaging platform adapters (Telegram, Discord, etc.).
    """

    def __init__(
        self,
        security_manager: Optional[GatewaySecurityManager] = None,
        engine: Optional[HermesAgentEngine] = None,
        approval_coordinator: Optional[ApprovalCoordinator] = None,
    ):
        self._security_manager = security_manager
        self._engine = engine
        self._is_connected: bool = False
        self._tool_registry: Optional[Any] = None
        self._tool_gateway: Optional[Any] = None
        self._approval_coordinator: ApprovalCoordinator = (
            approval_coordinator if approval_coordinator is not None else ApprovalCoordinator()
        )
        self._background_tasks: Set[asyncio.Task] = set()
        self._session_locks: Dict[str, asyncio.Lock] = {}
        self.approval_timeout_seconds: float = 120.0

    @property
    @abstractmethod
    def name(self) -> str:
        """Internal identifier for this adapter (e.g. 'telegram', 'discord')."""
        pass

    @property
    @abstractmethod
    def platform_name(self) -> str:
        """Human-readable platform name (e.g. 'Telegram', 'Discord')."""
        pass

    @property
    def is_connected(self) -> bool:
        """Whether the adapter is actively connected and servicing requests."""
        return self._is_connected

    @property
    def security_manager(self) -> GatewaySecurityManager:
        """Lazy-loaded or injected GatewaySecurityManager instance."""
        if self._security_manager is None:
            from makima.gateway.security import GatewaySecurityManager
            self._security_manager = GatewaySecurityManager()
        return self._security_manager

    @property
    def engine(self) -> HermesAgentEngine:
        """Lazy-loaded or injected HermesAgentEngine instance."""
        if self._engine is None:
            from makima.runtime import build_engine
            self._engine = build_engine()
        return self._engine

    @property
    def tool_registry(self) -> Any:
        """Cached CapabilityToolRegistry instance for chat profile."""
        if self._tool_registry is None:
            from makima.runtime import build_registry
            from makima.tools.registry import CapabilityToolRegistry
            self._tool_registry = CapabilityToolRegistry(build_registry(), profile="chat")
        return self._tool_registry

    @property
    def tool_gateway(self) -> Any:
        """Cached ToolExecutionGateway wrapping the adapter's tool registry."""
        if self._tool_gateway is None:
            from makima.tools.selection import ToolExecutionGateway
            self._tool_gateway = ToolExecutionGateway(self.tool_registry, approval_policy="fail_closed")
        return self._tool_gateway

    @abstractmethod
    async def start(self) -> None:
        """Starts the adapter connection and event listening loop."""
        pass

    @abstractmethod
    async def stop(self) -> None:
        """Gracefully halts the adapter connection."""
        pass

    @abstractmethod
    async def send_message(
        self,
        recipient_id: Union[str, int],
        text: str,
    ) -> Any:
        """
        Sends a text message to a user or channel.

        Args:
            recipient_id: Platform-specific recipient identifier.
            text: Text content to transmit.
        """
        pass

    @abstractmethod
    async def send_file(
        self,
        recipient_id: Union[str, int],
        file_path: Union[str, Path],
        caption: Optional[str] = None,
    ) -> Any:
        """
        Transmits a document, image, or file payload to a recipient.

        Args:
            recipient_id: Platform-specific recipient identifier.
            file_path: Path to target file on disk.
            caption: Optional text caption accompanying the file.
        """
        pass

    def track_background_task(
        self,
        coro: Any,
        *,
        name: Optional[str] = None,
    ) -> asyncio.Task:
        """Creates a background task and keeps a strong reference until completion."""
        task = asyncio.create_task(coro, name=name) if name else asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    async def drain_background_tasks(self, timeout: float = 5.0) -> None:
        """Cancels and awaits tracked background tasks cleanly during shutdown."""
        current = asyncio.current_task()
        tasks = [t for t in list(self._background_tasks) if t is not current and not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*tasks, return_exceptions=True),
                    timeout=timeout,
                )
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
        for task in list(self._background_tasks):
            if task.done() or task is not current:
                self._background_tasks.discard(task)

    @staticmethod
    def _redact_sensitive_mapping(value: Any, _depth: int = 0) -> Any:
        if _depth > 6:
            return "..."
        if isinstance(value, dict):
            redacted: Dict[str, Any] = {}
            for k, v in value.items():
                key_str = str(k)
                key_lower = key_str.lower()
                if any(tok in key_lower for tok in _SENSITIVE_KEY_TOKENS):
                    redacted[key_str] = "[REDACTED]"
                else:
                    redacted[key_str] = BaseAdapter._redact_sensitive_mapping(v, _depth + 1)
            return redacted
        if isinstance(value, (list, tuple)):
            return [BaseAdapter._redact_sensitive_mapping(item, _depth + 1) for item in value[:20]]
        if isinstance(value, str) and len(value) > 250:
            return value[:247] + "..."
        return value

    @staticmethod
    def format_approval_preview(
        tool_name: str,
        args: Optional[Dict[str, Any]],
        risk_info: Optional[Dict[str, Any]] = None,
        *,
        max_chars: int = 500,
    ) -> str:
        """Formats redacted, secret-filtered, length-bounded tool argument preview for HITL prompts."""
        del tool_name, risk_info
        redacted = BaseAdapter._redact_sensitive_mapping(args or {})
        try:
            raw = json.dumps(redacted, ensure_ascii=False, default=str)
        except Exception:
            raw = str(redacted)
        try:
            cleaned = filter_secrets(raw)
        except Exception:
            cleaned = raw
        if len(cleaned) > max_chars:
            return cleaned[: max(0, max_chars - 3)] + "..."
        return cleaned

    def build_approval_handler(
        self,
        *,
        chat_id: Union[str, int],
        requester_id: Union[str, int],
        send_prompt: Callable[[PendingApproval, Dict[str, Any], Dict[str, Any]], Awaitable[Any]],
        on_resolve: Optional[Callable[[PendingApproval, Optional[bool]], Any]] = None,
    ) -> Callable[[str, Dict[str, Any], Dict[str, Any]], Awaitable[Tuple[bool, Optional[str]]]]:
        """
        Builds a request-scoped async HITL approval handler bound to (self.name, chat_id, requester_id).
        Always invokes on_resolve(pending, resolved_decision) inside finally: when the prompt was sent
        so UI cleanup executes even on timeout or CancelledError.
        """

        async def _approval_handler(
            tool_name: str,
            tool_args: Dict[str, Any],
            risk_info: Dict[str, Any],
        ) -> Tuple[bool, Optional[str]]:
            timeout_s = max(
                0.05,
                float(getattr(self, "approval_timeout_seconds", 120.0) or 120.0),
            )
            pending = self._approval_coordinator.create_pending(
                platform=self.name,
                chat_id=chat_id,
                requester_id=requester_id,
                tool_name=tool_name,
                timeout_seconds=timeout_s,
            )
            resolved_decision: Optional[bool] = None
            prompt_sent = False
            try:
                try:
                    sent = send_prompt(pending, tool_args or {}, risk_info or {})
                    if inspect.isawaitable(sent):
                        await sent
                    prompt_sent = True
                except asyncio.CancelledError:
                    self._approval_coordinator.cancel_pending(pending)
                    raise
                except Exception as exc:
                    logger.warning(
                        "Failed to deliver approval prompt for %s (%s): %s",
                        self.name,
                        chat_id,
                        exc,
                    )
                    self._approval_coordinator.cancel_pending(pending)
                    return False, (
                        f"[TOOL_APPROVAL_DENIED: {tool_name}] "
                        f"Failed to deliver approval prompt ({type(exc).__name__})."
                    )

                approved = await self._approval_coordinator.wait_for_pending(
                    pending,
                    timeout_seconds=timeout_s,
                )
                resolved_decision = bool(approved)
                if resolved_decision:
                    return True, None
                return False, (
                    f"[TOOL_APPROVAL_DENIED: {tool_name}] "
                    f"Action was denied or timed out after {int(round(timeout_s))}s."
                )
            finally:
                self._approval_coordinator.cancel_pending(pending)
                if prompt_sent and on_resolve is not None:
                    try:
                        res = on_resolve(pending, resolved_decision)
                        if inspect.isawaitable(res):
                            await res
                    except asyncio.CancelledError:
                        if resolved_decision is not None:
                            raise
                    except Exception as exc:
                        logger.debug(
                            "Approval on_resolve cleanup warning on %s (%s): %s",
                            self.name,
                            chat_id,
                            exc,
                        )

        return _approval_handler

    async def process_user_query(
        self,
        user_id: Union[str, int],
        query: str,
        user_display_name: Optional[str] = None,
        *,
        approval_handler: Optional[Callable[..., Any]] = None,
    ) -> str:
        """
        Dispatches a user's authorized message into the Hermes agent engine
        and returns the engine's final response content.
        """
        del user_display_name
        session_id = f"gateway:{self.name}:{str(user_id)[:160]}"
        session_lock = self._session_locks.setdefault(session_id, asyncio.Lock())

        async with session_lock:
            try:
                flush_fn = getattr(self.engine, "flush_session_persistence", None)
                if callable(flush_fn):
                    flushed = flush_fn(session_id)
                    if inspect.isawaitable(flushed):
                        await flushed

                gateway = self.tool_gateway
                exec_params = inspect.signature(gateway.execute).parameters
                exec_var_kw = any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in exec_params.values()
                )

                async def _scoped_executor(
                    tool_name: str,
                    tool_args: Optional[Dict[str, Any]] = None,
                    *,
                    idempotency_key: Optional[str] = None,
                ) -> Any:
                    call_kwargs: Dict[str, Any] = {}
                    if exec_var_kw or "approval_handler" in exec_params:
                        call_kwargs["approval_handler"] = approval_handler
                    if exec_var_kw or "idempotency_key" in exec_params:
                        call_kwargs["idempotency_key"] = idempotency_key
                    return await gateway.execute(tool_name, tool_args, **call_kwargs)

                run_kwargs: Dict[str, Any] = {
                    "prompt": query,
                    "tools": gateway,
                    "tool_executor": _scoped_executor,
                    "session_id": session_id,
                }
                run_params = inspect.signature(self.engine.run).parameters
                run_var_kw = any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in run_params.values()
                )
                if run_var_kw or "thinking_mode" in run_params:
                    run_kwargs["thinking_mode"] = "auto"

                result = await self.engine.run(**run_kwargs)
                return result.content
            except Exception as exc:
                logger.error(f"Engine execution error for {self.name}:{user_id}: {exc}", exc_info=True)
                return f"⚠️ Error processing request: {type(exc).__name__}: {str(exc)}"
