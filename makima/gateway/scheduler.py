"""
Makima v2 — Gateway Async Job Scheduler.
Architectural Pattern: AsyncIOScheduler Integration for One-Shot Reminders and Recurring Cron Tasks.
Zero-Hardcoding Guarantee: Fully dynamic ISO datetime parsing, crontab compilation, and async execution.
"""

from __future__ import annotations

import inspect
import logging
import pickle
import re
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apscheduler.job import Job
from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger

logger = logging.getLogger("makima.gateway.scheduler")


_UTC_OFFSET_RE = re.compile(r"^(?:UTC)?([+-])(\d{2}):?(\d{2})$", re.IGNORECASE)


def resolve_scheduler_timezone(tz_str: Optional[str] = None, *, strict: bool = False) -> tzinfo:
    """Resolve an IANA timezone name, 'local', or UTC offset into a tzinfo object."""
    cleaned = (tz_str or "").strip()
    if not cleaned or cleaned.lower() in {"local", "system", "auto"}:
        try:
            import tzlocal  # type: ignore
            local_tz = tzlocal.get_localzone()
            if local_tz is not None:
                return local_tz
        except Exception as exc:
            logger.debug("tzlocal lookup failed, falling back to OS local offset: %s", exc)
        return datetime.now().astimezone().tzinfo or timezone.utc

    if cleaned.upper() in {"UTC", "GMT", "Z"}:
        return timezone.utc

    offset_match = _UTC_OFFSET_RE.match(cleaned)
    if offset_match:
        sign = 1 if offset_match.group(1) == "+" else -1
        hours = int(offset_match.group(2))
        minutes = int(offset_match.group(3))
        if hours <= 23 and minutes <= 59:
            return timezone(sign * timedelta(hours=hours, minutes=minutes))

    try:
        return ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
        if strict:
            raise ValueError(f"Unknown or invalid timezone '{tz_str}': {exc}") from exc
        logger.warning("Invalid scheduler timezone '%s' (%s); falling back to UTC.", tz_str, exc)
        return timezone.utc


async def _invoke_scheduled_callback(callback: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Safely invokes either an async coroutine or sync function."""
    try:
        if inspect.iscoroutinefunction(callback):
            return await callback(*args, **kwargs)
        res = callback(*args, **kwargs)
        if inspect.isawaitable(res):
            return await res
        return res
    except Exception as e:
        logger.error(f"Error executing scheduled job callback: {e}", exc_info=True)
        return None


async def _run_reminder_job(callback: Callable[..., Any], job_id: str, message: str) -> Any:
    """Top-level picklable runner for one-shot reminder jobs."""
    logger.info(f"Triggering reminder [{job_id}]: {message}")
    try:
        sig = inspect.signature(callback)
        takes_arg = len(sig.parameters) > 0
    except (TypeError, ValueError):
        takes_arg = True
    if takes_arg:
        return await _invoke_scheduled_callback(callback, message)
    return await _invoke_scheduled_callback(callback)


async def _run_cron_job(
    callback: Callable[..., Any],
    job_id: str,
    call_args: Tuple[Any, ...] = (),
    call_kwargs: Optional[Dict[str, Any]] = None,
) -> Any:
    """Top-level picklable runner for recurring cron jobs."""
    logger.debug(f"Executing scheduled cron task [{job_id}]")
    return await _invoke_scheduled_callback(callback, *call_args, **(call_kwargs or {}))


class GatewayScheduler:
    """
    Async job and reminder scheduler for Makima Gateway.
    Powered by APScheduler AsyncIOScheduler.
    Supports:
      1. One-shot time-targeted reminders (ISO datetime / relative).
      2. Recurring cron tasks via standard 5-field cron syntax.
      3. Dynamic job cancellation and introspection.
    """

    def __init__(
        self,
        timezone_str: Optional[str] = "local",
        db_path: Optional[Union[Path, str]] = None,
    ):
        self.tzinfo: tzinfo = resolve_scheduler_timezone(timezone_str)
        self.timezone_str: str = str(
            getattr(self.tzinfo, "key", None)
            or getattr(self.tzinfo, "zone", None)
            or self.tzinfo.tzname(None)
            or timezone_str
            or "UTC"
        )
        self._has_persistent_jobstore = False
        jobstores = None
        if db_path is not None:
            try:
                from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
                p = Path(db_path).expanduser().resolve()
                p.parent.mkdir(parents=True, exist_ok=True)
                jobstores = {
                    "default": SQLAlchemyJobStore(url=f"sqlite:///{p}"),
                    "memory": MemoryJobStore(),
                }
                self._has_persistent_jobstore = True
            except Exception as exc:
                logger.warning(f"Could not initialize persistent SQLAlchemy jobstore for scheduler: {exc}")
        if jobstores is not None:
            self._scheduler = AsyncIOScheduler(timezone=self.tzinfo, jobstores=jobstores)
        else:
            self._scheduler = AsyncIOScheduler(timezone=self.tzinfo)
        self._is_running = False

    @property
    def is_running(self) -> bool:
        """Indicates if the underlying AsyncIOScheduler is active."""
        return self._is_running and bool(self._scheduler.running)

    def start(self) -> None:
        """Starts the async scheduler event loop hooks."""
        if not self._scheduler.running:
            self._scheduler.start()
            self._is_running = True
            logger.info("GatewayScheduler started successfully (timezone=%s).", self.timezone_str)

    def shutdown(self, wait: bool = False) -> None:
        """Shuts down the scheduler and halts pending triggers."""
        if self._scheduler.running:
            self._is_running = False
            self._scheduler.shutdown(wait=wait)
            logger.info("GatewayScheduler shut down cleanly.")
        if self._has_persistent_jobstore:
            jobstores = getattr(self._scheduler, "_jobstores", None)
            if isinstance(jobstores, dict):
                for js in jobstores.values():
                    if hasattr(js, "shutdown"):
                        try:
                            js.shutdown()
                        except Exception:
                            pass
                    engine = getattr(js, "engine", None)
                    if engine is not None and hasattr(engine, "dispose"):
                        try:
                            engine.dispose()
                        except Exception:
                            pass

    @staticmethod
    def _parse_datetime(
        dt_val: Union[str, datetime],
        default_tz: tzinfo = timezone.utc,
    ) -> datetime:
        """Parses ISO string or ensures datetime is timezone-aware (defaulting naive values to default_tz)."""
        if isinstance(dt_val, datetime):
            if dt_val.tzinfo is None:
                return dt_val.replace(tzinfo=default_tz)
            return dt_val

        # Parse ISO string
        clean_str = dt_val.strip()
        # Handle 'Z' suffix for python < 3.11 compatibility
        if clean_str.endswith(("Z", "z")):
            clean_str = clean_str[:-1] + "+00:00"

        dt = datetime.fromisoformat(clean_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=default_tz)
        return dt

    def _select_jobstore(self, *objs: Any) -> str:
        """Route picklable callables to persistent SQLAlchemy store, closures/lambdas to memory."""
        if not self._has_persistent_jobstore:
            return "default"
        try:
            pickle.dumps(objs)
            return "default"
        except Exception:
            logger.debug(
                "Scheduled callable/arguments are not picklable; falling back to in-memory jobstore."
            )
            return "memory"

    def _clear_existing_across_stores(self, job_id: str) -> None:
        existing = self._scheduler.get_job(job_id)
        if existing is not None:
            try:
                self._scheduler.remove_job(job_id)
            except Exception:
                pass

    def schedule_reminder(
        self,
        job_id: str,
        run_at_iso: Union[str, datetime],
        message: str,
        callback: Callable[..., Any],
    ) -> Job:
        """
        Schedules a one-shot reminder at a specific timestamp.

        Args:
            job_id: Unique identifier for the reminder.
            run_at_iso: Target ISO timestamp (e.g. '2026-10-01T12:00:00Z') or datetime.
            message: Content / text of the reminder.
            callback: Async or sync callable invoked when reminder triggers: fn(message) or fn().
        """
        run_dt = self._parse_datetime(run_at_iso, default_tz=self.tzinfo)
        trigger = DateTrigger(run_date=run_dt, timezone=self.tzinfo)
        jobstore_name = self._select_jobstore(_run_reminder_job, callback, job_id, message)
        self._clear_existing_across_stores(job_id)

        job = self._scheduler.add_job(
            _run_reminder_job,
            trigger=trigger,
            args=[callback, job_id, message],
            id=job_id,
            name=f"reminder:{job_id}",
            jobstore=jobstore_name,
            replace_existing=True,
            misfire_grace_time=None,
        )
        logger.info(f"Scheduled one-shot reminder [{job_id}] for {run_dt.isoformat()}")
        return job

    def schedule_cron(
        self,
        job_id: str,
        cron_expr: str,
        callback: Callable[..., Any],
        args: Optional[List[Any]] = None,
        kwargs: Optional[Dict[str, Any]] = None,
    ) -> Job:
        """
        Schedules a recurring cron task using standard 5-field syntax.

        Args:
            job_id: Unique identifier for the cron task.
            cron_expr: Standard cron expression (e.g. '*/5 * * * *' or '0 9 * * 1-5').
            callback: Async or sync callable to execute on schedule.
            args: Positional arguments to forward to callback.
            kwargs: Keyword arguments to forward to callback.
        """
        trigger = CronTrigger.from_crontab(cron_expr.strip(), timezone=self.tzinfo)
        call_args = tuple(args or ())
        call_kwargs = dict(kwargs or {})
        jobstore_name = self._select_jobstore(_run_cron_job, callback, job_id, call_args, call_kwargs)
        self._clear_existing_across_stores(job_id)

        job = self._scheduler.add_job(
            _run_cron_job,
            trigger=trigger,
            args=[callback, job_id, call_args, call_kwargs],
            id=job_id,
            name=f"cron:{job_id}",
            jobstore=jobstore_name,
            replace_existing=True,
        )
        logger.info(f"Scheduled recurring cron task [{job_id}] with expression '{cron_expr}' (tz={self.timezone_str})")
        return job

    def cancel_job(self, job_id: str) -> bool:
        """
        Cancels and removes a scheduled job by its identifier.
        Returns True if job was found and removed, False otherwise.
        """
        job = self._scheduler.get_job(job_id)
        if job:
            self._scheduler.remove_job(job_id)
            logger.info(f"Cancelled scheduled job [{job_id}]")
            return True
        return False

    def list_jobs(self) -> List[Dict[str, Any]]:
        """Returns details for all currently scheduled jobs."""
        jobs = self._scheduler.get_jobs()
        job_list = []
        for j in jobs:
            next_run = j.next_run_time.isoformat() if j.next_run_time else None
            job_list.append({
                "id": j.id,
                "name": j.name,
                "next_run_time": next_run,
                "trigger": str(j.trigger),
                "pending": j.next_run_time is not None,
            })
        return job_list
