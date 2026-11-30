# ruff: noqa: E402, I001
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from controbot.backup import BackupService
from controbot.database import Database


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Back up and migrate a ControBot SQLite database without starting Telegram."
    )
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--backup", type=Path)
    return parser.parse_args()


async def migrate(database_path: Path, backup_path: Path | None) -> None:
    database_path = database_path.resolve()
    existed = database_path.is_file()
    if existed and backup_path is None:
        stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
        backup_path = database_path.parent / "backups" / f"{database_path.stem}-{stamp}.db"

    database = Database(database_path)
    await database.connect()
    try:
        if existed and backup_path is not None:
            backup_path = backup_path.resolve()
            await BackupService(database).export(backup_path)
            print(f"backup={backup_path}")
        await database.migrate()
        if not await database.integrity_check():
            raise RuntimeError("database integrity check failed after migration")
        row = await database.fetchone("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")
        print(f"database={database_path}")
        print(f"schema_version={int(row[0])}")
        print("integrity=ok")
    finally:
        await database.close()


def main() -> None:
    args = parse_args()
    asyncio.run(migrate(args.database, args.backup))


if __name__ == "__main__":
    main()
