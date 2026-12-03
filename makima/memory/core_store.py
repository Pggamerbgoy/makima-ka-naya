"""Bounded core blocks and searchable archival facts for Makima memory."""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Union

import aiosqlite

from makima.config import get_settings

logger = logging.getLogger("makima.memory.core_store")

BlockName = Literal["user_profile", "preferences", "active_projects", "working_notes"]
FactKind = Literal["profile", "preference", "project_fact", "habit"]

BLOCKS: Dict[str, Dict[str, Any]] = {
    "user_profile": {"max_chars": 900, "default": "- Language: English / Hinglish\n- OS: Windows"},
    "preferences": {"max_chars": 1200, "default": "- Style: Direct, concise, technical."},
    "active_projects": {"max_chars": 1400, "default": ""},
    "working_notes": {"max_chars": 1000, "default": ""},
}
MIGRATION_KEY = "markdown_core_migration_v1"


class CoreMemoryStore:
    """SQLite source of truth with bounded blocks and Markdown compatibility views."""

    def __init__(
        self,
        db_path: Optional[Union[Path, str]] = None,
        markdown_dir: Optional[Union[Path, str]] = None,
    ) -> None:
        settings = None
        try:
            settings = get_settings()
        except Exception:
            pass
        default_data = Path(settings.data_dir_path) if settings else Path.home() / ".makima"
        default_db = Path(settings.sqlite_db_path).parent / "core_memory.db" if settings else default_data / "state" / "core_memory.db"
        self.db_path: Union[Path, str] = ":memory:" if db_path == ":memory:" else Path(db_path).expanduser() if db_path else default_db
        self.markdown_dir = Path(markdown_dir).expanduser() if markdown_dir else default_data
        self.user_path = self.markdown_dir / "USER.md"
        self.memory_path = self.markdown_dir / "MEMORY.md"
        self._db: Optional[aiosqlite.Connection] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lock: Optional[asyncio.Lock] = None
        self._lock_loop: Optional[asyncio.AbstractEventLoop] = None
        self._migration_lock: Optional[asyncio.Lock] = None
        self._migration_loop: Optional[asyncio.AbstractEventLoop] = None
        self._view_lock: Optional[asyncio.Lock] = None
        self._view_loop: Optional[asyncio.AbstractEventLoop] = None
        self._initialized = False
        self._prompt_cache: Optional[str] = None
        self._fts_enabled = True

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    def _get_migration_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._migration_lock is None or self._migration_loop is not loop:
            self._migration_lock = asyncio.Lock()
            self._migration_loop = loop
        return self._migration_lock

    def _get_view_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._view_lock is None or self._view_loop is not loop:
            self._view_lock = asyncio.Lock()
            self._view_loop = loop
        return self._view_lock

    async def _get_conn(self) -> aiosqlite.Connection:
        loop = asyncio.get_running_loop()
        async with self._get_lock():
            if self._db is not None:
                if self._loop is not loop:
                    if self._loop is not None and not self._loop.is_closed():
                        raise RuntimeError("CoreMemoryStore cannot be shared by active event loops")
                    await self._db.close()
                    self._db = None
                    self._initialized = False
                else:
                    conn = self._db
            if self._db is None:
                if isinstance(self.db_path, Path):
                    self.db_path.parent.mkdir(parents=True, exist_ok=True)
                conn = await aiosqlite.connect(str(self.db_path), timeout=10.0)
                conn.row_factory = aiosqlite.Row
                await conn.execute("PRAGMA journal_mode=WAL;")
                await conn.execute("PRAGMA synchronous=NORMAL;")
                await conn.execute("PRAGMA busy_timeout=5000;")
                await self._create_schema(conn)
                self._db, self._loop, self._initialized = conn, loop, True
        await self._migrate_markdown_once(conn)
        return conn

    async def _create_schema(self, conn: aiosqlite.Connection) -> None:
        await conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS core_blocks (
                name TEXT PRIMARY KEY, content TEXT NOT NULL, max_chars INTEGER NOT NULL,
                updated_at REAL NOT NULL, revision INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS archival_memories (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, content TEXT NOT NULL,
                confidence REAL NOT NULL DEFAULT 0.85, source TEXT NOT NULL,
                created_at REAL NOT NULL, updated_at REAL NOT NULL,
                valid_from REAL NOT NULL, valid_until REAL
            );
            CREATE INDEX IF NOT EXISTS idx_archival_active ON archival_memories(kind, valid_until);
            CREATE TABLE IF NOT EXISTS memory_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS consolidation_cursors (
                session_id TEXT PRIMARY KEY, last_turn_index INTEGER NOT NULL DEFAULT -1,
                updated_at REAL NOT NULL
            );
            """
        )
        try:
            await conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS archival_fts USING fts5(memory_id UNINDEXED, kind UNINDEXED, content, tokenize='porter unicode61')")
        except Exception as exc:
            self._fts_enabled = False
            logger.warning("Archival FTS5 unavailable; using LIKE fallback: %s", exc)
        now = time.time()
        for name, spec in BLOCKS.items():
            await conn.execute(
                "INSERT OR IGNORE INTO core_blocks(name, content, max_chars, updated_at) VALUES (?, ?, ?, ?)",
                (name, spec["default"], spec["max_chars"], now),
            )
        await conn.commit()

    async def _migrate_markdown_once(self, conn: aiosqlite.Connection) -> None:
        async with self._get_migration_lock():
            row = await (await conn.execute("SELECT value FROM memory_meta WHERE key = ?", (MIGRATION_KEY,))).fetchone()
            if row and row["value"] == "complete":
                view_state = await (await conn.execute("SELECT value FROM memory_meta WHERE key='views_sync_state'")).fetchone()
                if (view_state and view_state["value"] == "pending") or not self.user_path.exists() or not self.memory_path.exists():
                    await self._sync_views_from_conn(conn)
                    async with self._get_lock():
                        await conn.execute("INSERT INTO memory_meta(key,value) VALUES('views_sync_state','complete') ON CONFLICT(key) DO UPDATE SET value='complete'")
                        await conn.commit()
                return
            if not row:
                user_text = await asyncio.to_thread(self._read_text, self.user_path)
                facts_text = await asyncio.to_thread(self._read_text, self.memory_path)
                now = time.time()
                imported = self._classify_markdown(user_text, facts_text)
                async with self._get_lock():
                    await conn.execute("BEGIN IMMEDIATE")
                    try:
                        for name, content in imported.items():
                            if content:
                                await conn.execute(
                                    "UPDATE core_blocks SET content = ?, updated_at = ?, revision = revision + 1 WHERE name = ?",
                                    (content, now, name),
                                )
                        for label, text, kind in (("legacy_user_md", user_text, "profile"), ("legacy_memory_md", facts_text, "project_fact")):
                            if text.strip():
                                mem_id = f"legacy_{uuid.uuid4().hex}"
                                await conn.execute(
                                    "INSERT INTO archival_memories(id,kind,content,source,created_at,updated_at,valid_from) VALUES(?,?,?,?,?,?,?)",
                                    (mem_id, kind, f"[{label}]\n{text}", "markdown_migration", now, now, now),
                                )
                                if self._fts_enabled:
                                    await conn.execute("INSERT INTO archival_fts(memory_id,kind,content) VALUES(?,?,?)", (mem_id, kind, text))
                        await conn.execute("INSERT INTO memory_meta(key,value) VALUES(?,?)", (MIGRATION_KEY, "pending_views"))
                        await conn.commit()
                    except Exception:
                        await conn.rollback()
                        raise
            # Retryable after interruption: database import is committed once, view sync may repeat.
            user_text = await asyncio.to_thread(self._read_text, self.user_path)
            facts_text = await asyncio.to_thread(self._read_text, self.memory_path)
            await asyncio.to_thread(self._write_legacy_snapshot, self.user_path, user_text)
            await asyncio.to_thread(self._write_legacy_snapshot, self.memory_path, facts_text)
            await self._sync_views_from_conn(conn)
            async with self._get_lock():
                await conn.execute("INSERT INTO memory_meta(key,value) VALUES('views_sync_state','complete') ON CONFLICT(key) DO UPDATE SET value='complete'")
                await conn.execute("UPDATE memory_meta SET value='complete' WHERE key=?", (MIGRATION_KEY,))
                await conn.commit()

    @staticmethod
    def _read_text(path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""

    @staticmethod
    def _write_legacy_snapshot(path: Path, content: str) -> None:
        if not content or not path.exists():
            return
        snapshot = path.with_name(path.name + ".legacy")
        if not snapshot.exists():
            CoreMemoryStore._atomic_write(snapshot, content)

    @staticmethod
    def _atomic_write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temp.open("w", encoding="utf-8", newline="") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _fit_lines(text: str, cap: int) -> str:
        kept: List[str] = []
        for line in text.splitlines():
            candidate = "\n".join([*kept, line])
            if len(candidate) > cap:
                break
            kept.append(line)
        return "\n".join(kept)

    @classmethod
    def _classify_markdown(cls, user_text: str, memory_text: str) -> Dict[str, str]:
        collected: Dict[str, List[str]] = {name: [] for name in BLOCKS}
        for source, default_block, source_type in ((user_text, "preferences", "user"), (memory_text, "working_notes", "memory")):
            active = default_block
            for raw_line in source.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                low = line.lstrip("# ").lower()
                if line.startswith("#"):
                    if source_type == "user":
                        active = "user_profile" if any(k in low for k in ("profile", "identity")) else "preferences"
                    else:
                        active = "active_projects" if any(k in low for k in ("project", "architecture", "system")) else "working_notes"
                    continue
                if not line.startswith(("- ", "* ")):
                    continue
                if source_type == "user" and any(k in low for k in ("name", "language", "operating system", "primary goals")):
                    active = "user_profile"
                collected[active].append(line)
        result = {}
        for name, lines in collected.items():
            content = "\n".join(lines)
            if content:
                result[name] = cls._fit_lines(content, BLOCKS[name]["max_chars"])
        return result

    async def get_blocks(self) -> Dict[str, Dict[str, Any]]:
        conn = await self._get_conn()
        rows = await (await conn.execute("SELECT name,content,max_chars,updated_at,revision FROM core_blocks")).fetchall()
        return {row["name"]: dict(row) for row in rows}

    async def format_prompt_injection(self) -> str:
        blocks = await self.get_blocks()
        parts = ["<core_memory>"]
        for name in BLOCKS:
            block = blocks[name]
            if block["content"].strip():
                parts.append(f'<block name="{name}">\n{block["content"]}\n</block>')
        parts.append("</core_memory>")
        return "\n".join(parts)

    async def set_block(self, name: str, content: str, expected_revision: Optional[int] = None) -> Dict[str, Any]:
        if name not in BLOCKS:
            raise ValueError(f"Unknown core block: {name}")
        cleaned = (content or "").strip()
        cap = int(BLOCKS[name]["max_chars"])
        if len(cleaned) > cap:
            raise ValueError(f"Block '{name}' exceeds {cap} characters")
        conn = await self._get_conn()
        now = time.time()
        async with self._get_lock():
            if expected_revision is None:
                cur = await conn.execute("UPDATE core_blocks SET content=?,updated_at=?,revision=revision+1 WHERE name=?", (cleaned, now, name))
            else:
                cur = await conn.execute("UPDATE core_blocks SET content=?,updated_at=?,revision=revision+1 WHERE name=? AND revision=?", (cleaned, now, name, expected_revision))
            await conn.commit()
            if (cur.rowcount or 0) != 1:
                return {"updated": False, "block": name, "conflict": expected_revision is not None}
        self._prompt_cache = None
        await self._sync_markdown_views()
        return {"updated": True, "block": name, "chars": len(cleaned), "max_chars": cap}

    async def compare_and_swap_block(self, name: str, expected_content: str, new_content: str) -> Dict[str, Any]:
        blocks = await self.get_blocks()
        current = blocks.get(name)
        if current is None or current["content"] != expected_content:
            return {"updated": False, "block": name, "conflict": True}
        return await self.set_block(name, new_content, expected_revision=int(current["revision"]))

    async def add_fact(self, kind: str, content: str, confidence: float = 0.85, source: str = "chat") -> str:
        if kind not in {"profile", "preference", "project_fact", "habit"}:
            raise ValueError(f"Unknown archival fact kind: {kind}")
        clean = (content or "").strip()
        if not clean:
            raise ValueError("Archival memory content cannot be empty")
        if not 0.0 <= float(confidence) <= 1.0:
            raise ValueError("confidence must be between 0 and 1")
        conn = await self._get_conn()
        mem_id, now = f"mem_{uuid.uuid4().hex}", time.time()
        async with self._get_lock():
            await conn.execute("BEGIN IMMEDIATE")
            try:
                existing = await (await conn.execute(
                    "SELECT id FROM archival_memories WHERE kind=? AND content=? AND valid_until IS NULL ORDER BY created_at LIMIT 1",
                    (kind, clean),
                )).fetchone()
                if existing:
                    await conn.rollback()
                    return str(existing["id"])
                await conn.execute("INSERT INTO archival_memories(id,kind,content,confidence,source,created_at,updated_at,valid_from) VALUES(?,?,?,?,?,?,?,?)", (mem_id, kind, clean, confidence, source, now, now, now))
                if self._fts_enabled:
                    await conn.execute("INSERT INTO archival_fts(memory_id,kind,content) VALUES(?,?,?)", (mem_id, kind, clean))
                await conn.commit()
            except Exception:
                await conn.rollback()
                raise
        return mem_id

    async def update_fact(self, memory_id: str, content: str, confidence: Optional[float] = None) -> bool:
        clean = (content or "").strip()
        if not clean:
            raise ValueError("Archival memory content cannot be empty")
        conn, now = await self._get_conn(), time.time()
        async with self._get_lock():
            await conn.execute("BEGIN IMMEDIATE")
            try:
                if confidence is None:
                    cur = await conn.execute("UPDATE archival_memories SET content=?,updated_at=? WHERE id=? AND valid_until IS NULL", (clean, now, memory_id))
                else:
                    cur = await conn.execute("UPDATE archival_memories SET content=?,confidence=?,updated_at=? WHERE id=? AND valid_until IS NULL", (clean, confidence, now, memory_id))
                if not cur.rowcount:
                    await conn.rollback()
                    return False
                row = await (await conn.execute("SELECT kind FROM archival_memories WHERE id=?", (memory_id,))).fetchone()
                if self._fts_enabled:
                    await conn.execute("DELETE FROM archival_fts WHERE memory_id=?", (memory_id,))
                    await conn.execute("INSERT INTO archival_fts(memory_id,kind,content) VALUES(?,?,?)", (memory_id, row["kind"], clean))
                await conn.commit()
                return True
            except Exception:
                await conn.rollback()
                raise

    async def supersede_fact(self, old_id: str, kind: str, content: str, confidence: float = 0.9, source: str = "sleep_consolidator") -> Optional[str]:
        if kind not in {"profile", "preference", "project_fact", "habit"} or not content.strip():
            raise ValueError("Invalid replacement archival fact")
        conn, now, new_id = await self._get_conn(), time.time(), f"mem_{uuid.uuid4().hex}"
        async with self._get_lock():
            await conn.execute("BEGIN IMMEDIATE")
            try:
                cur = await conn.execute("UPDATE archival_memories SET valid_until=?,updated_at=? WHERE id=? AND valid_until IS NULL", (now, now, old_id))
                if not cur.rowcount:
                    await conn.rollback()
                    return None
                if self._fts_enabled:
                    await conn.execute("DELETE FROM archival_fts WHERE memory_id=?", (old_id,))
                await conn.execute("INSERT INTO archival_memories(id,kind,content,confidence,source,created_at,updated_at,valid_from) VALUES(?,?,?,?,?,?,?,?)", (new_id, kind, content.strip(), confidence, source, now, now, now))
                if self._fts_enabled:
                    await conn.execute("INSERT INTO archival_fts(memory_id,kind,content) VALUES(?,?,?)", (new_id, kind, content.strip()))
                await conn.commit()
            except Exception:
                await conn.rollback()
                raise
        return new_id

    async def delete_fact(self, memory_id: str) -> bool:
        """Permanently delete one archival fact by its exact ID and its FTS row."""
        conn = await self._get_conn()
        async with self._get_lock():
            await conn.execute("BEGIN IMMEDIATE")
            try:
                await conn.execute("DELETE FROM archival_fts WHERE memory_id=?", (memory_id,))
                cur = await conn.execute("DELETE FROM archival_memories WHERE id=?", (memory_id,))
                await conn.commit()
                return bool(cur.rowcount)
            except Exception:
                await conn.rollback()
                raise

    async def get_active_facts(self, kind: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        conn = await self._get_conn()
        safe_limit = max(1, min(int(limit), 500))
        if kind:
            rows = await (await conn.execute("SELECT id,kind,content,confidence,source,valid_from,updated_at FROM archival_memories WHERE valid_until IS NULL AND kind=? ORDER BY updated_at DESC LIMIT ?", (kind, safe_limit))).fetchall()
        else:
            rows = await (await conn.execute("SELECT id,kind,content,confidence,source,valid_from,updated_at FROM archival_memories WHERE valid_until IS NULL ORDER BY updated_at DESC LIMIT ?", (safe_limit,))).fetchall()
        return [dict(row) for row in rows]

    async def search_facts_fts(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        tokens = ["".join(ch for ch in part if ch.isalnum() or ch == "_") for part in query.split()]
        tokens = [t for t in tokens if len(t) > 1 and t.lower() not in {"and", "or", "not", "near"}][:12]
        if not tokens:
            return []
        conn = await self._get_conn()
        try:
            if not self._fts_enabled:
                clauses = " OR ".join("m.content LIKE ?" for _ in tokens)
                rows = await (await conn.execute(f"SELECT m.id,m.kind,m.content,m.confidence,m.updated_at,0.0 AS rank FROM archival_memories m WHERE m.valid_until IS NULL AND ({clauses}) ORDER BY m.updated_at DESC LIMIT ?", [*(f"%{token}%" for token in tokens), max(1, min(int(limit), 100))])).fetchall()
                return [dict(row) for row in rows]
            expr = " OR ".join(f'"{token}"*' for token in tokens)
            rows = await (await conn.execute("SELECT m.id,m.kind,m.content,m.confidence,m.updated_at,bm25(archival_fts) AS rank FROM archival_fts JOIN archival_memories m ON m.id=archival_fts.memory_id WHERE archival_fts MATCH ? AND m.valid_until IS NULL ORDER BY rank ASC LIMIT ?", (expr, max(1, min(int(limit), 100))))).fetchall()
            return [dict(row) for row in rows]
        except sqlite3.Error:
            logger.exception("Archival FTS search failed")
            return []

    async def get_cursor(self, session_id: str) -> int:
        conn = await self._get_conn()
        row = await (await conn.execute("SELECT last_turn_index FROM consolidation_cursors WHERE session_id=?", (session_id,))).fetchone()
        return int(row[0]) if row else -1

    async def set_cursor(self, session_id: str, turn_index: int) -> None:
        conn = await self._get_conn()
        async with self._get_lock():
            await conn.execute("INSERT INTO consolidation_cursors(session_id,last_turn_index,updated_at) VALUES(?,?,?) ON CONFLICT(session_id) DO UPDATE SET last_turn_index=MAX(last_turn_index,excluded.last_turn_index),updated_at=excluded.updated_at", (session_id, int(turn_index), time.time()))
            await conn.commit()

    async def _sync_markdown_views(self) -> None:
        conn = await self._get_conn()
        async with self._get_view_lock():
            async with self._get_lock():
                await conn.execute("INSERT INTO memory_meta(key,value) VALUES('views_sync_state','pending') ON CONFLICT(key) DO UPDATE SET value='pending'")
                await conn.commit()
            await self._sync_views_from_conn(conn)
            async with self._get_lock():
                await conn.execute("INSERT INTO memory_meta(key,value) VALUES('views_sync_state','complete') ON CONFLICT(key) DO UPDATE SET value='complete'")
                await conn.commit()

    async def _sync_views_from_conn(self, conn: aiosqlite.Connection) -> None:
        rows = await (await conn.execute("SELECT name,content,max_chars,updated_at,revision FROM core_blocks")).fetchall()
        blocks = {row["name"]: dict(row) for row in rows}
        user_text = "# User Profile & Preferences (Core Memory)\n\n## User Profile\n" + blocks["user_profile"]["content"] + "\n\n## Preferences\n" + blocks["preferences"]["content"] + "\n"
        memory_text = "# Projects & Working Notes (Core Memory)\n\n## Active Projects\n" + blocks["active_projects"]["content"] + "\n\n## Working Notes\n" + blocks["working_notes"]["content"] + "\n"
        await asyncio.to_thread(self._atomic_write, self.user_path, user_text)
        await asyncio.to_thread(self._atomic_write, self.memory_path, memory_text)

    async def close(self) -> None:
        async with self._get_lock():
            if self._db is not None:
                await self._db.close()
                self._db = None
                self._loop = None
                self._initialized = False

