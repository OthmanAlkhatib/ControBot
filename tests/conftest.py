from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio

from controbot.business import BusinessService
from controbot.database import Database
from controbot.time_utils import to_utc_iso, utc_now

SUPER_ADMIN_ID = 100


@pytest_asyncio.fixture
async def db(tmp_path: Path):
    database = Database(tmp_path / "test.db")
    await database.connect()
    await database.migrate()
    yield database
    await database.close()


@pytest_asyncio.fixture
async def service(db: Database):
    result = BusinessService(db, ZoneInfo("Europe/Berlin"), SUPER_ADMIN_ID)
    await result.bootstrap()
    return result


@pytest.fixture
def berlin() -> ZoneInfo:
    return ZoneInfo("Europe/Berlin")


@pytest.fixture
def future_start() -> datetime:
    return utc_now() + timedelta(days=3)


async def insert_meeting(
    db: Database,
    *,
    title: str,
    start: datetime,
    finalized: bool = False,
    lateness: bool = False,
    grace: int = 10,
) -> int:
    now = to_utc_iso(utc_now())
    cursor = await db.execute(
        """INSERT INTO meetings
           (title, starts_at_utc, timezone_name, status, lateness_enabled,
            lateness_grace_minutes, created_at_utc, updated_at_utc, finalized_at_utc)
           VALUES (?, ?, 'Europe/Berlin', ?, ?, ?, ?, ?, ?)""",
        (
            title,
            to_utc_iso(start),
            "finalized" if finalized else "open",
            int(lateness),
            grace,
            now,
            now,
            now if finalized else None,
        ),
    )
    return int(cursor.lastrowid)


async def insert_attendance(
    db: Database, meeting_id: int, member_id: int, status: str, a: int, b: int
) -> None:
    now = to_utc_iso(utc_now())
    await db.execute(
        """INSERT INTO attendance
           (meeting_id, member_id, status, physically_arrived, absence_count_a,
            absence_count_b, finalized_at_utc, updated_at_utc)
           VALUES (?, ?, ?, 0, ?, ?, ?, ?)""",
        (meeting_id, member_id, status, a, b, now, now),
    )
