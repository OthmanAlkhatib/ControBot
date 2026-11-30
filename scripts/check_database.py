from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Check a ControBot SQLite database")
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    with sqlite3.connect(f"file:{args.database.as_posix()}?mode=ro", uri=True) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        version = conn.execute(
            "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
        ).fetchone()[0]
    print(f"integrity={integrity}")
    print(f"schema_version={version}")
    raise SystemExit(0 if integrity == "ok" and version >= 1 else 1)


if __name__ == "__main__":
    main()
