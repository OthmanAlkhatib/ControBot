from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

from .database import Database


class BackupError(RuntimeError):
    pass


class BackupService:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._restore_lock = asyncio.Lock()

    async def export(self, destination: Path) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(self._backup_sync, self.db.path, destination)
        await asyncio.to_thread(self._validate_sync, destination)
        return destination

    async def validate_restore(self, source: Path) -> int:
        return await asyncio.to_thread(self._validate_sync, source)

    async def restore(self, source: Path, rescue_path: Path) -> None:
        async with self._restore_lock:
            await self.validate_restore(source)
            await self.export(rescue_path)
            await self.db.close()
            try:
                await asyncio.to_thread(self._backup_sync, source, self.db.path)
                await self.db.connect()
                await self.db.migrate()
                if not await self.db.integrity_check():
                    raise BackupError("integrity check failed after restore")
            except Exception:
                if self.db.connection is not None:
                    await self.db.close()
                await asyncio.to_thread(self._backup_sync, rescue_path, self.db.path)
                await self.db.connect()
                await self.db.migrate()
                raise

    @staticmethod
    def _backup_sync(source: Path, destination: Path) -> None:
        with sqlite3.connect(source) as src, sqlite3.connect(destination) as dst:
            src.backup(dst)

    @staticmethod
    def _validate_sync(path: Path) -> int:
        if not path.is_file():
            raise BackupError("backup file does not exist")
        try:
            with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as conn:
                integrity = conn.execute("PRAGMA integrity_check").fetchone()
                if not integrity or integrity[0] != "ok":
                    raise BackupError("SQLite integrity check failed")
                table = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
                ).fetchone()
                if not table:
                    raise BackupError("not a ControBot database")
                version = conn.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
                ).fetchone()[0]
                if version < 1:
                    raise BackupError("unsupported schema version")
                return int(version)
        except sqlite3.DatabaseError as exc:
            raise BackupError("invalid SQLite database") from exc
