"""
Makima v2 — Hermes-Style Cron & Automation Tool (Step 27).
Architectural Pattern: AsyncIOScheduler Integration with Native Triggers.
Zero-Hardcoding Guarantee: Fully dynamic crontab parsing, interval conversion, and async execution.
No custom polling loops, zero file locks — 100% library-first with APScheduler.
"""

from __future__ import annotations

import inspect
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple, Union

from apscheduler.job import Job
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from makima.core.telemetry import get_telemetry
from makima.gateway.scheduler import resolve_scheduler_timezone
from makima.tools.registry import tool

logger = logging.getLogger("makima.tools.automation.cronjob")

# ---------------------------------------------------------------------------
# Scheduler Singleton, SQLite Persistence & Timezone Resolution
# ---------------------------------------------------------------------------

_SCHEDULER: Optional[AsyncIOScheduler] = None
_JOB_METADATA: Dict[str, Dict[str, Any]] = {}
_NOTIFICATION_HANDLERS: List[Callable[[Dict[str, Any]], Any]] = []
_EXECUTION_HISTORY: List[Dict[str, Any]] = []
_STORE_LOCK = threading.RLock()


def _resolve_cron_db_path() -> Path:
    configured = os.getenv("MAKIMA_CRON_DB_PATH", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    try:
        from makima.config import get_settings
        settings = get_settings()
        if hasattr(settings, "state_dir_path"):
            return (settings.state_dir_path / "cronjobs.db").resolve()
    except Exception:
        pass
    return (Path.home() / ".makima" / "state" / "cronjobs.db").resolve()


def _default_cron_timezone_str() -> str:
    try:
        from makima.config import get_settings
        tz_val = getattr(getattr(get_settings(), "app", None), "timezone", None)
        if tz_val:
            return str(tz_val)
    except Exception:
        pass
    return "local"


def _resolve_cron_tz(tz_str: Optional[str] = None, *, strict: bool = False) -> Tuple[tzinfo, str]:
    raw_tz = (tz_str or "").strip() or _default_cron_timezone_str()
    tz_obj = resolve_scheduler_timezone(raw_tz, strict=strict)
    label = str(
        getattr(tz_obj, "key", None)
        or getattr(tz_obj, "zone", None)
        or tz_obj.tzname(None)
        or raw_tz
    )
    return tz_obj, label


class _CronStore:
    """Thread-safe stdlib SQLite store for surviving restarts with full trigger/timezone fidelity."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with _STORE_LOCK:
            with closing(self._connect()) as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS cron_jobs (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        prompt TEXT NOT NULL DEFAULT '',
                        schedule TEXT NOT NULL DEFAULT '',
                        delay_seconds REAL,
                        run_at_iso TEXT,
                        timezone TEXT NOT NULL DEFAULT 'local',
                        created_at TEXT NOT NULL,
                        enabled INTEGER NOT NULL DEFAULT 1,
                        last_run TEXT,
                        run_count INTEGER NOT NULL DEFAULT 0
                    )
                    """
                )
                conn.commit()

    def upsert(self, record: Dict[str, Any]) -> None:
        with _STORE_LOCK:
            with closing(self._connect()) as conn:
                conn.execute(
                    """
                    INSERT INTO cron_jobs (
                        id, name, prompt, schedule, delay_seconds, run_at_iso,
                        timezone, created_at, enabled, last_run, run_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name=excluded.name,
                        prompt=excluded.prompt,
                        schedule=excluded.schedule,
                        delay_seconds=excluded.delay_seconds,
                        run_at_iso=excluded.run_at_iso,
                        timezone=excluded.timezone,
                        created_at=excluded.created_at,
                        enabled=excluded.enabled,
                        last_run=excluded.last_run,
                        run_count=excluded.run_count
                    """,
                    (
                        str(record["id"]),
                        str(record["name"]),
                        str(record.get("prompt") or ""),
                        str(record.get("schedule") or ""),
                        record.get("delay_seconds"),
                        record.get("run_at_iso"),
                        str(record.get("timezone") or "local"),
                        str(record.get("created_at") or datetime.now(timezone.utc).isoformat()),
                        1 if record.get("enabled", True) else 0,
                        record.get("last_run"),
                        int(record.get("run_count") or 0),
                    ),
                )
                conn.commit()

    def update_enabled(self, job_id: str, enabled: bool) -> None:
        with _STORE_LOCK:
            with closing(self._connect()) as conn:
                conn.execute(
                    "UPDATE cron_jobs SET enabled = ? WHERE id = ?",
                    (1 if enabled else 0, job_id),
                )
                conn.commit()

    def record_run(self, job_id: str, last_run: str, run_count: int) -> None:
        with _STORE_LOCK:
            with closing(self._connect()) as conn:
                conn.execute(
                    "UPDATE cron_jobs SET last_run = ?, run_count = ? WHERE id = ?",
                    (last_run, int(run_count), job_id),
                )
                conn.commit()

    def delete(self, job_id: str) -> None:
        with _STORE_LOCK:
            with closing(self._connect()) as conn:
                conn.execute("DELETE FROM cron_jobs WHERE id = ?", (job_id,))
                conn.commit()

    def list_all(self) -> List[Dict[str, Any]]:
        with _STORE_LOCK:
            with closing(self._connect()) as conn:
                rows = conn.execute("SELECT * FROM cron_jobs ORDER BY created_at ASC").fetchall()
                return [
                    {
                        "id": row["id"],
                        "name": row["name"],
                        "prompt": row["prompt"],
                        "schedule": row["schedule"],
                        "delay_seconds": row["delay_seconds"],
                        "run_at_iso": row["run_at_iso"],
                        "timezone": row["timezone"],
                        "created_at": row["created_at"],
                        "enabled": bool(row["enabled"]),
                        "last_run": row["last_run"],
                        "run_count": int(row["run_count"] or 0),
                    }
                    for row in rows
                ]

    def clear(self) -> None:
        with _STORE_LOCK:
            with closing(self._connect()) as conn:
                conn.execute("DELETE FROM cron_jobs")
                conn.commit()


def _get_store() -> _CronStore:
    return _CronStore(_resolve_cron_db_path())


def _rehydrate_persisted_jobs(scheduler: AsyncIOScheduler) -> None:
    """Re-registers persisted scheduled jobs onto a freshly created scheduler instance."""
    try:
        saved_records = _get_store().list_all()
    except Exception as exc:
        logger.warning("Failed to load persisted cron jobs: %s", exc)
        return

    now_utc = datetime.now(timezone.utc)
    for rec in saved_records:
        job_id = rec["id"]
        job_name = rec["name"]
        prompt = rec.get("prompt", "")
        tz_str = rec.get("timezone") or _default_cron_timezone_str()
        run_at_iso = rec.get("run_at_iso")
        schedule = rec.get("schedule") or ""
        enabled = bool(rec.get("enabled", True))
        run_count = int(rec.get("run_count") or 0)

        try:
            is_one_shot = False
            if run_at_iso:
                is_one_shot = True
                tz_obj, _ = _resolve_cron_tz(tz_str, strict=False)
                run_dt = datetime.fromisoformat(run_at_iso)
                if run_dt.tzinfo is None:
                    run_dt = run_dt.replace(tzinfo=tz_obj)
                if run_count > 0 and run_dt.astimezone(timezone.utc) <= now_utc:
                    continue
                trigger: Union[DateTrigger, CronTrigger, IntervalTrigger] = DateTrigger(
                    run_date=run_dt,
                    timezone=run_dt.tzinfo or tz_obj,
                )
            elif schedule:
                trigger, _ = _build_trigger_with_meta(schedule=schedule, delay_seconds=None, tz_str=tz_str)
            else:
                continue

            add_kwargs: Dict[str, Any] = {
                "trigger": trigger,
                "args": [job_id, job_name, prompt],
                "id": job_id,
                "name": job_name,
                "replace_existing": True,
            }
            if is_one_shot:
                add_kwargs["misfire_grace_time"] = None

            job = scheduler.add_job(_cron_job_executor, **add_kwargs)
            if not enabled:
                job.pause()

            _JOB_METADATA[job_id] = {
                "id": job_id,
                "name": job_name,
                "prompt": prompt,
                "schedule": schedule,
                "delay_seconds": rec.get("delay_seconds"),
                "run_at_iso": run_at_iso,
                "timezone": tz_str,
                "trigger": str(job.trigger),
                "created_at": rec.get("created_at"),
                "enabled": enabled,
                "last_run": rec.get("last_run"),
                "run_count": run_count,
            }
        except Exception as exc:
            logger.warning("Skipping invalid persisted cron job '%s': %s", job_id, exc)


def get_scheduler() -> AsyncIOScheduler:
    """
    Returns the global AsyncIOScheduler singleton instance,
    configured with Makima's active timezone and rehydrated from SQLite persistence.
    """
    global _SCHEDULER
    if _SCHEDULER is None:
        tz_obj, _ = _resolve_cron_tz(None, strict=False)
        _SCHEDULER = AsyncIOScheduler(timezone=tz_obj)
        _rehydrate_persisted_jobs(_SCHEDULER)
    return _SCHEDULER


def start_scheduler() -> AsyncIOScheduler:
    """
    Starts the global AsyncIOScheduler if it is not already running.
    Returns the running AsyncIOScheduler instance.
    """
    scheduler = get_scheduler()
    if not scheduler.running:
        scheduler.start()
        logger.info("Automation AsyncIOScheduler started successfully (timezone=%s).", scheduler.timezone)
    return scheduler


def shutdown_scheduler(wait: bool = False) -> None:
    """
    Shuts down the global AsyncIOScheduler and cleans up the in-memory instance reference
    without deleting persisted SQLite jobs.
    """
    global _SCHEDULER
    if _SCHEDULER is not None:
        if _SCHEDULER.running:
            _SCHEDULER.shutdown(wait=wait)
            logger.info("Automation AsyncIOScheduler shut down.")
        _SCHEDULER = None


def reset_scheduler(clear_db: bool = True) -> None:
    """Resets the scheduler, metadata, and handlers (useful for test isolation)."""
    shutdown_scheduler(wait=False)
    _JOB_METADATA.clear()
    _NOTIFICATION_HANDLERS.clear()
    _EXECUTION_HISTORY.clear()
    if clear_db:
        try:
            _get_store().clear()
        except Exception as exc:
            logger.debug("Cron store clear skipped: %s", exc)


# ---------------------------------------------------------------------------
# Notification & Execution Hooks
# ---------------------------------------------------------------------------

def _send_default_notification(payload: Dict[str, Any]) -> bool:
    """Deliver a scheduled reminder as a Windows toast when no handler is wired."""
    if os.name != "nt":
        return False
    try:
        from makima.tools.os.notifications import show_desktop_notification

        title = f"NEURIX AI reminder: {str(payload.get('name') or 'Scheduled job')[:100]}"
        message = str(payload.get("prompt") or "A scheduled NEURIX AI job has fired.")[:1800]
        result = show_desktop_notification(title=title, message=message)
        return bool(isinstance(result, dict) and result.get("success"))
    except Exception as exc:
        logger.warning("Default scheduled-reminder notification failed: %s", exc)
        return False


def register_notification_handler(handler: Callable[[Dict[str, Any]], Any]) -> None:
    """Registers a callback or listener to receive cronjob execution notifications."""
    if handler not in _NOTIFICATION_HANDLERS:
        _NOTIFICATION_HANDLERS.append(handler)


def unregister_notification_handler(handler: Callable[[Dict[str, Any]], Any]) -> None:
    """Unregisters a previously registered notification handler."""
    if handler in _NOTIFICATION_HANDLERS:
        _NOTIFICATION_HANDLERS.remove(handler)


def clear_notification_handlers() -> None:
    """Clears all registered notification handlers."""
    _NOTIFICATION_HANDLERS.clear()


def get_execution_history() -> List[Dict[str, Any]]:
    """Returns a copy of the execution history of scheduled jobs."""
    return list(_EXECUTION_HISTORY)


def clear_execution_history() -> None:
    """Clears the execution history."""
    _EXECUTION_HISTORY.clear()


async def _cron_job_executor(job_id: str, name: str, prompt: str) -> Dict[str, Any]:
    """
    Standard execution callback triggered by APScheduler when a job fires.
    Logs execution, emits telemetry event, persists run count, and notifies registered handlers.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    now_ts = time.time()
    logger.info("Cronjob fired: [%s] '%s' | Prompt: %s", job_id, name, prompt)

    # 1. Update job metadata & persist run history
    new_count = 1
    if job_id in _JOB_METADATA:
        new_count = int(_JOB_METADATA[job_id].get("run_count", 0)) + 1
        _JOB_METADATA[job_id]["last_run"] = now_iso
        _JOB_METADATA[job_id]["run_count"] = new_count
    try:
        _get_store().record_run(job_id, now_iso, new_count)
    except Exception as exc:
        logger.debug("Could not persist cron run count for '%s': %s", job_id, exc)

    payload: Dict[str, Any] = {
        "job_id": job_id,
        "name": name,
        "prompt": prompt,
        "status": "fired",
        "timestamp": now_ts,
        "fired_at": now_iso,
    }

    # 2. Emit telemetry event
    try:
        tel = get_telemetry()
        await tel.emit("cronjob.execute", {
            "job_id": job_id,
            "name": name,
            "prompt": prompt,
            "fired_at": now_iso,
        })
    except Exception as exc:
        logger.warning("Telemetry emit failed for cronjob [%s]: %s", job_id, exc)

    # 3. Dispatch to registered handlers.
    handler_results = []
    for handler in list(_NOTIFICATION_HANDLERS):
        try:
            if inspect.iscoroutinefunction(handler):
                res = await handler(payload)
            else:
                res = handler(payload)
                if inspect.isawaitable(res):
                    res = await res
            handler_results.append(res)
        except Exception as exc:
            logger.error("Error in cronjob notification handler: %s", exc, exc_info=True)

    if not handler_results:
        notification_sent = _send_default_notification(payload)
        if notification_sent:
            handler_results.append({"default_notification": True})
        else:
            logger.warning(
                "Scheduled job '%s' fired without a notification handler; event was recorded but no user notification was delivered.",
                job_id,
            )

    _EXECUTION_HISTORY.append(payload)
    if len(_EXECUTION_HISTORY) > 500:
        del _EXECUTION_HISTORY[: len(_EXECUTION_HISTORY) - 500]

    return {
        "job_id": job_id,
        "name": name,
        "prompt": prompt,
        "status": "fired",
        "fired_at": now_iso,
        "handlers_notified": len(handler_results),
    }


# ---------------------------------------------------------------------------
# Trigger Parsing & Resolution
# ---------------------------------------------------------------------------

CRON_PRESETS: Dict[str, str] = {
    "@hourly": "0 * * * *",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@weekly": "0 0 * * 0",
    "@monthly": "0 0 1 * *",
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
}


def _parse_interval_trigger(val: str, tz_obj: Optional[tzinfo] = None) -> IntervalTrigger:
    """Parses interval strings such as 'interval:60', 'interval:10m', 'interval:2h'."""
    if tz_obj is None:
        tz_obj, _ = _resolve_cron_tz(None, strict=False)
    raw = val.strip().lower()
    if raw.startswith("interval:"):
        raw = raw[len("interval:"):].strip()
    elif raw.startswith("interval="):
        raw = raw[len("interval="):].strip()
    elif raw.startswith("every "):
        raw = raw[len("every "):].strip()

    m = re.match(r"^(\d+(?:\.\d+)?)\s*([a-zA-Z]*)$", raw)
    if not m:
        raise ValueError(
            f"Invalid interval format: '{val}'. Expected format e.g. 'interval:60', 'interval:10m', 'interval:1h'"
        )

    amount = float(m.group(1))
    unit = m.group(2).lower()

    if unit in ("", "s", "sec", "secs", "second", "seconds"):
        return IntervalTrigger(seconds=amount, timezone=tz_obj)
    elif unit in ("m", "min", "mins", "minute", "minutes"):
        return IntervalTrigger(minutes=amount, timezone=tz_obj)
    elif unit in ("h", "hr", "hrs", "hour", "hours"):
        return IntervalTrigger(hours=amount, timezone=tz_obj)
    elif unit in ("d", "day", "days"):
        return IntervalTrigger(days=amount, timezone=tz_obj)
    elif unit in ("w", "wk", "wks", "week", "weeks"):
        return IntervalTrigger(weeks=amount, timezone=tz_obj)
    else:
        raise ValueError(f"Unknown interval unit '{unit}' in '{val}'. Supported units: s, m, h, d, w")


def _build_trigger_with_meta(
    schedule: str = "",
    delay_seconds: Optional[float] = None,
    tz_str: Optional[str] = None,
) -> Tuple[Union[DateTrigger, CronTrigger, IntervalTrigger], Optional[str]]:
    """Builds a timezone-aware trigger plus optional concrete one-shot ISO timestamp for persistence."""
    tz_obj, _ = _resolve_cron_tz(tz_str, strict=bool(tz_str))

    # 1. Delay seconds -> DateTrigger (now + delay_seconds)
    if delay_seconds is not None:
        if delay_seconds < 0:
            raise ValueError(f"delay_seconds must be non-negative, got {delay_seconds}")
        run_at = datetime.now(tz_obj) + timedelta(seconds=float(delay_seconds))
        return DateTrigger(run_date=run_at, timezone=tz_obj), run_at.isoformat()

    # 2. Schedule string
    clean_sched = schedule.strip()
    if not clean_sched:
        raise ValueError("Either 'schedule' or 'delay_seconds' must be provided.")

    # Check natural 'in <amount> <unit>' delay (e.g. 'in 10 minutes', 'in 30s', 'in 1 hr')
    in_m = re.match(r"^in\s+(\d+(?:\.\d+)?)\s*([a-zA-Z]*)$", clean_sched, re.IGNORECASE)
    if in_m:
        val = float(in_m.group(1))
        unit = in_m.group(2).lower()
        multiplier = 1.0
        if unit in ("", "s", "sec", "secs", "second", "seconds"):
            multiplier = 1.0
        elif unit in ("m", "min", "mins", "minute", "minutes"):
            multiplier = 60.0
        elif unit in ("h", "hr", "hrs", "hour", "hours"):
            multiplier = 3600.0
        elif unit in ("d", "day", "days"):
            multiplier = 86400.0
        elif unit in ("w", "wk", "wks", "week", "weeks"):
            multiplier = 604800.0
        run_at = datetime.now(tz_obj) + timedelta(seconds=val * multiplier)
        return DateTrigger(run_date=run_at, timezone=tz_obj), run_at.isoformat()

    # Check ISO-8601 one-shot timestamp (e.g. '2026-12-01T09:00:00' or '2026-12-01T09:00:00Z')
    if re.match(r"^\d{4}-\d{2}-\d{2}(?:[T\s]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?", clean_sched):
        iso_candidate = clean_sched[:-1] + "+00:00" if clean_sched.endswith(("Z", "z")) else clean_sched
        try:
            run_dt = datetime.fromisoformat(iso_candidate)
            if run_dt.tzinfo is None:
                run_dt = run_dt.replace(tzinfo=tz_obj)
            return DateTrigger(run_date=run_dt, timezone=run_dt.tzinfo or tz_obj), run_dt.isoformat()
        except ValueError as exc:
            raise ValueError(f"Invalid ISO datetime schedule '{schedule}': {exc}") from exc

    # Check interval
    lowered = clean_sched.lower()
    if lowered.startswith("interval:") or lowered.startswith("interval=") or lowered.startswith("every "):
        return _parse_interval_trigger(clean_sched, tz_obj=tz_obj), None

    # Check cron preset
    if clean_sched in CRON_PRESETS:
        clean_sched = CRON_PRESETS[clean_sched]

    # Check 5-field cron
    parts = clean_sched.split()
    if len(parts) == 5:
        try:
            return CronTrigger.from_crontab(clean_sched, timezone=tz_obj), None
        except Exception as exc:
            raise ValueError(f"Failed to parse cron expression '{clean_sched}': {exc}") from exc

    # Fallback: try parsing as interval if e.g. '60s' or '10m'
    try:
        return _parse_interval_trigger(clean_sched, tz_obj=tz_obj), None
    except Exception:
        pass

    raise ValueError(
        f"Unrecognized schedule expression: '{schedule}'. "
        f"Provide a 5-field cron format (e.g. '0 9 * * *'), an interval (e.g. 'interval:60', 'every 10m'), "
        f"an ISO datetime (e.g. '2026-12-01T09:00:00'), or a relative delay (e.g. 'in 15 minutes')."
    )


def _find_job(scheduler: AsyncIOScheduler, target: str) -> Optional[Job]:
    """Finds an active job by ID or name (with case-insensitive fallback)."""
    if not target:
        return None

    # 1. Exact ID match
    job = scheduler.get_job(target)
    if job is not None:
        return job

    # 2. Single-pass Name or Case-insensitive match
    target_lower = target.lower()
    fallback_job = None
    for j in scheduler.get_jobs():
        if j.name == target:
            return j
        if fallback_job is None and (j.id.lower() == target_lower or (j.name and j.name.lower() == target_lower)):
            fallback_job = j

    return fallback_job


# ---------------------------------------------------------------------------
# Tool Implementation: cronjob_manage
# ---------------------------------------------------------------------------

@tool(
    name="cronjob_manage",
    description=(
        "Manage Makima's scheduled reminders and recurring jobs. Supports a one-shot delay (delay_seconds), "
        "5-field cron expression (for example schedule='0 9 * * *'), and intervals such as schedule='interval:60'. "
        "Actions: create, list, pause, resume, remove, run. Use only for explicit scheduling or managing an existing job; "
        "do not use it to perform an immediate task."
    ),
    tags=["automation", "cron", "scheduler", "jobs"],
    purpose="Create, inspect, pause, resume, manually run, or remove scheduled reminders and recurring jobs.",
    capabilities=[
        "Create one-shot delayed jobs or recurring cron/interval jobs.",
        "List existing jobs and their next run time.",
        "Pause, resume, manually run, or remove a named job.",
    ],
    use_when=[
        "The user explicitly asks to remind them later, schedule a future action, or repeat a task periodically.",
        "The user asks to list, pause, resume, manually run, or remove an already scheduled job.",
    ],
    avoid_when=[
        "The user asks for an immediate action rather than a scheduled one.",
        "The user asks a question about time/date without requesting a reminder or recurring job.",
        "The user asks to execute an automated workflow; confirm that a scheduled handler supports it instead of assuming the prompt field itself runs arbitrary workflows.",
    ],
    examples=[
        "Remind me in 30 minutes to check the download.",
        "Schedule a recurring status check every hour.",
        "List and remove an existing reminder by name.",
    ],
    side_effect="Creates or changes scheduler jobs; jobs can continue firing until paused or removed.",
)
async def cronjob_manage(
    action: Literal["create", "list", "pause", "resume", "remove", "run"],
    name: str = "",
    prompt: str = "",
    schedule: str = "",
    delay_seconds: Optional[float] = None,
    enabled: bool = True,
    timezone: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Manages scheduled cron jobs, reminders, and periodic background tasks.

    Args:
        action: The operation to perform ('create', 'list', 'pause', 'resume', 'remove', 'run').
        name: Name or identifier of the job.
        prompt: Task prompt or notification message executed when the job fires.
        schedule: Cron expression (e.g. '0 9 * * *'), interval (e.g. 'interval:60'), or ISO datetime.
        delay_seconds: Delay in seconds from now for one-shot execution (uses DateTrigger).
        enabled: Whether the job is initially enabled (default: True).
        timezone: Optional IANA timezone (e.g. 'Asia/Kolkata', 'America/New_York', or 'local').

    Returns:
        Dict with status and details of the operation.
    """
    act = action.strip().lower()
    # Normalize common action aliases
    ACTION_ALIASES = {
        "add": "create",
        "new": "create",
        "set": "create",
        "schedule": "create",
        "delete": "remove",
        "del": "remove",
        "cancel": "remove",
        "stop": "pause",
        "start": "resume",
        "unpause": "resume",
        "status": "list",
        "show": "list",
        "all": "list",
        "jobs": "list",
        "execute": "run",
        "trigger": "run",
    }
    act = ACTION_ALIASES.get(act, act)

    if act in ("history", "logs", "log"):
        history = get_execution_history()
        return {
            "status": "success",
            "count": len(history),
            "history": history,
        }

    scheduler = start_scheduler()

    # 1. CREATE
    if act == "create":
        job_name = name.strip() or f"job_{uuid.uuid4().hex[:8]}"
        job_id = job_name

        try:
            _, tz_label = _resolve_cron_tz(timezone, strict=bool(timezone))
            trigger, run_at_iso = _build_trigger_with_meta(
                schedule=schedule,
                delay_seconds=delay_seconds,
                tz_str=timezone,
            )
        except Exception as exc:
            return {"status": "error", "error": str(exc)}

        create_kwargs: Dict[str, Any] = {
            "trigger": trigger,
            "args": [job_id, job_name, prompt],
            "id": job_id,
            "name": job_name,
            "replace_existing": True,
        }
        if run_at_iso is not None:
            create_kwargs["misfire_grace_time"] = None
        job = scheduler.add_job(_cron_job_executor, **create_kwargs)

        if not enabled:
            job.pause()

        created_at_iso = datetime.now().astimezone().isoformat()
        record = {
            "id": job_id,
            "name": job_name,
            "prompt": prompt,
            "schedule": schedule,
            "delay_seconds": delay_seconds,
            "run_at_iso": run_at_iso,
            "timezone": tz_label,
            "trigger": str(job.trigger),
            "created_at": created_at_iso,
            "enabled": enabled,
            "last_run": None,
            "run_count": 0,
        }
        _JOB_METADATA[job_id] = record
        try:
            _get_store().upsert(record)
        except Exception as exc:
            logger.warning("Failed to persist cron job '%s' to SQLite: %s", job_id, exc)

        return {
            "status": "created",
            "job_id": job.id,
            "name": job.name,
            "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None,
            "timezone": tz_label,
            "trigger": str(job.trigger),
            "prompt": prompt,
            "enabled": enabled,
        }

    # 2. LIST
    elif act == "list":
        jobs_list: List[Dict[str, Any]] = []
        for j in scheduler.get_jobs():
            meta = _JOB_METADATA.get(j.id, {})
            job_prompt = meta.get("prompt", "")
            if not job_prompt and len(j.args) > 2:
                job_prompt = str(j.args[2])

            jobs_list.append({
                "id": j.id,
                "name": j.name,
                "next_run_time": j.next_run_time.isoformat() if j.next_run_time else None,
                "timezone": meta.get("timezone") or str(getattr(scheduler.timezone, "key", scheduler.timezone)),
                "trigger": str(j.trigger),
                "prompt": job_prompt,
                "paused": j.next_run_time is None,
                "enabled": meta.get("enabled", j.next_run_time is not None),
            })

        return {
            "status": "success",
            "count": len(jobs_list),
            "jobs": jobs_list,
        }

    # 3. PAUSE
    elif act == "pause":
        target = name.strip()
        if not target:
            return {"status": "error", "error": "Action 'pause' requires 'name' (or job ID)."}

        job = _find_job(scheduler, target)
        if job is None:
            return {"status": "error", "error": f"Job '{target}' not found."}

        job.pause()
        if job.id in _JOB_METADATA:
            _JOB_METADATA[job.id]["enabled"] = False
        try:
            _get_store().update_enabled(job.id, False)
        except Exception as exc:
            logger.debug("Cron store pause sync failed for '%s': %s", job.id, exc)

        return {
            "status": "paused",
            "job_id": job.id,
            "name": job.name,
        }

    # 4. RESUME
    elif act == "resume":
        target = name.strip()
        if not target:
            return {"status": "error", "error": "Action 'resume' requires 'name' (or job ID)."}

        job = _find_job(scheduler, target)
        if job is None:
            return {"status": "error", "error": f"Job '{target}' not found."}

        job.resume()
        if job.id in _JOB_METADATA:
            _JOB_METADATA[job.id]["enabled"] = True
        try:
            _get_store().update_enabled(job.id, True)
        except Exception as exc:
            logger.debug("Cron store resume sync failed for '%s': %s", job.id, exc)

        return {
            "status": "resumed",
            "job_id": job.id,
            "name": job.name,
            "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None,
        }

    # 5. REMOVE
    elif act == "remove":
        target = name.strip()
        if not target:
            return {"status": "error", "error": "Action 'remove' requires 'name' (or job ID)."}

        job = _find_job(scheduler, target)
        if job is None:
            return {"status": "error", "error": f"Job '{target}' not found."}

        job_id = job.id
        job_name = job.name
        job.remove()
        _JOB_METADATA.pop(job_id, None)
        try:
            _get_store().delete(job_id)
        except Exception as exc:
            logger.debug("Cron store delete sync failed for '%s': %s", job_id, exc)

        return {
            "status": "removed",
            "job_id": job_id,
            "name": job_name,
        }

    # 6. RUN
    elif act == "run":
        target = name.strip()
        if not target:
            return {"status": "error", "error": "Action 'run' requires 'name' (or job ID)."}

        job = _find_job(scheduler, target)
        if job is None:
            return {"status": "error", "error": f"Job '{target}' not found."}

        func = job.func
        args = job.args or ()
        kwargs = job.kwargs or {}

        try:
            if inspect.iscoroutinefunction(func):
                res = await func(*args, **kwargs)
            else:
                res = func(*args, **kwargs)
                if inspect.isawaitable(res):
                    res = await res
        except Exception as exc:
            logger.error("Error executing job '%s' immediately: %s", target, exc, exc_info=True)
            return {"status": "error", "error": f"Execution error: {exc}"}

        return {
            "status": "executed",
            "job_id": job.id,
            "name": job.name,
            "result": res,
        }

    # UNKNOWN ACTION
    else:
        return {
            "status": "error",
            "error": f"Unknown action '{action}'. Supported actions: create, list, pause, resume, remove, run.",
        }
