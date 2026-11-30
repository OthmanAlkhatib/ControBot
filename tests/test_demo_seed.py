from __future__ import annotations

import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from scripts.seed_demo_database import (
    DEMO_MEMBER_TELEGRAM_ID,
    initialize_schema,
    seed_database,
)


@pytest.mark.asyncio
async def test_demo_database_contains_rich_safe_scenarios(tmp_path):
    path = tmp_path / "controbot-demo.db"
    await initialize_schema(path)
    summary = seed_database(path, [], [], 100, ZoneInfo("Europe/Berlin"))

    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        friend = conn.execute(
            "SELECT id FROM members WHERE telegram_id=? AND status='active'",
            (DEMO_MEMBER_TELEGRAM_ID,),
        ).fetchone()
        upcoming = conn.execute(
            "SELECT id FROM meetings WHERE starts_at_utc>? ORDER BY starts_at_utc LIMIT 1",
            (summary["upcoming_start"],),
        ).fetchone()
        if upcoming is None:
            upcoming = conn.execute(
                "SELECT id FROM meetings WHERE id=?", (summary["upcoming_meeting_id"],)
            ).fetchone()
        friend_excuse = conn.execute(
            """SELECT excuse_type, withdrawn_at_utc FROM excuses
               WHERE meeting_id=? AND member_id=?""",
            (upcoming["id"], friend["id"]),
        ).fetchone()
        statuses = {row[0] for row in conn.execute("SELECT DISTINCT status FROM attendance")}
        pending_notifications = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE status IN ('pending', 'sending')"
        ).fetchone()[0]
        pending_emergencies = conn.execute(
            "SELECT COUNT(*) FROM excuses WHERE emergency_status='pending'"
        ).fetchone()[0]
        stored_withdrawals = conn.execute("SELECT COUNT(*) FROM withdrawal_requests").fetchone()[0]
        withdrawn_excuses = conn.execute(
            "SELECT COUNT(*) FROM excuses WHERE withdrawn_at_utc IS NOT NULL"
        ).fetchone()[0]
        friend_fines = conn.execute(
            """SELECT COUNT(*) FROM fines f JOIN members m ON m.id=f.member_id
               WHERE m.telegram_id=?""",
            (DEMO_MEMBER_TELEGRAM_ID,),
        ).fetchone()[0]
        member_names = [row[0] for row in conn.execute("SELECT display_name FROM members")]
        meeting_titles = [row[0] for row in conn.execute("SELECT title FROM meetings")]
        membership_periods = conn.execute("SELECT COUNT(*) FROM membership_periods").fetchone()[0]
        online_requests = conn.execute(
            "SELECT COUNT(*) FROM online_attendance_requests"
        ).fetchone()[0]
        online_exemptions = conn.execute(
            "SELECT COUNT(*) FROM online_access_exemptions WHERE active=1"
        ).fetchone()[0]
        active_join_links = conn.execute(
            "SELECT COUNT(*) FROM join_links WHERE active=1"
        ).fetchone()[0]

    assert summary["integrity"] == "ok"
    assert int(summary["meetings"]) == 20
    assert statuses == {
        "present",
        "excused_illness",
        "excused_travel",
        "excused_other",
        "absent_unexcused",
        "late_reported_no_show",
        "late_unreported_arrived",
        "frozen",
    }
    assert (friend_excuse["excuse_type"], friend_excuse["withdrawn_at_utc"]) == (
        "travel",
        None,
    )
    assert friend_fines >= 2
    assert pending_emergencies >= 1
    assert stored_withdrawals == 0
    assert withdrawn_excuses == 0
    assert pending_notifications == 0
    assert membership_periods >= int(summary["members"])
    assert online_requests >= 1
    assert online_exemptions >= 1
    assert active_join_links >= 2
    assert all("تجرب" not in name and "—" not in name for name in member_names)
    meeting_dates = [
        datetime.strptime(title, "مجلس الأحد (%d.%m.%Y)").date() for title in meeting_titles
    ]
    assert all(meeting_date.weekday() == 6 for meeting_date in meeting_dates)
