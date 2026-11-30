from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

from .defaults import DEFAULT_SETTINGS, DEFAULT_TEMPLATES
from .time_utils import to_utc_iso, utc_now


class Database:
    def __init__(self, path: Path, migrations_dir: Path | None = None) -> None:
        self.path = path
        self.migrations_dir = migrations_dir or Path(__file__).resolve().parents[2] / "migrations"
        self.connection: aiosqlite.Connection | None = None
        self._transaction_lock = asyncio.Lock()

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = await aiosqlite.connect(self.path)
        self.connection.row_factory = aiosqlite.Row
        await self.connection.execute("PRAGMA foreign_keys = ON")
        await self.connection.execute("PRAGMA journal_mode = WAL")
        await self.connection.execute("PRAGMA synchronous = NORMAL")
        await self.connection.execute("PRAGMA busy_timeout = 5000")
        await self.connection.commit()

    async def close(self) -> None:
        if self.connection is not None:
            await self.connection.close()
            self.connection = None

    def _conn(self) -> aiosqlite.Connection:
        if self.connection is None:
            raise RuntimeError("Database is not connected")
        return self.connection

    async def migrate(self) -> None:
        conn = self._conn()
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at_utc TEXT NOT NULL)"
        )
        rows = await self.fetchall("SELECT version FROM schema_migrations")
        applied = {int(row["version"]) for row in rows}
        for path in sorted(self.migrations_dir.glob("*.sql")):
            version = int(path.stem.split("_", 1)[0])
            if version in applied:
                continue
            await conn.executescript(path.read_text(encoding="utf-8"))
            await conn.execute(
                "INSERT INTO schema_migrations(version, applied_at_utc) VALUES (?, ?)",
                (version, to_utc_iso(utc_now())),
            )
            await conn.commit()
        await self.seed_defaults()

    async def seed_defaults(self) -> None:
        now = to_utc_iso(utc_now())
        async with self.transaction() as conn:
            for key, value in DEFAULT_SETTINGS.items():
                await conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value, updated_at_utc) VALUES (?, ?, ?)",
                    (key, value, now),
                )
            for key, template in DEFAULT_TEMPLATES.items():
                await conn.execute(
                    """INSERT INTO text_templates
                       (key, category, value, default_value, allowed_variables_json, updated_at_utc)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(key) DO UPDATE SET
                       value=CASE
                           WHEN text_templates.value=text_templates.default_value THEN excluded.value
                           ELSE text_templates.value
                       END,
                       category=excluded.category,
                       default_value=excluded.default_value,
                       allowed_variables_json=excluded.allowed_variables_json""",
                    (
                        key,
                        template.category,
                        template.value,
                        template.value,
                        template.variables_json,
                        now,
                    ),
                )

    async def execute(self, query: str, parameters: Iterable[object] = ()) -> aiosqlite.Cursor:
        cursor = await self._conn().execute(query, tuple(parameters))
        await self._conn().commit()
        return cursor

    async def fetchone(self, query: str, parameters: Iterable[object] = ()) -> aiosqlite.Row | None:
        cursor = await self._conn().execute(query, tuple(parameters))
        return await cursor.fetchone()

    async def fetchall(self, query: str, parameters: Iterable[object] = ()) -> list[aiosqlite.Row]:
        cursor = await self._conn().execute(query, tuple(parameters))
        return list(await cursor.fetchall())

    @asynccontextmanager
    async def transaction(self, immediate: bool = True) -> AsyncIterator[aiosqlite.Connection]:
        async with self._transaction_lock:
            conn = self._conn()
            await conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            try:
                yield conn
            except Exception:
                await conn.rollback()
                raise
            else:
                await conn.commit()

    async def integrity_check(self) -> bool:
        row = await self.fetchone("PRAGMA integrity_check")
        return bool(row and row[0] == "ok")
