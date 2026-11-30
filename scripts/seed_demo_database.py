# ruff: noqa: E402, I001
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
DEMO_MEMBER_TELEGRAM_ID = 673_152_931
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from controbot.database import Database  # noqa: E402


SCENARIO_MEMBERS = [
    "لينا أحمد",
    "سامر محمود",
    "نور خالد",
    "يزن العلي",
    "مريم حسن",
    "كريم عثمان",
    "سارة إبراهيم",
    "تيم محمد",
    "ريم سليمان",
    "آدم يوسف",
    "هبة مصطفى",
    "عمر حمزة",
    "ليان ناصر",
    "رامي خليل",
    "جود أحمد",
    "باسل طارق",
    "رنا محمود",
    "كنان سامر",
    "ديمة علي",
    "وائل حسن",
    "لمى إبراهيم",
    "سليم يوسف",
    "يارا خالد",
    "مازن مصطفى",
    "نادين حمزة",
    "فراس ناصر",
]

PAST_MEETING_COUNT = 18

STATUS_COUNTS = {
    "present": (0, 0, 1),
    "excused_illness": (0, 0, 0),
    "excused_travel": (0, 0, 0),
    "excused_other": (1, 0, 0),
    "absent_unexcused": (1, 1, 0),
    "late_reported_no_show": (1, 0, 0),
    "late_unreported_arrived": (1, 0, 1),
    "frozen": (0, 0, 0),
}


def iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def local_at(day: date, hour: int, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time(hour=hour), tzinfo=zone)


async def initialize_schema(path: Path) -> None:
    database = Database(path)
    await database.connect()
    await database.migrate()
    await database.close()


def read_source_people(source: Path) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    if not source.exists():
        return [], []
    uri = f"file:{source.resolve().as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        conn.row_factory = sqlite3.Row
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "members" not in tables or "admins" not in tables:
            return [], []
        members = list(conn.execute("SELECT * FROM members WHERE status='active' ORDER BY id"))
        admins = list(conn.execute("SELECT * FROM admins WHERE active=1 ORDER BY telegram_id"))
        return members, admins


def insert_member(
    conn: sqlite3.Connection,
    telegram_id: int,
    display_name: str,
    added_at: datetime,
    creator_id: int,
    *,
    status: str = "active",
    removed_at: datetime | None = None,
    delivery_blocked: int = 0,
) -> int:
    cursor = conn.execute(
        """INSERT INTO members
           (telegram_id, display_name, status, added_at_utc, removed_at_utc,
            delivery_blocked, last_delivery_error, created_by_telegram_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            telegram_id,
            display_name,
            status,
            iso(added_at),
            iso(removed_at) if removed_at else None,
            delivery_blocked,
            "Forbidden: bot was blocked by the user" if delivery_blocked else None,
            creator_id,
        ),
    )
    member_id = int(cursor.lastrowid)
    conn.execute(
        """INSERT INTO membership_periods
           (member_id, starts_at_utc, ends_at_utc, source, created_by_telegram_id)
           VALUES (?, ?, ?, 'admin', ?)""",
        (member_id, iso(added_at), iso(removed_at) if removed_at else None, creator_id),
    )
    return member_id


def insert_meeting(
    conn: sqlite3.Connection,
    title: str,
    starts_at: datetime,
    now: datetime,
    *,
    status: str,
    admin_id: int,
    lateness_enabled: int = 1,
    content: str | None = None,
) -> int:
    finalized_at = starts_at + timedelta(hours=3) if status == "finalized" else None
    cursor = conn.execute(
        """INSERT INTO meetings
           (title, content, starts_at_utc, timezone_name, status, lateness_enabled,
            lateness_grace_minutes, created_at_utc, updated_at_utc,
            finalized_at_utc, finalized_by_telegram_id)
           VALUES (?, ?, ?, 'Europe/Berlin', ?, ?, 10, ?, ?, ?, ?)""",
        (
            title,
            content or f"مناقشة محاور {title}",
            iso(starts_at),
            status,
            lateness_enabled,
            iso(min(now - timedelta(days=150), starts_at - timedelta(days=10))),
            iso(finalized_at or now),
            iso(finalized_at) if finalized_at else None,
            admin_id if finalized_at else None,
        ),
    )
    return int(cursor.lastrowid)


def status_for(member_index: int, meeting_index: int, total_meetings: int) -> str:
    last_four = meeting_index >= total_meetings - 4
    if member_index == 13 and last_four:
        return "absent_unexcused" if meeting_index != total_meetings - 2 else "present"
    if member_index == 14 and last_four:
        return "excused_other" if meeting_index != total_meetings - 3 else "present"
    if member_index == 15 and last_four:
        return (
            "excused_other"
            if meeting_index in {total_meetings - 4, total_meetings - 2}
            else "present"
        )
    if member_index == 16 and last_four:
        return "absent_unexcused" if meeting_index == total_meetings - 2 else "present"
    if member_index == 22 and meeting_index % 4 == 0:
        return "late_reported_no_show"
    if member_index == 23 and meeting_index % 4 == 1:
        return "late_unreported_arrived"
    cycle = [
        "present",
        "present",
        "present",
        "excused_illness",
        "present",
        "excused_travel",
        "present",
        "excused_other",
        "present",
        "absent_unexcused",
        "present",
        "late_reported_no_show",
        "late_unreported_arrived",
        "frozen",
    ]
    return cycle[(member_index * 3 + meeting_index) % len(cycle)]


def insert_excuse(
    conn: sqlite3.Connection,
    meeting_id: int,
    member_id: int,
    excuse_type: str,
    submitted_at: datetime,
    *,
    is_late: int = 0,
    emergency_claimed: int = 0,
    emergency_status: str = "not_required",
    admin_id: int,
    reason_text: str | None = None,
) -> int:
    decided = (
        submitted_at + timedelta(minutes=20)
        if emergency_status in {"approved", "rejected"}
        else None
    )
    cursor = conn.execute(
        """INSERT INTO excuses
           (meeting_id, member_id, excuse_type, submitted_at_utc, is_late,
            emergency_claimed, emergency_status, decided_at_utc,
            decided_by_telegram_id, withdrawn_at_utc, reason_text)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)""",
        (
            meeting_id,
            member_id,
            excuse_type,
            iso(submitted_at),
            is_late,
            emergency_claimed,
            emergency_status,
            iso(decided) if decided else None,
            admin_id if decided else None,
            reason_text or ("ظرف خاص" if excuse_type == "other" else None),
        ),
    )
    return int(cursor.lastrowid)


def insert_fine(
    conn: sqlite3.Connection,
    meeting_id: int,
    member_id: int,
    reason: str,
    amount: int,
    status: str,
    created_at: datetime,
    admin_id: int,
    *,
    waived_reason: str | None = None,
) -> int:
    cursor = conn.execute(
        """INSERT OR IGNORE INTO fines
           (meeting_id, member_id, reason, amount_cents, original_amount_cents, status,
            created_at_utc, updated_at_utc, waived_reason)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            meeting_id,
            member_id,
            reason,
            amount,
            amount,
            status,
            iso(created_at),
            iso(created_at),
            waived_reason,
        ),
    )
    if cursor.rowcount == 0:
        row = conn.execute(
            "SELECT id FROM fines WHERE meeting_id=? AND member_id=? AND reason=?",
            (meeting_id, member_id, reason),
        ).fetchone()
        return int(row[0])
    fine_id = int(cursor.lastrowid)
    if status == "paid":
        conn.execute(
            """INSERT INTO fine_payments
               (fine_id, amount_cents, paid_at_utc, recorded_by_telegram_id, note)
               VALUES (?, ?, ?, ?, ?)""",
            (fine_id, amount, iso(created_at + timedelta(days=4)), admin_id, "دفعة تجريبية كاملة"),
        )
    return fine_id


def seed_database(
    output: Path,
    source_members: list[sqlite3.Row],
    source_admins: list[sqlite3.Row],
    super_admin_id: int,
    zone: ZoneInfo,
) -> dict[str, int | str]:
    now = datetime.now(UTC)
    local_now = now.astimezone(zone)
    history_origin = now - timedelta(days=165)

    with sqlite3.connect(output) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")

        conn.execute(
            """INSERT OR REPLACE INTO admins
               (telegram_id, display_name, role, active, added_at_utc, can_attendance, can_finance)
               VALUES (?, ?, 'super_admin', 1, ?, 1, 1)""",
            (super_admin_id, "الأدمن الرئيسي", iso(history_origin)),
        )
        for admin in source_admins:
            if int(admin["telegram_id"]) == super_admin_id:
                conn.execute(
                    "UPDATE admins SET display_name=? WHERE telegram_id=?",
                    (admin["display_name"], super_admin_id),
                )
            else:
                admin_columns = set(admin.keys())
                conn.execute(
                    """INSERT OR IGNORE INTO admins
                       (telegram_id, display_name, role, active, added_at_utc,
                        can_attendance, can_finance)
                       VALUES (?, ?, ?, 1, ?, ?, ?)""",
                    (
                        admin["telegram_id"],
                        admin["display_name"],
                        admin["role"],
                        iso(history_origin),
                        int(admin["can_attendance"]) if "can_attendance" in admin_columns else 1,
                        int(admin["can_finance"]) if "can_finance" in admin_columns else 0,
                    ),
                )
        conn.execute(
            """INSERT INTO admins
               (telegram_id, display_name, role, active, added_at_utc, can_attendance, can_finance)
               VALUES (?, ?, 'admin', 1, ?, 1, 1)""",
            (8_100_000_001, "محمود الحسن", iso(history_origin)),
        )
        conn.execute(
            """INSERT INTO admins
               (telegram_id, display_name, role, active, added_at_utc, removed_at_utc)
               VALUES (?, ?, 'admin', 0, ?, ?)""",
            (8_100_000_002, "خالد منصور", iso(history_origin), iso(now - timedelta(days=35))),
        )

        member_ids: list[int] = []
        real_member_ids: list[int] = []
        demo_friend_member_id: int | None = None
        seen_telegram_ids: set[int] = set()
        for source_member in source_members:
            telegram_id = int(source_member["telegram_id"])
            if telegram_id in seen_telegram_ids:
                continue
            display_name = str(source_member["display_name"]).replace("(تجربة)", "").strip()
            member_id = insert_member(
                conn,
                telegram_id,
                display_name,
                history_origin,
                super_admin_id,
            )
            seen_telegram_ids.add(telegram_id)
            member_ids.append(member_id)
            real_member_ids.append(member_id)
            if telegram_id == DEMO_MEMBER_TELEGRAM_ID:
                demo_friend_member_id = member_id

        if demo_friend_member_id is None:
            demo_friend_member_id = insert_member(
                conn,
                DEMO_MEMBER_TELEGRAM_ID,
                "ناصر الحسن",
                history_origin,
                super_admin_id,
            )
            seen_telegram_ids.add(DEMO_MEMBER_TELEGRAM_ID)
            member_ids.append(demo_friend_member_id)
            real_member_ids.append(demo_friend_member_id)

        synthetic_member_ids: list[int] = []
        for index, name in enumerate(SCENARIO_MEMBERS, start=1):
            added_at = now - timedelta(days=10) if index == 25 else history_origin
            member_id = insert_member(
                conn,
                8_200_000_000 + index,
                name,
                added_at,
                super_admin_id,
                delivery_blocked=1 if index == 26 else 0,
            )
            member_ids.append(member_id)
            synthetic_member_ids.append(member_id)

        for offset, name in enumerate(("طارق منصور", "رُبى خليل"), start=1):
            removed_at = now - timedelta(days=20 + offset * 20)
            member_ids.append(
                insert_member(
                    conn,
                    8_300_000_000 + offset,
                    name,
                    history_origin,
                    super_admin_id,
                    status="removed",
                    removed_at=removed_at,
                )
            )

        for supervisor in conn.execute(
            "SELECT telegram_id, display_name FROM admins WHERE role='admin' AND active=1"
        ).fetchall():
            existing_member = conn.execute(
                "SELECT id FROM members WHERE telegram_id=?",
                (supervisor["telegram_id"],),
            ).fetchone()
            if not existing_member:
                member_ids.append(
                    insert_member(
                        conn,
                        int(supervisor["telegram_id"]),
                        str(supervisor["display_name"]),
                        history_origin,
                        super_admin_id,
                    )
                )

        for member_id in member_ids:
            telegram_id = int(
                conn.execute("SELECT telegram_id FROM members WHERE id=?", (member_id,)).fetchone()[
                    0
                ]
            )
            conn.execute(
                """INSERT INTO notifications
                   (idempotency_key, recipient_telegram_id, notification_type,
                    payload_json, status, attempts, available_at_utc,
                    sent_at_utc, created_at_utc)
                   VALUES (?, ?, 'member_added', ?, 'sent', 1, ?, ?, ?)""",
                (
                    f"member-added:{member_id}",
                    telegram_id,
                    json.dumps({"text": "إشعار تجريبي محفوظ فقط"}, ensure_ascii=False),
                    iso(history_origin),
                    iso(history_origin),
                    iso(history_origin),
                ),
            )

        conn.execute(
            "UPDATE settings SET value='true', updated_at_utc=?, updated_by_telegram_id=? WHERE key='emergency_approval_required'",
            (iso(now), super_admin_id),
        )
        conn.execute(
            "UPDATE settings SET value='true', updated_at_utc=?, updated_by_telegram_id=? WHERE key='lateness_enabled'",
            (iso(now), super_admin_id),
        )

        days_since_sunday = (local_now.weekday() - 6) % 7 or 7
        open_day = local_now.date() - timedelta(days=days_since_sunday)
        days_until_sunday = (6 - local_now.weekday()) % 7
        upcoming_day = local_now.date() + timedelta(days=days_until_sunday)
        upcoming_candidate = local_at(upcoming_day, 18, zone)
        if upcoming_candidate <= local_now:
            upcoming_day += timedelta(days=7)

        past_meeting_ids: list[int] = []
        past_starts: list[datetime] = []
        first_day = open_day - timedelta(days=PAST_MEETING_COUNT * 7)
        for index in range(PAST_MEETING_COUNT):
            starts_at = local_at(first_day + timedelta(days=index * 7), 18, zone)
            title = f"مجلس الأحد ({starts_at:%d.%m.%Y})"
            past_starts.append(starts_at)
            past_meeting_ids.append(
                insert_meeting(
                    conn,
                    title,
                    starts_at,
                    now,
                    status="finalized",
                    admin_id=super_admin_id,
                    lateness_enabled=index % 3 != 0,
                )
            )

        all_member_rows = list(
            conn.execute("SELECT id, added_at_utc, removed_at_utc FROM members ORDER BY id")
        )
        for meeting_index, (meeting_id, starts_at) in enumerate(
            zip(past_meeting_ids, past_starts, strict=True)
        ):
            finalized_at = starts_at + timedelta(hours=3)
            for member_index, member in enumerate(all_member_rows):
                added_at = datetime.fromisoformat(member["added_at_utc"])
                removed_at = (
                    datetime.fromisoformat(member["removed_at_utc"])
                    if member["removed_at_utc"]
                    else None
                )
                if added_at > starts_at.astimezone(UTC) or (
                    removed_at and removed_at <= starts_at.astimezone(UTC)
                ):
                    continue
                status = status_for(member_index, meeting_index, len(past_meeting_ids))
                count_a, count_b, physically_arrived = STATUS_COUNTS[status]
                conn.execute(
                    """INSERT INTO attendance
                       (meeting_id, member_id, status, physically_arrived,
                        absence_count_a, absence_count_b, finalized_at_utc, updated_at_utc)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        meeting_id,
                        member["id"],
                        status,
                        physically_arrived,
                        count_a,
                        count_b,
                        iso(finalized_at),
                        iso(finalized_at),
                    ),
                )
                if status.startswith("excused_"):
                    excuse_type = status.removeprefix("excused_")
                    late = int((member_index + meeting_index) % 4 == 0)
                    insert_excuse(
                        conn,
                        meeting_id,
                        int(member["id"]),
                        excuse_type,
                        starts_at - (timedelta(hours=3) if late else timedelta(days=2)),
                        is_late=late,
                        emergency_claimed=0,
                        emergency_status="not_required",
                        admin_id=super_admin_id,
                    )
                    if late:
                        fine_status = ["unpaid", "paid", "waived"][
                            (member_index + meeting_index) % 3
                        ]
                        insert_fine(
                            conn,
                            meeting_id,
                            int(member["id"]),
                            "late_excuse",
                            500,
                            fine_status,
                            finalized_at,
                            super_admin_id,
                            waived_reason="إعفاء تجريبي موثق" if fine_status == "waived" else None,
                        )
                elif status == "absent_unexcused":
                    fine_status = ["unpaid", "paid", "waived"][(member_index + meeting_index) % 3]
                    insert_fine(
                        conn,
                        meeting_id,
                        int(member["id"]),
                        "unexcused_absence",
                        1000,
                        fine_status,
                        finalized_at,
                        super_admin_id,
                        waived_reason="قرار إعفاء تجريبي" if fine_status == "waived" else None,
                    )
                elif status == "late_reported_no_show":
                    conn.execute(
                        """INSERT INTO lateness_reports
                           (meeting_id, member_id, reported_at_utc, deadline_at_utc)
                           VALUES (?, ?, ?, ?)""",
                        (
                            meeting_id,
                            member["id"],
                            iso(starts_at + timedelta(minutes=4)),
                            iso(starts_at + timedelta(minutes=10)),
                        ),
                    )
            conn.execute(
                """INSERT INTO scheduled_jobs
                   (job_key, job_type, run_at_utc, payload_json, status, completed_at_utc)
                   VALUES (?, 'meeting_reminder', ?, ?, 'completed', ?)""",
                (
                    f"demo-history-reminder:{meeting_id}",
                    iso(starts_at - timedelta(days=1)),
                    json.dumps({"meeting_id": meeting_id}),
                    iso(starts_at - timedelta(days=1)),
                ),
            )
            conn.execute(
                """INSERT INTO audit_log
                   (actor_telegram_id, action, entity_type, entity_id,
                    before_json, after_json, reason, created_at_utc)
                   VALUES (?, 'meeting.finalize', 'meeting', ?, ?, ?, ?, ?)""",
                (
                    super_admin_id,
                    str(meeting_id),
                    json.dumps({"status": "open"}),
                    json.dumps({"status": "finalized"}),
                    "تثبيت تجريبي تاريخي",
                    iso(finalized_at),
                ),
            )

        friend_unpaid_meeting = past_meeting_ids[-6]
        friend_paid_meeting = past_meeting_ids[-5]
        for meeting_id in (friend_unpaid_meeting, friend_paid_meeting):
            fine_ids = [
                int(row[0])
                for row in conn.execute(
                    "SELECT id FROM fines WHERE meeting_id=? AND member_id=?",
                    (meeting_id, demo_friend_member_id),
                )
            ]
            for fine_id in fine_ids:
                conn.execute("DELETE FROM fine_payments WHERE fine_id=?", (fine_id,))
            conn.execute(
                "DELETE FROM fines WHERE meeting_id=? AND member_id=?",
                (meeting_id, demo_friend_member_id),
            )
            conn.execute(
                "DELETE FROM excuses WHERE meeting_id=? AND member_id=?",
                (meeting_id, demo_friend_member_id),
            )
            conn.execute(
                "DELETE FROM lateness_reports WHERE meeting_id=? AND member_id=?",
                (meeting_id, demo_friend_member_id),
            )

        friend_unpaid_start = past_starts[-6]
        friend_paid_start = past_starts[-5]
        conn.execute(
            """UPDATE attendance SET status='absent_unexcused', physically_arrived=0,
               absence_count_a=1, absence_count_b=1, updated_at_utc=?
               WHERE meeting_id=? AND member_id=?""",
            (
                iso(friend_unpaid_start + timedelta(hours=3)),
                friend_unpaid_meeting,
                demo_friend_member_id,
            ),
        )
        insert_fine(
            conn,
            friend_unpaid_meeting,
            demo_friend_member_id,
            "unexcused_absence",
            1000,
            "unpaid",
            friend_unpaid_start + timedelta(hours=3),
            super_admin_id,
        )
        conn.execute(
            """UPDATE attendance SET status='excused_illness', physically_arrived=0,
               absence_count_a=0, absence_count_b=0, updated_at_utc=?
               WHERE meeting_id=? AND member_id=?""",
            (
                iso(friend_paid_start + timedelta(hours=3)),
                friend_paid_meeting,
                demo_friend_member_id,
            ),
        )
        insert_excuse(
            conn,
            friend_paid_meeting,
            demo_friend_member_id,
            "illness",
            friend_paid_start - timedelta(hours=2),
            is_late=1,
            emergency_claimed=0,
            emergency_status="not_required",
            admin_id=super_admin_id,
        )
        insert_fine(
            conn,
            friend_paid_meeting,
            demo_friend_member_id,
            "late_excuse",
            500,
            "paid",
            friend_paid_start + timedelta(hours=3),
            super_admin_id,
        )

        open_start = local_at(open_day, 18, zone)
        open_meeting_id = insert_meeting(
            conn,
            f"مجلس الأحد ({open_start:%d.%m.%Y})",
            open_start,
            now,
            status="open",
            admin_id=super_admin_id,
            lateness_enabled=1,
        )
        active_rows = list(conn.execute("SELECT id FROM members WHERE status='active' ORDER BY id"))
        for index, member in enumerate(active_rows):
            draft = ["present", "absent", "late_unreported_arrived", "present"][index % 4]
            conn.execute(
                """INSERT INTO attendance_drafts
                   (meeting_id, member_id, draft_status, marked_by_telegram_id, updated_at_utc)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    open_meeting_id,
                    member["id"],
                    draft,
                    8_100_000_001,
                    iso(now - timedelta(minutes=5)),
                ),
            )
            if draft == "absent" and index % 8 == 1:
                conn.execute(
                    """INSERT INTO lateness_reports
                       (meeting_id, member_id, reported_at_utc, deadline_at_utc)
                       VALUES (?, ?, ?, ?)""",
                    (
                        open_meeting_id,
                        member["id"],
                        iso(open_start + timedelta(minutes=3)),
                        iso(open_start + timedelta(minutes=10)),
                    ),
                )

        upcoming_start = local_at(upcoming_day, 18, zone)
        upcoming_meeting_id = insert_meeting(
            conn,
            f"مجلس الأحد ({upcoming_start.astimezone(zone):%d.%m.%Y})",
            upcoming_start,
            now,
            status="open",
            admin_id=super_admin_id,
            lateness_enabled=1,
        )
        conn.execute(
            "UPDATE meetings SET online_url=? WHERE id=?",
            ("https://meet.example.test/controbot-demo", upcoming_meeting_id),
        )
        conn.execute(
            """UPDATE attendance SET attendance_mode='online'
               WHERE status='present' AND rowid IN (
                   SELECT rowid FROM attendance WHERE status='present' ORDER BY meeting_id DESC LIMIT 18
               )"""
        )

        scenario_ids = synthetic_member_ids
        future_excuses: list[tuple[int, str, int, int, str, int]] = [
            (0, "illness", 0, 0, "not_required", 30),
            (1, "travel", 0, 0, "not_required", 36),
            (2, "other", 0, 0, "not_required", 28),
            (3, "illness", 1, 1, "pending", 2),
            (4, "travel", 1, 1, "approved", 3),
            (5, "other", 1, 1, "rejected", 4),
            (6, "illness", 1, 0, "not_required", 2),
            (7, "other", 0, 0, "not_required", 24),
            (8, "travel", 0, 0, "not_required", 24),
            (9, "illness", 0, 0, "not_required", 24),
        ]
        for (
            index,
            excuse_type,
            late,
            emergency_claimed,
            emergency_status,
            hours_before,
        ) in future_excuses:
            submitted_at = upcoming_start - timedelta(
                hours=11 if late else hours_before,
                minutes=index * 4 if late else 0,
            )
            insert_excuse(
                conn,
                upcoming_meeting_id,
                scenario_ids[index],
                excuse_type,
                submitted_at,
                is_late=late,
                emergency_claimed=emergency_claimed,
                emergency_status=emergency_status,
                admin_id=super_admin_id,
            )
            if late and emergency_status in {"rejected", "not_required"}:
                insert_fine(
                    conn,
                    upcoming_meeting_id,
                    scenario_ids[index],
                    "late_excuse",
                    500,
                    "unpaid",
                    now,
                    super_admin_id,
                )

        insert_excuse(
            conn,
            upcoming_meeting_id,
            demo_friend_member_id,
            "travel",
            upcoming_start - timedelta(days=2),
            admin_id=super_admin_id,
        )
        conn.execute(
            """INSERT INTO online_access_exemptions
               (member_id, active, created_at_utc, created_by_telegram_id)
               VALUES (?, 1, ?, ?)""",
            (scenario_ids[20], iso(now - timedelta(days=30)), super_admin_id),
        )
        conn.execute(
            """INSERT INTO online_attendance_requests
               (meeting_id, member_id, month_key, requested_at_utc, delivered_url, exempt_from_limit)
               VALUES (?, ?, ?, ?, ?, 1)""",
            (
                upcoming_meeting_id,
                scenario_ids[20],
                upcoming_start.astimezone(zone).strftime("%Y-%m"),
                iso(now - timedelta(hours=2)),
                "https://meet.example.test/controbot-demo",
            ),
        )
        conn.execute(
            """INSERT INTO join_links
               (token, max_uses, use_count, active, created_at_utc, created_by_telegram_id)
               VALUES ('demo-unlimited-link', NULL, 3, 1, ?, ?),
                      ('demo-limited-link', 5, 2, 1, ?, ?)""",
            (
                iso(now - timedelta(days=12)),
                super_admin_id,
                iso(now - timedelta(days=2)),
                super_admin_id,
            ),
        )
        other_real_member_ids = [
            member_id for member_id in real_member_ids if member_id != demo_friend_member_id
        ]
        if other_real_member_ids:
            real_excuse = insert_excuse(
                conn,
                upcoming_meeting_id,
                other_real_member_ids[0],
                "illness",
                upcoming_start - timedelta(days=2),
                admin_id=super_admin_id,
            )
            if len(other_real_member_ids) > 1:
                insert_excuse(
                    conn,
                    upcoming_meeting_id,
                    other_real_member_ids[1],
                    "other",
                    upcoming_start - timedelta(days=1),
                    admin_id=super_admin_id,
                )
            else:
                conn.execute(
                    """INSERT INTO audit_log
                       (actor_telegram_id, action, entity_type, entity_id,
                        after_json, reason, created_at_utc)
                       VALUES (?, 'demo.real_member_excuse', 'excuse', ?, ?, ?, ?)""",
                    (
                        super_admin_id,
                        str(real_excuse),
                        json.dumps({"type": "travel"}),
                        "ربط الحساب الحقيقي بالسيناريو التجريبي",
                        iso(now),
                    ),
                )

        today = local_now.date()
        freeze_rows = [
            (scenario_ids[10], today - timedelta(days=4), today + timedelta(days=10), None),
            (
                scenario_ids[11],
                today - timedelta(days=2),
                upcoming_start.astimezone(zone).date(),
                None,
            ),
            (scenario_ids[12], today - timedelta(days=40), today - timedelta(days=25), None),
            (
                scenario_ids[15],
                today - timedelta(days=70),
                today - timedelta(days=50),
                now - timedelta(days=55),
            ),
        ]
        for member_id, starts_on, ends_on, ended_early in freeze_rows:
            cursor = conn.execute(
                """INSERT INTO freeze_periods
                   (member_id, starts_on, ends_on, ended_early_at_utc,
                    created_at_utc, created_by_telegram_id)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    member_id,
                    starts_on.isoformat(),
                    ends_on.isoformat(),
                    iso(ended_early) if ended_early else None,
                    iso(now - timedelta(days=80)),
                    super_admin_id,
                ),
            )
            freeze_id = int(cursor.lastrowid)
            if ends_on < today and ended_early is None:
                telegram_id = conn.execute(
                    "SELECT telegram_id FROM members WHERE id=?", (member_id,)
                ).fetchone()[0]
                conn.execute(
                    """INSERT INTO notifications
                       (idempotency_key, recipient_telegram_id, notification_type,
                        payload_json, status, attempts, available_at_utc,
                        sent_at_utc, created_at_utc)
                       VALUES (?, ?, 'freeze_ended', ?, 'sent', 1, ?, ?, ?)""",
                    (
                        f"freeze-ended:{freeze_id}:{ends_on.isoformat()}",
                        telegram_id,
                        json.dumps({"text": "انتهى تجميد تجريبي"}, ensure_ascii=False),
                        iso(now - timedelta(days=20)),
                        iso(now - timedelta(days=20)),
                        iso(now - timedelta(days=20)),
                    ),
                )

        paid_fines = list(
            conn.execute(
                "SELECT id, amount_cents FROM fines WHERE status='paid' ORDER BY id LIMIT 2"
            )
        )
        for index, fine in enumerate(paid_fines):
            conn.execute(
                """INSERT INTO financial_settlements
                   (fine_id, settlement_type, amount_cents, reason,
                    created_at_utc, created_by_telegram_id)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    fine["id"],
                    "refund_recorded" if index == 0 else "credit_recorded",
                    fine["amount_cents"],
                    "تسوية مالية تجريبية موثقة",
                    iso(now - timedelta(days=3 - index)),
                    super_admin_id,
                ),
            )

        latest_four = past_meeting_ids[-4:]
        placeholders = ",".join("?" for _ in latest_four)
        for member in active_rows:
            counts = conn.execute(
                f"""SELECT COALESCE(SUM(absence_count_a), 0),
                           COALESCE(SUM(absence_count_b), 0)
                    FROM attendance
                    WHERE member_id=? AND meeting_id IN ({placeholders})""",
                (member["id"], *latest_four),
            ).fetchone()
            fingerprint = ",".join(str(item) for item in latest_four)
            if int(counts[0]) in {2, 3}:
                conn.execute(
                    """INSERT OR IGNORE INTO eligibility_alerts
                       (member_id, window_fingerprint, rule_name, count_value, sent_at_utc)
                       VALUES (?, ?, 'A', ?, ?)""",
                    (member["id"], fingerprint, int(counts[0]), iso(now - timedelta(days=1))),
                )
            if int(counts[1]) in {1, 2}:
                conn.execute(
                    """INSERT OR IGNORE INTO eligibility_alerts
                       (member_id, window_fingerprint, rule_name, count_value, sent_at_utc)
                       VALUES (?, ?, 'B', ?, ?)""",
                    (member["id"], fingerprint, int(counts[1]), iso(now - timedelta(days=1))),
                )

        blocked_member = conn.execute(
            "SELECT telegram_id FROM members WHERE id=?", (scenario_ids[25],)
        ).fetchone()
        failed_cursor = conn.execute(
            """INSERT INTO notifications
               (idempotency_key, recipient_telegram_id, notification_type,
                payload_json, status, attempts, available_at_utc,
                last_error, created_at_utc)
               VALUES ('demo-delivery-failure', ?, 'meeting_reminder', ?,
                       'failed_permanent', 3, ?, ?, ?)""",
            (
                blocked_member[0],
                json.dumps({"text": "تذكير تجريبي فشل تسليمه"}, ensure_ascii=False),
                iso(now - timedelta(days=2)),
                "Forbidden: bot was blocked by the user",
                iso(now - timedelta(days=2)),
            ),
        )
        conn.execute(
            """INSERT INTO delivery_attempts
               (notification_id, attempted_at_utc, success, permanent_failure, error_text)
               VALUES (?, ?, 0, 1, ?)""",
            (
                int(failed_cursor.lastrowid),
                iso(now - timedelta(days=2)),
                "Forbidden: bot was blocked by the user",
            ),
        )

        for index in range(45):
            member_id = member_ids[index % len(member_ids)]
            conn.execute(
                """INSERT INTO audit_log
                   (actor_telegram_id, action, entity_type, entity_id,
                    before_json, after_json, reason, created_at_utc)
                   VALUES (?, ?, 'member', ?, ?, ?, ?, ?)""",
                (
                    super_admin_id if index % 3 else 8_100_000_001,
                    ["attendance.correct", "fine.adjust", "member.review"][index % 3],
                    str(member_id),
                    json.dumps({"demo": index, "state": "before"}),
                    json.dumps({"demo": index, "state": "after"}),
                    "سجل تدقيق تجريبي متنوع",
                    iso(now - timedelta(days=index * 2, hours=index % 8)),
                ),
            )

        conn.execute(
            """INSERT INTO scheduled_jobs
               (job_key, job_type, run_at_utc, payload_json, status, last_error)
               VALUES ('demo-failed-job', 'meeting_reminder', ?, ?, 'failed', ?)""",
            (
                iso(now - timedelta(days=4)),
                json.dumps({"meeting_id": past_meeting_ids[-1]}),
                "NetworkError: demo historical failure",
            ),
        )
        conn.execute(
            """INSERT INTO scheduled_jobs
               (job_key, job_type, run_at_utc, payload_json, status)
               VALUES ('demo-cancelled-job', 'meeting_reminder', ?, ?, 'cancelled')""",
            (
                iso(now - timedelta(days=3)),
                json.dumps({"meeting_id": past_meeting_ids[-1]}),
            ),
        )

        conn.commit()
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"Demo database integrity check failed: {integrity}")
        counts = {
            table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in (
                "members",
                "admins",
                "meetings",
                "attendance",
                "excuses",
                "withdrawal_requests",
                "freeze_periods",
                "fines",
                "fine_payments",
                "financial_settlements",
                "notifications",
                "audit_log",
            )
        }
        counts.update(
            {
                "open_meeting_id": open_meeting_id,
                "upcoming_meeting_id": upcoming_meeting_id,
                "upcoming_start": iso(upcoming_start),
                "demo_member_telegram_id": DEMO_MEMBER_TELEGRAM_ID,
                "integrity": integrity,
            }
        )
        return counts


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create a separate, scenario-rich ControBot demo database"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "data" / "controbot-demo.db",
        help="Demo database path",
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=None,
        help="Clean database used only to copy real members/admins",
    )
    parser.add_argument("--force", action="store_true", help="Replace an existing demo database")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    load_dotenv(PROJECT_ROOT / ".env")
    super_admin_raw = os.getenv("SUPER_ADMIN_TELEGRAM_ID", "").strip()
    if not super_admin_raw:
        raise SystemExit("SUPER_ADMIN_TELEGRAM_ID is missing from .env")
    super_admin_id = int(super_admin_raw)
    zone = ZoneInfo(os.getenv("TIMEZONE", "Europe/Berlin"))
    source = (args.source or Path(os.getenv("DATABASE_PATH", "./data/controbot.db"))).resolve()
    output = args.output.resolve()
    if output == source:
        raise SystemExit("Refusing to overwrite the clean source database")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() and not args.force:
        raise SystemExit(f"Demo database already exists: {output}. Use --force to regenerate it.")
    if output.exists():
        output.unlink()
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{output}{suffix}")
        if sidecar.exists():
            sidecar.unlink()

    source_members, source_admins = read_source_people(source)
    asyncio.run(initialize_schema(output))
    summary = seed_database(output, source_members, source_admins, super_admin_id, zone)
    print(f"demo_database={output}")
    print(f"source_database={source}")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
