"""
Makima v2 — Master Gateway Daemon Core.
Architectural Pattern: Multi-Platform Adapter Supervisor & Async Lifecycle Runner.
Zero-Hardcoding Guarantee: Fully dynamic adapter auto-registration, graceful signal handling, and clean shutdown.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import signal
from typing import Any, Dict, Optional, Set

from makima.config import MakimaSettings, get_settings
from makima.gateway.scheduler import GatewayScheduler
from makima.gateway.security import GatewaySecurityManager

logger = logging.getLogger("makima.gateway.daemon")


class GatewayDaemon:
    """
    Master daemon supervisor for Makima Gateway.
    Coordinates:
      1. Security & pairing authorization manager.
      2. Background cron & reminder scheduler.
      3. Multi-platform messaging adapters (Telegram, Discord, WhatsApp).
      4. Graceful async lifecycle and OS shutdown signals.
    """

    def __init__(
        self,
        settings: Optional[MakimaSettings] = None,
        security_manager: Optional[GatewaySecurityManager] = None,
        scheduler: Optional[GatewayScheduler] = None,
        engine: Optional[Any] = None,
    ):
        self.settings = settings or get_settings()
        self.security = security_manager or GatewaySecurityManager()
        sched_db = (self.settings.state_dir_path / "scheduler.db") if hasattr(self.settings, "state_dir_path") else None
        sched_tz = getattr(getattr(self.settings, "app", None), "timezone", "local") or "local"
        self.scheduler = scheduler or GatewayScheduler(timezone_str=sched_tz, db_path=sched_db)
        self.engine = engine

        self._adapters: Dict[str, Any] = {}
        self._adapter_tasks: Dict[str, asyncio.Task] = {}
        self._background_tasks: Set[asyncio.Task] = set()
        self._is_running = False
        self._shutdown_event = asyncio.Event()
        self._signal_handlers_registered = False
        self._sentinel_event_daemon: Optional[Any] = None

    def create_background_task(self, coro: Any, name: Optional[str] = None) -> asyncio.Task:
        """
        Creates and tracks a background task with strong references in self._background_tasks,
        preventing premature GC cancellation by the Python event loop. Automatically removes
        reference on task completion.
        """
        task = asyncio.create_task(coro, name=name) if name else asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    @property
    def is_running(self) -> bool:
        """Returns True if the daemon is currently active and running."""
        return self._is_running

    @property
    def adapters(self) -> Dict[str, Any]:
        """Dictionary of registered platform adapters."""
        return dict(self._adapters)

    def register_adapter(self, name: str, adapter: Any) -> None:
        """
        Registers a communication platform adapter with the gateway daemon.
        Adapter should implement optional async start() and stop() methods.
        """
        adapter_name = name.lower().strip()
        # A daemon owns the security boundary and runtime. Adapters must share
        # both instances so pairing and session continuity work consistently.
        if self.engine is not None and getattr(adapter, "_engine", None) is None:
            adapter._engine = self.engine
        if getattr(adapter, "_security_manager", None) is None:
            adapter._security_manager = self.security
        self._adapters[adapter_name] = adapter
        logger.info(f"Registered gateway adapter: '{adapter_name}' ({type(adapter).__name__})")

    def unregister_adapter(self, name: str) -> Optional[Any]:
        """Removes a registered adapter from the daemon."""
        return self._adapters.pop(name.lower().strip(), None)

    def get_adapter(self, name: str) -> Optional[Any]:
        """Retrieves a registered platform adapter by name."""
        return self._adapters.get(name.lower().strip())

    def _setup_signals(self) -> None:
        """Configures OS termination signals (SIGINT, SIGTERM) for graceful shutdown."""
        if self._signal_handlers_registered:
            return

        def _handle_signal(sig, frame=None):
            logger.info(f"Received termination signal {sig}. Initiating graceful shutdown...")
            self._shutdown_event.set()

        try:
            # Check if running in main thread
            signal.signal(signal.SIGINT, _handle_signal)
            signal.signal(signal.SIGTERM, _handle_signal)
            self._signal_handlers_registered = True
            logger.debug("Registered OS signal handlers for graceful shutdown.")
        except (ValueError, AttributeError) as e:
            logger.debug(f"Could not register signal handlers (e.g. non-main thread): {e}")

    async def _analyze_sentinel_habits(self) -> Dict[str, Any]:
        """Analyze desktop observations and pass confirmed habits through memory consolidation."""
        from makima.sentinel.habit_engine import run_habit_analysis

        result = await run_habit_analysis()
        if self.engine is None or getattr(self.engine, "sleep_consolidator", None) is None:
            return result
        try:
            habits_path = self.settings.data_dir_path / "HABITS.json"
            if habits_path.exists():
                raw = await asyncio.to_thread(habits_path.read_text, encoding="utf-8")
                await self.engine.sleep_consolidator.consolidate_sentinel_summary(raw)
        except Exception:
            logger.exception("Sentinel habits could not be consolidated into memory")
        return result

    async def start(self) -> None:
        """
        Starts the gateway daemon, scheduler, and all registered adapters.
        """
        if self._is_running:
            logger.warning("GatewayDaemon is already running.")
            return

        logger.info("Starting Makima Gateway Daemon...")
        self._shutdown_event.clear()
        self._setup_signals()

        # 1. Start job scheduler
        self.scheduler.start()

        # 1a. Register Sentinel background jobs (observer, habit engine, proactive daemon)
        try:
            from makima.sentinel.observer import take_snapshot
            from makima.sentinel.proactive_daemon import evaluate_and_act

            self.scheduler.schedule_cron(
                job_id="sentinel_observer",
                cron_expr="* * * * *",   # every minute (60s)
                callback=take_snapshot,
            )
            self.scheduler.schedule_cron(
                job_id="habit_engine_daily",
                cron_expr="0 3 * * *",   # 3:00 AM daily
                callback=self._analyze_sentinel_habits,
            )
            self.scheduler.schedule_cron(
                job_id="proactive_daemon",
                cron_expr="*/5 * * * *", # every 5 minutes
                callback=evaluate_and_act,
            )
            logger.info("Sentinel jobs registered: observer (60s), habit_engine (3am), proactive_daemon (5min)")
        except Exception as _sentinel_err:
            logger.warning("Sentinel jobs could not be registered: %s", _sentinel_err)

        if self.engine is not None and getattr(self.engine, "sleep_consolidator", None) is not None:
            try:
                sweep_minutes = max(1, int(self.settings.memory.consolidation_sweep_minutes))
                self.scheduler.schedule_cron(
                    job_id="memory_idle_consolidation_sweep",
                    cron_expr=f"*/{sweep_minutes} * * * *",
                    callback=self.engine.sleep_consolidator.sweep_idle_sessions,
                )
            except Exception:
                logger.exception("Could not register idle memory consolidation sweep")

        # 1b. Start Sentinel Event-Driven Daemon ("The Listening Devil")
        try:
            from makima.sentinel.event_daemon import SentinelEventDaemon
            self._sentinel_event_daemon = SentinelEventDaemon()
            self._sentinel_event_daemon.start()
            logger.info("Sentinel Event-Driven Daemon ('The Listening Devil') started successfully.")
        except Exception as _devil_err:
            logger.warning("Sentinel event daemon could not be started: %s", _devil_err)

        # 2. Check if initial pairing code is needed
        if self.security.pairing_code_enabled and not self.security.allow_all_users:
            authorized = self.security.list_authorized_users()
            allowlist = self.security.allowlist_user_ids
            if not authorized and not allowlist:
                # Generate pairing code so the owner can connect on startup
                code = self.security.generate_pairing_code()
                logger.info(f"Initial gateway pairing code generated: {code}")

        # 3. Start registered adapters with error isolation
        for name, adapter in self._adapters.items():
            if hasattr(adapter, "start") and callable(adapter.start):
                logger.info(f"Starting adapter '{name}'...")
                try:
                    res = adapter.start()
                    if inspect.isawaitable(res):
                        await res
                except Exception as e:
                    logger.error(f"Error starting adapter '{name}': {e}", exc_info=True)

        self._is_running = True
        logger.info("Makima Gateway Daemon running successfully.")

    async def stop(self) -> None:
        """
        Gracefully stops all registered adapters, stops scheduler, and releases resources.
        """
        if not self._is_running and not self._background_tasks and not self._adapter_tasks:
            return

        logger.info("Stopping Makima Gateway Daemon...")

        # 1. Cancel and drain adapter supervisor tasks
        for task in self._adapter_tasks.values():
            if not task.done():
                task.cancel()
        if self._adapter_tasks:
            await asyncio.gather(*self._adapter_tasks.values(), return_exceptions=True)
            self._adapter_tasks.clear()

        # 2. Stop all registered adapters in reverse order
        for name, adapter in reversed(list(self._adapters.items())):
            if hasattr(adapter, "stop") and callable(adapter.stop):
                logger.info(f"Stopping adapter '{name}'...")
                try:
                    res = adapter.stop()
                    if inspect.isawaitable(res):
                        await res
                except Exception as e:
                    logger.error(f"Error stopping adapter '{name}': {e}", exc_info=True)

        # 2. Stop scheduler
        try:
            self.scheduler.shutdown(wait=False)
            await asyncio.sleep(0.01)
        except Exception as e:
            logger.warning(f"Error during scheduler shutdown: {e}")

        if self.engine is not None and hasattr(self.engine, "stop_memory_consolidation"):
            try:
                await self.engine.stop_memory_consolidation()
            except Exception:
                logger.exception("Error stopping memory consolidation workers")

        # 3. Stop Sentinel event daemon
        if self._sentinel_event_daemon is not None:
            try:
                self._sentinel_event_daemon.stop()
            except Exception as e:
                logger.warning(f"Error stopping Sentinel event daemon: {e}")
            self._sentinel_event_daemon = None

        # 4. Drain any remaining background tasks
        if self._background_tasks:
            for task in list(self._background_tasks):
                if not task.done():
                    task.cancel()
            await asyncio.gather(*list(self._background_tasks), return_exceptions=True)
            self._background_tasks.clear()

        self._is_running = False
        self._shutdown_event.set()
        logger.info("Makima Gateway Daemon stopped cleanly.")

    async def run_forever(self) -> None:
        """
        Runs the gateway daemon until an external cancellation signal or stop() is requested.
        """
        await self.start()
        try:
            await self._shutdown_event.wait()
        finally:
            await self.stop()
