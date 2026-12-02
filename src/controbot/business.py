from __future__ import annotations

import hashlib
import json
import secrets
import string
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import aiosqlite

from .database import Database
from .defaults import DEFAULT_TEMPLATES
from .enums import (
    AttendanceStatus,
    DecisionStatus,
    ExcuseType,
    FineReason,
    MeetingStatus,
    Role,
)
from .time_utils import from_utc_iso, to_utc_iso, utc_now


class BusinessError(ValueError):
    pass


class PermissionDenied(BusinessError):
    pass


class ConflictError(BusinessError):
    pass


@dataclass(frozen=True, slots=True)
class Eligibility:
    member_id: int
    count_a: int
    count_b: int
    meeting_ids: tuple[int, ...]

    @property
    def eligible_a(self) -> bool:
        return self.count_a >= 3

    @property
    def eligible_b(self) -> bool:
        return self.count_b >= 2

    @property
    def fingerprint(self) -> str:
        raw = ",".join(map(str, self.meeting_ids)).encode()
        return hashlib.sha256(raw).hexdigest()[:20]


@dataclass(frozen=True, slots=True)
class EligibilityRisk:
    member_id: int
    display_name: str
    count_a: int
    count_b: int

    @property
    def eligible(self) -> bool:
        return self.count_a >= 3 or self.count_b >= 2

    @property
    def severity(self) -> int:
        return max(self.count_a * 2, self.count_b * 3)


@dataclass(frozen=True, slots=True)
class FinalizeSummary:
    present: int
    absent: int
    excused: int
    frozen: int
    fines: int
    already_finalized: bool = False


COUNT_A = {
    AttendanceStatus.EXCUSED_OTHER,
    AttendanceStatus.ABSENT_UNEXCUSED,
    AttendanceStatus.LATE_REPORTED_NO_SHOW,
    AttendanceStatus.LATE_UNREPORTED_ARRIVED,
}
COUNT_B = {AttendanceStatus.ABSENT_UNEXCUSED}


class BusinessService:
    def __init__(self, db: Database, zone: ZoneInfo, super_admin_id: int) -> None:
        self.db = db
        self.zone = zone
        self.super_admin_id = super_admin_id

    async def bootstrap(self) -> None:
        now = to_utc_iso(utc_now())
        name_row = await self.db.fetchone(
            "SELECT value FROM text_templates WHERE key='label.super_admin_name'"
        )
        display_name = name_row["value"] if name_row else "Super Admin"
        await self.db.execute(
            """INSERT INTO admins(telegram_id, display_name, role, active, added_at_utc)
               VALUES (?, ?, 'super_admin', 1, ?)
               ON CONFLICT(telegram_id) DO UPDATE SET role='super_admin', active=1,
               display_name=excluded.display_name, removed_at_utc=NULL,
               can_attendance=1, can_finance=1""",
            (self.super_admin_id, display_name, now),
        )

    async def role_for(self, telegram_id: int) -> Role | None:
        row = await self.db.fetchone(
            "SELECT role FROM admins WHERE telegram_id=? AND active=1", (telegram_id,)
        )
        if row:
            return Role(row["role"])
        row = await self.db.fetchone(
            "SELECT 1 FROM members WHERE telegram_id=? AND status='active'", (telegram_id,)
        )
        return Role.MEMBER if row else None

    async def require_role(self, telegram_id: int, *roles: Role) -> Role:
        role = await self.role_for(telegram_id)
        if role not in roles:
            raise PermissionDenied("permission denied")
        return role

    async def admin_permissions(self, telegram_id: int) -> tuple[bool, bool]:
        row = await self.db.fetchone(
            """SELECT role, can_attendance, can_finance FROM admins
               WHERE telegram_id=? AND active=1""",
            (telegram_id,),
        )
        if not row:
            return False, False
        if row["role"] == Role.SUPER_ADMIN:
            return True, True
        return bool(row["can_attendance"]), bool(row["can_finance"])

    async def require_admin_permission(self, telegram_id: int, permission: str) -> Role:
        role = await self.require_role(telegram_id, Role.ADMIN, Role.SUPER_ADMIN)
        if role == Role.SUPER_ADMIN:
            return role
        attendance, finance = await self.admin_permissions(telegram_id)
        allowed = (
            attendance
            if permission == "attendance"
            else finance
            if permission == "finance"
            else False
        )
        if not allowed:
            raise PermissionDenied("admin permission denied")
        return role

    async def member_by_telegram_id(self, telegram_id: int) -> aiosqlite.Row | None:
        return await self.db.fetchone("SELECT * FROM members WHERE telegram_id=?", (telegram_id,))

    async def add_member(self, actor_id: int, telegram_id: int, display_name: str) -> int:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        display_name = display_name.strip()
        if not display_name or telegram_id <= 0:
            raise BusinessError("invalid member data")
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            existing = await (
                await conn.execute("SELECT * FROM members WHERE telegram_id=?", (telegram_id,))
            ).fetchone()
            before = dict(existing) if existing else None
            if existing:
                await conn.execute(
                    """UPDATE members SET display_name=?, status='active', removed_at_utc=NULL,
                       delivery_blocked=0, created_by_telegram_id=? WHERE telegram_id=?""",
                    (display_name, actor_id, telegram_id),
                )
                member_id = int(existing["id"])
                if existing["status"] != "active":
                    await conn.execute(
                        """INSERT INTO membership_periods
                           (member_id, starts_at_utc, source, created_by_telegram_id)
                           VALUES (?, ?, 'admin', ?)""",
                        (member_id, now, actor_id),
                    )
            else:
                cursor = await conn.execute(
                    """INSERT INTO members
                       (telegram_id, display_name, status, added_at_utc, created_by_telegram_id)
                       VALUES (?, ?, 'active', ?, ?)""",
                    (telegram_id, display_name, now, actor_id),
                )
                member_id = int(cursor.lastrowid or 0)
                await conn.execute(
                    """INSERT INTO membership_periods
                       (member_id, starts_at_utc, source, created_by_telegram_id)
                       VALUES (?, ?, 'admin', ?)""",
                    (member_id, now, actor_id),
                )
            await self._audit_tx(
                conn,
                actor_id,
                "member.add",
                "member",
                str(member_id),
                before,
                {"telegram_id": telegram_id, "display_name": display_name, "status": "active"},
            )
        return member_id

    async def remove_member(self, actor_id: int, member_id: int, reason: str | None = None) -> None:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            row = await (
                await conn.execute("SELECT * FROM members WHERE id=?", (member_id,))
            ).fetchone()
            if not row:
                raise BusinessError("member not found")
            await conn.execute(
                "UPDATE members SET status='removed', removed_at_utc=? WHERE id=?", (now, member_id)
            )
            await conn.execute(
                "UPDATE membership_periods SET ends_at_utc=? WHERE member_id=? AND ends_at_utc IS NULL",
                (now, member_id),
            )
            await self._audit_tx(
                conn,
                actor_id,
                "member.remove",
                "member",
                str(member_id),
                dict(row),
                {**dict(row), "status": "removed", "removed_at_utc": now},
                reason,
            )

    async def rename_member(self, actor_id: int, member_id: int, display_name: str) -> tuple[str, str]:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        display_name = display_name.strip()
        if not display_name:
            raise BusinessError("member name is required")
        async with self.db.transaction() as conn:
            member = await (
                await conn.execute("SELECT * FROM members WHERE id=?", (member_id,))
            ).fetchone()
            if not member:
                raise BusinessError("member not found")
            old_name = str(member["display_name"])
            await conn.execute(
                "UPDATE members SET display_name=? WHERE id=?", (display_name, member_id)
            )
            await conn.execute(
                "UPDATE admins SET display_name=? WHERE telegram_id=?",
                (display_name, int(member["telegram_id"])),
            )
            await self._audit_tx(
                conn,
                actor_id,
                "member.rename",
                "member",
                str(member_id),
                {"display_name": old_name},
                {"display_name": display_name},
            )
        return old_name, display_name

    async def membership_history_repair_preview(self, actor_id: int) -> tuple[int, int]:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        row = await self.db.fetchone(
            """SELECT COUNT(*) AS members_count, COALESCE(SUM(period_count - 1), 0) AS extra_periods
               FROM (
                   SELECT member_id, COUNT(*) AS period_count FROM membership_periods
                   GROUP BY member_id HAVING COUNT(*) > 1
               )"""
        )
        return int(row["members_count"]), int(row["extra_periods"])

    async def repair_membership_history(self, actor_id: int) -> list[aiosqlite.Row]:
        """Merge duplicate membership periods into one continuous historical period per member."""
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        async with self.db.transaction() as conn:
            cursor = await conn.execute(
                """SELECT m.id, m.telegram_id, m.display_name, m.status, m.removed_at_utc
                   FROM members m JOIN membership_periods mp ON mp.member_id=m.id
                   GROUP BY m.id HAVING COUNT(mp.id) > 1 ORDER BY m.id"""
            )
            members = list(await cursor.fetchall())
            for member in members:
                periods_cursor = await conn.execute(
                    """SELECT * FROM membership_periods WHERE member_id=?
                       ORDER BY starts_at_utc, id""",
                    (int(member["id"]),),
                )
                periods = list(await periods_cursor.fetchall())
                keeper = periods[0]
                earliest_start = str(keeper["starts_at_utc"])
                final_end = None
                if member["status"] == "removed":
                    closed_ends = [str(row["ends_at_utc"]) for row in periods if row["ends_at_utc"]]
                    final_end = (
                        str(member["removed_at_utc"])
                        if member["removed_at_utc"]
                        else max(closed_ends, default=earliest_start)
                    )
                await conn.execute(
                    "DELETE FROM membership_periods WHERE member_id=? AND id<>?",
                    (int(member["id"]), int(keeper["id"])),
                )
                await conn.execute(
                    """UPDATE membership_periods SET starts_at_utc=?, ends_at_utc=?
                       WHERE id=?""",
                    (earliest_start, final_end, int(keeper["id"])),
                )
                await conn.execute(
                    "UPDATE members SET added_at_utc=? WHERE id=?",
                    (earliest_start, int(member["id"])),
                )
            if members:
                await self._audit_tx(
                    conn,
                    actor_id,
                    "membership_history.repair",
                    "membership_periods",
                    "all",
                    None,
                    {"members_repaired": len(members)},
                )
        return members

    async def add_admin(
        self,
        actor_id: int,
        member_id: int,
        *,
        can_attendance: bool = True,
        can_finance: bool = False,
    ) -> None:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        member = await self.db.fetchone(
            "SELECT telegram_id, display_name FROM members WHERE id=? AND status='active'",
            (member_id,),
        )
        if not member:
            raise BusinessError("active member required for supervisor role")
        telegram_id = int(member["telegram_id"])
        display_name = str(member["display_name"])
        if telegram_id == self.super_admin_id:
            raise ConflictError("super admin role cannot be changed")
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            await conn.execute(
                """INSERT INTO admins
                   (telegram_id, display_name, role, active, added_at_utc, can_attendance, can_finance)
                   VALUES (?, ?, 'admin', 1, ?, ?, ?)
                   ON CONFLICT(telegram_id) DO UPDATE SET display_name=excluded.display_name,
                   role='admin', active=1, removed_at_utc=NULL,
                   can_attendance=excluded.can_attendance, can_finance=excluded.can_finance""",
                (telegram_id, display_name, now, int(can_attendance), int(can_finance)),
            )
            await self._audit_tx(
                conn,
                actor_id,
                "admin.add",
                "admin",
                str(telegram_id),
                None,
                {
                    "telegram_id": telegram_id,
                    "display_name": display_name,
                    "can_attendance": can_attendance,
                    "can_finance": can_finance,
                },
            )

    async def update_admin_permissions(
        self, actor_id: int, telegram_id: int, *, can_attendance: bool, can_finance: bool
    ) -> None:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        if telegram_id == self.super_admin_id:
            raise ConflictError("super admin permissions cannot be changed")
        async with self.db.transaction() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM admins WHERE telegram_id=? AND active=1", (telegram_id,)
                )
            ).fetchone()
            if not row:
                raise BusinessError("admin not found")
            await conn.execute(
                "UPDATE admins SET can_attendance=?, can_finance=? WHERE telegram_id=?",
                (int(can_attendance), int(can_finance), telegram_id),
            )
            await self._audit_tx(
                conn,
                actor_id,
                "admin.permissions",
                "admin",
                str(telegram_id),
                dict(row),
                {
                    **dict(row),
                    "can_attendance": int(can_attendance),
                    "can_finance": int(can_finance),
                },
            )

    async def remove_admin(self, actor_id: int, telegram_id: int) -> None:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        if telegram_id == self.super_admin_id:
            raise ConflictError("super admin cannot be removed")
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM admins WHERE telegram_id=? AND active=1", (telegram_id,)
                )
            ).fetchone()
            if not row:
                raise BusinessError("admin not found")
            await conn.execute(
                "UPDATE admins SET active=0, removed_at_utc=? WHERE telegram_id=?",
                (now, telegram_id),
            )
            await self._audit_tx(
                conn,
                actor_id,
                "admin.remove",
                "admin",
                str(telegram_id),
                dict(row),
                {**dict(row), "active": 0, "removed_at_utc": now},
            )

    async def create_join_link(self, actor_id: int, max_uses: int | None) -> tuple[int, str]:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        if max_uses is not None and max_uses < 1:
            raise BusinessError("max uses must be positive")
        token = secrets.token_urlsafe(24)
        now = to_utc_iso(utc_now())
        cursor = await self.db.execute(
            """INSERT INTO join_links
               (token, max_uses, use_count, active, created_at_utc, created_by_telegram_id)
               VALUES (?, ?, 0, 1, ?, ?)""",
            (token, max_uses, now, actor_id),
        )
        link_id = int(cursor.lastrowid or 0)
        await self.audit(
            actor_id,
            "join_link.create",
            "join_link",
            str(link_id),
            None,
            {"max_uses": max_uses, "active": 1},
        )
        return link_id, token

    async def disable_join_link(self, actor_id: int, link_id: int) -> None:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        now = to_utc_iso(utc_now())
        row = await self.db.fetchone("SELECT * FROM join_links WHERE id=?", (link_id,))
        if not row or not row["active"]:
            raise ConflictError("join link is not active")
        await self.db.execute(
            """UPDATE join_links SET active=0, disabled_at_utc=?, disabled_by_telegram_id=?
               WHERE id=?""",
            (now, actor_id, link_id),
        )
        await self.audit(
            actor_id,
            "join_link.disable",
            "join_link",
            str(link_id),
            dict(row),
            {**dict(row), "active": 0, "disabled_at_utc": now},
        )

    async def join_link_available(self, token: str) -> bool:
        row = await self.db.fetchone(
            """SELECT 1 FROM join_links WHERE token=? AND active=1
               AND (max_uses IS NULL OR use_count<max_uses)""",
            (token,),
        )
        return bool(row)

    async def redeem_join_link(
        self, token: str, telegram_id: int, display_name: str
    ) -> tuple[int, bool]:
        display_name = display_name.strip()
        if telegram_id <= 0 or not display_name:
            raise BusinessError("invalid member data")
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            link = await (
                await conn.execute(
                    """SELECT * FROM join_links WHERE token=? AND active=1
                   AND (max_uses IS NULL OR use_count<max_uses)""",
                    (token,),
                )
            ).fetchone()
            if not link:
                raise ConflictError("join link is unavailable")
            existing = await (
                await conn.execute("SELECT * FROM members WHERE telegram_id=?", (telegram_id,))
            ).fetchone()
            if existing and existing["status"] == "active":
                return int(existing["id"]), False
            if existing:
                member_id = int(existing["id"])
                await conn.execute(
                    """UPDATE members SET display_name=?, status='active', removed_at_utc=NULL,
                       delivery_blocked=0, last_delivery_error=NULL WHERE id=?""",
                    (display_name, member_id),
                )
                reactivated = True
            else:
                cursor = await conn.execute(
                    """INSERT INTO members
                       (telegram_id, display_name, status, added_at_utc, created_by_telegram_id)
                       VALUES (?, ?, 'active', ?, ?)""",
                    (telegram_id, display_name, now, link["created_by_telegram_id"]),
                )
                member_id = int(cursor.lastrowid or 0)
                reactivated = False
            period_cursor = await conn.execute(
                """INSERT INTO membership_periods
                   (member_id, starts_at_utc, source, created_by_telegram_id, join_link_id)
                   VALUES (?, ?, 'join_link', ?, ?)""",
                (member_id, now, telegram_id, link["id"]),
            )
            await conn.execute(
                """INSERT INTO join_link_usages(join_link_id, member_id, telegram_id, used_at_utc)
                   VALUES (?, ?, ?, ?)""",
                (link["id"], member_id, telegram_id, now),
            )
            await conn.execute(
                """UPDATE join_links SET use_count=use_count+1,
                   active=CASE WHEN max_uses IS NOT NULL AND use_count+1>=max_uses THEN 0 ELSE active END
                   WHERE id=?""",
                (link["id"],),
            )
            await self._audit_tx(
                conn,
                telegram_id,
                "member.join",
                "member",
                str(member_id),
                dict(existing) if existing else None,
                {
                    "telegram_id": telegram_id,
                    "display_name": display_name,
                    "status": "active",
                    "membership_period_id": int(period_cursor.lastrowid or 0),
                    "join_link_id": link["id"],
                },
            )
        return member_id, reactivated

    async def create_meeting(
        self, actor_id: int, title: str, starts_at: datetime, content: str = ""
    ) -> int:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        if starts_at.tzinfo is None:
            raise BusinessError("meeting datetime must be timezone-aware")
        now = utc_now()
        if starts_at.astimezone(self.zone) <= now.astimezone(self.zone):
            raise BusinessError("meeting must be in the future")
        title = title.strip()
        content = content.strip()
        if not title:
            raise BusinessError("title is required")
        async with self.db.transaction() as conn:
            existing = await (
                await conn.execute(
                    "SELECT id FROM meetings WHERE starts_at_utc > ? AND status='open' LIMIT 1",
                    (to_utc_iso(now),),
                )
            ).fetchone()
            if existing:
                raise ConflictError("only one future meeting is allowed")
            lateness = await self._setting_tx(conn, "lateness_enabled", "false")
            grace = await self._setting_tx(conn, "lateness_grace_minutes", "10")
            timestamp = to_utc_iso(now)
            cursor = await conn.execute(
                """INSERT INTO meetings
                   (title, content, starts_at_utc, timezone_name, status, lateness_enabled,
                    lateness_grace_minutes, created_at_utc, updated_at_utc)
                   VALUES (?, ?, ?, ?, 'open', ?, ?, ?, ?)""",
                (
                    title,
                    content,
                    to_utc_iso(starts_at),
                    self.zone.key,
                    int(lateness == "true"),
                    int(grace),
                    timestamp,
                    timestamp,
                ),
            )
            meeting_id = int(cursor.lastrowid or 0)
            await self._schedule_meeting_jobs_tx(conn, meeting_id, starts_at)
            await self._audit_tx(
                conn,
                actor_id,
                "meeting.create",
                "meeting",
                str(meeting_id),
                None,
                {
                    "title": title,
                    "content": content,
                    "starts_at_utc": to_utc_iso(starts_at),
                },
            )
        return meeting_id

    async def update_meeting(
        self,
        actor_id: int,
        meeting_id: int,
        *,
        title: str | None = None,
        starts_at: datetime | None = None,
        content: str | None = None,
        online_url: str | None | object = ...,
    ) -> None:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        now = utc_now()
        async with self.db.transaction() as conn:
            row = await (
                await conn.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,))
            ).fetchone()
            if not row:
                raise BusinessError("meeting not found")
            new_title = title.strip() if title is not None else row["title"]
            new_content = content.strip() if content is not None else row["content"]
            new_start = starts_at or from_utc_iso(row["starts_at_utc"])
            new_online_url = (
                row["online_url"]
                if online_url is ...
                else None
                if online_url is None
                else (str(online_url).strip() or None)
            )
            if not new_title or (content is not None and not new_content) or new_start.tzinfo is None:
                raise BusinessError("invalid meeting data")
            await conn.execute(
                """UPDATE meetings SET title=?, content=?, starts_at_utc=?, online_url=?,
                   updated_at_utc=? WHERE id=?""",
                (
                    new_title,
                    new_content,
                    to_utc_iso(new_start),
                    new_online_url,
                    to_utc_iso(now),
                    meeting_id,
                ),
            )
            await conn.execute(
                """UPDATE online_attendance_requests
                   SET month_key=?, delivered_url=COALESCE(?, delivered_url)
                   WHERE meeting_id=?""",
                (new_start.astimezone(self.zone).strftime("%Y-%m"), new_online_url, meeting_id),
            )
            await conn.execute(
                "UPDATE scheduled_jobs SET status='cancelled' WHERE status='pending' AND job_key LIKE ?",
                (f"meeting:{meeting_id}:%",),
            )
            if new_start > now:
                await self._schedule_meeting_jobs_tx(conn, meeting_id, new_start)
            await self._audit_tx(
                conn,
                actor_id,
                "meeting.update",
                "meeting",
                str(meeting_id),
                dict(row),
                {
                    **dict(row),
                    "title": new_title,
                    "content": new_content,
                    "starts_at_utc": to_utc_iso(new_start),
                    "online_url": new_online_url,
                },
            )

    async def delete_upcoming_meeting(self, actor_id: int, meeting_id: int) -> dict[str, Any]:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        now = utc_now()
        async with self.db.transaction() as conn:
            meeting = await (
                await conn.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,))
            ).fetchone()
            if not meeting:
                raise BusinessError("meeting not found")
            if meeting["status"] != MeetingStatus.OPEN or from_utc_iso(
                meeting["starts_at_utc"]
            ) <= now:
                raise BusinessError("only an upcoming open meeting can be deleted")
            await conn.execute(
                "UPDATE scheduled_jobs SET status='cancelled' WHERE status='pending' AND job_key LIKE ?",
                (f"meeting:{meeting_id}:%",),
            )
            for key_pattern in (
                f"meeting-created:{meeting_id}:%",
                f"meeting-changed:{meeting_id}:%",
                f"meeting:{meeting_id}:%",
            ):
                await conn.execute(
                    "DELETE FROM notifications WHERE status='pending' AND idempotency_key LIKE ?",
                    (key_pattern,),
                )
            await conn.execute(
                """DELETE FROM financial_settlements
                   WHERE fine_id IN (SELECT id FROM fines WHERE meeting_id=?)""",
                (meeting_id,),
            )
            await conn.execute(
                """DELETE FROM fine_payments
                   WHERE fine_id IN (SELECT id FROM fines WHERE meeting_id=?)""",
                (meeting_id,),
            )
            await conn.execute("DELETE FROM fines WHERE meeting_id=?", (meeting_id,))
            await conn.execute("DELETE FROM attendance WHERE meeting_id=?", (meeting_id,))
            await conn.execute("DELETE FROM attendance_drafts WHERE meeting_id=?", (meeting_id,))
            await conn.execute("DELETE FROM lateness_reports WHERE meeting_id=?", (meeting_id,))
            await conn.execute(
                "DELETE FROM online_attendance_requests WHERE meeting_id=?", (meeting_id,)
            )
            await conn.execute(
                """DELETE FROM withdrawal_requests WHERE excuse_id IN
                   (SELECT id FROM excuses WHERE meeting_id=?)""",
                (meeting_id,),
            )
            await conn.execute("DELETE FROM excuses WHERE meeting_id=?", (meeting_id,))
            await self._audit_tx(
                conn,
                actor_id,
                "meeting.delete",
                "meeting",
                str(meeting_id),
                dict(meeting),
                None,
            )
            await conn.execute("DELETE FROM meetings WHERE id=?", (meeting_id,))
        return dict(meeting)

    async def next_meeting(self, now: datetime | None = None) -> aiosqlite.Row | None:
        now = now or utc_now()
        return await self.db.fetchone(
            "SELECT * FROM meetings WHERE starts_at_utc > ? ORDER BY starts_at_utc LIMIT 1",
            (to_utc_iso(now),),
        )

    async def expected_members(self, meeting_id: int) -> list[aiosqlite.Row]:
        meeting = await self.db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
        if not meeting:
            raise BusinessError("meeting not found")
        meeting_local_date = (
            from_utc_iso(meeting["starts_at_utc"]).astimezone(self.zone).date().isoformat()
        )
        return await self.db.fetchall(
            """SELECT DISTINCT m.* FROM members m
               JOIN membership_periods mp ON mp.member_id=m.id
               WHERE mp.starts_at_utc <= ?
                 AND (mp.ends_at_utc IS NULL OR mp.ends_at_utc > ?)
                 AND NOT EXISTS (
                     SELECT 1 FROM freeze_periods f WHERE f.member_id=m.id
                     AND f.starts_on <= ? AND f.ends_on >= ?
                     AND (f.ended_early_at_utc IS NULL OR f.ended_early_at_utc > ?)
                 )
               ORDER BY m.display_name COLLATE NOCASE""",
            (
                meeting["starts_at_utc"],
                meeting["starts_at_utc"],
                meeting_local_date,
                meeting_local_date,
                meeting["starts_at_utc"],
            ),
        )

    async def meeting_counts(self, meeting_id: int) -> tuple[int, int]:
        expected = len(await self.expected_members(meeting_id))
        row = await self.db.fetchone(
            "SELECT COUNT(*) AS c FROM excuses WHERE meeting_id=? AND withdrawn_at_utc IS NULL",
            (meeting_id,),
        )
        excused = int(row["c"] if row else 0)
        return max(0, expected - excused), excused

    async def meeting_roster(self, meeting_id: int) -> list[aiosqlite.Row]:
        meeting = await self.db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
        if not meeting:
            raise BusinessError("meeting not found")
        local_date = from_utc_iso(meeting["starts_at_utc"]).astimezone(self.zone).date().isoformat()
        return await self.db.fetchall(
            """SELECT DISTINCT m.*,
                      CASE WHEN f.id IS NULL THEN 0 ELSE 1 END AS is_frozen,
                      e.id AS excuse_id, e.excuse_type, e.is_late, e.emergency_status,
                      e.reason_text, e.withdrawn_at_utc,
                      CASE WHEN o.id IS NULL THEN 0 ELSE 1 END AS online_requested
               FROM members m
               JOIN membership_periods mp ON mp.member_id=m.id
               LEFT JOIN freeze_periods f ON f.member_id=m.id
                    AND f.starts_on<=? AND f.ends_on>=?
                    AND (f.ended_early_at_utc IS NULL OR f.ended_early_at_utc>?)
               LEFT JOIN excuses e ON e.member_id=m.id AND e.meeting_id=?
                    AND e.withdrawn_at_utc IS NULL
               LEFT JOIN online_attendance_requests o ON o.member_id=m.id AND o.meeting_id=?
               WHERE mp.starts_at_utc<=?
                 AND (mp.ends_at_utc IS NULL OR mp.ends_at_utc>?)
               ORDER BY m.display_name COLLATE NOCASE""",
            (
                local_date,
                local_date,
                meeting["starts_at_utc"],
                meeting_id,
                meeting_id,
                meeting["starts_at_utc"],
                meeting["starts_at_utc"],
            ),
        )

    async def set_online_exemption(self, actor_id: int, member_id: int, active: bool) -> None:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        now = to_utc_iso(utc_now())
        if active:
            await self.db.execute(
                """INSERT INTO online_access_exemptions
                   (member_id, active, created_at_utc, created_by_telegram_id)
                   VALUES (?, 1, ?, ?)
                   ON CONFLICT(member_id) DO UPDATE SET active=1, created_at_utc=excluded.created_at_utc,
                   created_by_telegram_id=excluded.created_by_telegram_id,
                   removed_at_utc=NULL, removed_by_telegram_id=NULL""",
                (member_id, now, actor_id),
            )
        else:
            await self.db.execute(
                """UPDATE online_access_exemptions SET active=0, removed_at_utc=?,
                   removed_by_telegram_id=? WHERE member_id=? AND active=1""",
                (now, actor_id, member_id),
            )
        await self.audit(
            actor_id, "online.exemption", "member", str(member_id), None, {"active": active}
        )

    async def request_online_link(self, member_telegram_id: int, meeting_id: int) -> str:
        await self.require_role(member_telegram_id, Role.MEMBER, Role.ADMIN, Role.SUPER_ADMIN)
        member = await self.member_by_telegram_id(member_telegram_id)
        if not member or member["status"] != "active":
            raise PermissionDenied("active member required")
        meeting = await self.db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
        if not meeting or from_utc_iso(meeting["starts_at_utc"]) <= utc_now():
            raise BusinessError("online meeting is unavailable")
        if not meeting["online_url"]:
            raise BusinessError("online link is unavailable")
        if await self.is_frozen_at(int(member["id"]), from_utc_iso(meeting["starts_at_utc"])):
            raise ConflictError("member is frozen")
        excuse = await self.db.fetchone(
            """SELECT 1 FROM excuses WHERE meeting_id=? AND member_id=?
               AND withdrawn_at_utc IS NULL""",
            (meeting_id, member["id"]),
        )
        if excuse:
            raise ConflictError("active excuse must be withdrawn first")
        month_key = from_utc_iso(meeting["starts_at_utc"]).astimezone(self.zone).strftime("%Y-%m")
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            existing = await (
                await conn.execute(
                    "SELECT 1 FROM online_attendance_requests WHERE meeting_id=? AND member_id=?",
                    (meeting_id, member["id"]),
                )
            ).fetchone()
            if existing:
                raise ConflictError("online allowance already used")
            exemption = await (
                await conn.execute(
                    "SELECT 1 FROM online_access_exemptions WHERE member_id=? AND active=1",
                    (member["id"],),
                )
            ).fetchone()
            if not exemption:
                limit = int(await self._setting_tx(conn, "online_monthly_limit", "1"))
                used = await (
                    await conn.execute(
                        """SELECT COUNT(*) c FROM online_attendance_requests
                       WHERE member_id=? AND month_key=? AND exempt_from_limit=0""",
                        (member["id"], month_key),
                    )
                ).fetchone()
                if int(used["c"]) >= limit:
                    raise ConflictError("online monthly allowance exhausted")
            cursor = await conn.execute(
                """INSERT INTO online_attendance_requests
                   (meeting_id, member_id, month_key, requested_at_utc,
                    delivered_url, exempt_from_limit)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    meeting_id,
                    member["id"],
                    month_key,
                    now,
                    meeting["online_url"],
                    int(bool(exemption)),
                ),
            )
            await self._audit_tx(
                conn,
                member_telegram_id,
                "online.request",
                "online_attendance_request",
                str(int(cursor.lastrowid or 0)),
                None,
                {
                    "meeting_id": meeting_id,
                    "member_id": member["id"],
                    "month_key": month_key,
                    "exempt": bool(exemption),
                },
            )
        return str(meeting["online_url"])

    async def submit_excuse(
        self,
        member_telegram_id: int,
        meeting_id: int,
        excuse_type: ExcuseType,
        emergency_claimed: bool,
        submitted_at: datetime | None = None,
        reason_text: str | None = None,
    ) -> DecisionStatus:
        await self.require_role(member_telegram_id, Role.MEMBER, Role.ADMIN, Role.SUPER_ADMIN)
        member = await self.member_by_telegram_id(member_telegram_id)
        if not member or member["status"] != "active":
            raise PermissionDenied("active member record required")
        submitted_at = submitted_at or utc_now()
        meeting = await self.db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
        if not meeting:
            raise BusinessError("meeting not found")
        start = from_utc_iso(meeting["starts_at_utc"])
        if submitted_at >= start:
            raise BusinessError("meeting has already started")
        if await self.is_frozen_at(int(member["id"]), start):
            raise BusinessError("member is frozen for this meeting")
        online = await self.db.fetchone(
            "SELECT 1 FROM online_attendance_requests WHERE meeting_id=? AND member_id=?",
            (meeting_id, member["id"]),
        )
        if online:
            raise ConflictError("online attendance is already confirmed")
        threshold = int(await self.get_setting("excuse_late_threshold_hours", "12"))
        is_late = submitted_at > start - timedelta(hours=threshold)
        reason_text = reason_text.strip() if reason_text else None
        emergency_claimed = bool(emergency_claimed and is_late)
        if excuse_type == ExcuseType.OTHER and not emergency_claimed and not reason_text:
            raise BusinessError("reason is required for a non-emergency other excuse")
        approval_required = await self.get_bool_setting("emergency_approval_required")
        if emergency_claimed and approval_required:
            status = DecisionStatus.PENDING
        elif emergency_claimed:
            status = DecisionStatus.APPROVED
        else:
            status = DecisionStatus.NOT_REQUIRED
        async with self.db.transaction() as conn:
            existing = await (
                await conn.execute(
                    """SELECT id FROM excuses WHERE meeting_id=? AND member_id=?
                       AND withdrawn_at_utc IS NULL""",
                    (meeting_id, member["id"]),
                )
            ).fetchone()
            if existing:
                raise ConflictError("excuse already exists")
            await conn.execute(
                """INSERT INTO excuses
                   (meeting_id, member_id, excuse_type, submitted_at_utc, is_late,
                    emergency_claimed, emergency_status, reason_text)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    meeting_id,
                    member["id"],
                    excuse_type.value,
                    to_utc_iso(submitted_at),
                    int(is_late),
                    int(emergency_claimed),
                    status.value,
                    reason_text,
                ),
            )
        return status

    async def decide_emergency(self, actor_id: int, excuse_id: int, approve: bool) -> None:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            excuse = await (
                await conn.execute("SELECT * FROM excuses WHERE id=?", (excuse_id,))
            ).fetchone()
            if not excuse or excuse["emergency_status"] != DecisionStatus.PENDING:
                raise ConflictError("request was already decided or does not exist")
            decision = DecisionStatus.APPROVED if approve else DecisionStatus.REJECTED
            await conn.execute(
                "UPDATE excuses SET emergency_status=?, decided_at_utc=?, decided_by_telegram_id=? WHERE id=?",
                (decision.value, now, actor_id, excuse_id),
            )
            if not approve:
                amount = int(await self._setting_tx(conn, "late_excuse_fine_cents", "500"))
                await self._upsert_fine_tx(
                    conn,
                    int(excuse["meeting_id"]),
                    int(excuse["member_id"]),
                    FineReason.LATE_EXCUSE,
                    amount,
                    now,
                )
            await self._audit_tx(
                conn,
                actor_id,
                "emergency.decide",
                "excuse",
                str(excuse_id),
                dict(excuse),
                {**dict(excuse), "emergency_status": decision.value},
            )

    async def request_withdrawal(self, member_telegram_id: int, excuse_id: int) -> int:
        member = await self.member_by_telegram_id(member_telegram_id)
        if not member:
            raise PermissionDenied("member not found")
        now = to_utc_iso(utc_now())
        try:
            cursor = await self.db.execute(
                """INSERT INTO withdrawal_requests(excuse_id, requested_at_utc, status)
                   SELECT id, ?, 'pending' FROM excuses
                   WHERE id=? AND member_id=? AND withdrawn_at_utc IS NULL""",
                (now, excuse_id, member["id"]),
            )
        except aiosqlite.IntegrityError as exc:
            raise ConflictError("withdrawal already pending") from exc
        if cursor.rowcount != 1:
            raise BusinessError("active excuse not found")
        return int(cursor.lastrowid or 0)

    async def withdraw_excuse_immediately(self, member_telegram_id: int, excuse_id: int) -> bool:
        member = await self.member_by_telegram_id(member_telegram_id)
        if not member or member["status"] != "active":
            raise PermissionDenied("active member required")
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            excuse = await (
                await conn.execute(
                    """SELECT e.*, mt.status AS meeting_status FROM excuses e
                   JOIN meetings mt ON mt.id=e.meeting_id
                   WHERE e.id=? AND e.member_id=? AND e.withdrawn_at_utc IS NULL""",
                    (excuse_id, member["id"]),
                )
            ).fetchone()
            if not excuse:
                raise BusinessError("active excuse not found")
            if excuse["meeting_status"] == MeetingStatus.FINALIZED:
                await conn.execute(
                    """UPDATE attendance SET status='present', physically_arrived=1,
                       attendance_mode='in_person', absence_count_a=0, absence_count_b=0,
                       updated_at_utc=? WHERE meeting_id=? AND member_id=?""",
                    (now, excuse["meeting_id"], member["id"]),
                )
            paid = await (
                await conn.execute(
                    "SELECT COUNT(*) c FROM fines WHERE meeting_id=? AND member_id=? AND status='paid'",
                    (excuse["meeting_id"], member["id"]),
                )
            ).fetchone()
            await conn.execute(
                "DELETE FROM withdrawal_requests WHERE excuse_id=?", (excuse_id,)
            )
            await conn.execute(
                "DELETE FROM audit_log WHERE entity_type='excuse' AND entity_id=?",
                (str(excuse_id),),
            )
            await conn.execute(
                """DELETE FROM notifications
                   WHERE idempotency_key IN (?, ?)""",
                (f"excuse-submitted:{excuse_id}", f"emergency-request:{excuse_id}"),
            )
            await conn.execute("DELETE FROM excuses WHERE id=?", (excuse_id,))
        return bool(paid["c"])

    async def decide_withdrawal(self, actor_id: int, request_id: int, approve: bool) -> bool:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            request = await (
                await conn.execute(
                    """SELECT wr.*, e.meeting_id, e.member_id, e.withdrawn_at_utc
                   FROM withdrawal_requests wr JOIN excuses e ON e.id=wr.excuse_id WHERE wr.id=?""",
                    (request_id,),
                )
            ).fetchone()
            if not request or request["status"] != "pending":
                raise ConflictError("request was already decided or does not exist")
            decision = "approved" if approve else "rejected"
            if approve:
                await conn.execute(
                    """INSERT INTO attendance
                       (meeting_id, member_id, status, physically_arrived, absence_count_a,
                        absence_count_b, finalized_at_utc, updated_at_utc)
                       VALUES (?, ?, 'present', 1, 0, 0, ?, ?)
                       ON CONFLICT(meeting_id, member_id) DO UPDATE SET status='present',
                       physically_arrived=1, absence_count_a=0, absence_count_b=0, updated_at_utc=excluded.updated_at_utc""",
                    (request["meeting_id"], request["member_id"], now, now),
                )
            else:
                await conn.execute(
                    """UPDATE withdrawal_requests
                       SET status=?, decided_at_utc=?, decided_by_telegram_id=? WHERE id=?""",
                    (decision, now, actor_id, request_id),
                )
            paid = await (
                await conn.execute(
                    """SELECT COUNT(*) c FROM fines WHERE meeting_id=? AND member_id=? AND status='paid'""",
                    (request["meeting_id"], request["member_id"]),
                )
            ).fetchone()
            if approve:
                await conn.execute(
                    "DELETE FROM withdrawal_requests WHERE excuse_id=?",
                    (request["excuse_id"],),
                )
                await conn.execute(
                    "DELETE FROM audit_log WHERE entity_type='excuse' AND entity_id=?",
                    (str(request["excuse_id"]),),
                )
                await conn.execute(
                    """DELETE FROM notifications
                       WHERE idempotency_key IN (?, ?)""",
                    (
                        f"excuse-submitted:{request['excuse_id']}",
                        f"emergency-request:{request['excuse_id']}",
                    ),
                )
                await conn.execute(
                    "DELETE FROM excuses WHERE id=?", (request["excuse_id"],)
                )
            else:
                await self._audit_tx(
                    conn,
                    actor_id,
                    "withdrawal.decide",
                    "withdrawal_request",
                    str(request_id),
                    dict(request),
                    {**dict(request), "status": decision},
                )
        return bool(approve and paid["c"])

    async def report_lateness(
        self, member_telegram_id: int, meeting_id: int, reported_at: datetime | None = None
    ) -> None:
        member = await self.member_by_telegram_id(member_telegram_id)
        if not member or member["status"] != "active":
            raise PermissionDenied("active member required")
        reported_at = reported_at or utc_now()
        meeting = await self.db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
        if not meeting or not meeting["lateness_enabled"]:
            raise BusinessError("lateness feature is disabled")
        existing_excuse = await self.db.fetchone(
            "SELECT 1 FROM excuses WHERE meeting_id=? AND member_id=? AND withdrawn_at_utc IS NULL",
            (meeting_id, member["id"]),
        )
        if existing_excuse:
            raise ConflictError("active excuse takes priority")
        start = from_utc_iso(meeting["starts_at_utc"])
        deadline = start + timedelta(minutes=int(meeting["lateness_grace_minutes"]))
        if reported_at > deadline:
            raise BusinessError("lateness deadline passed")
        try:
            await self.db.execute(
                """INSERT INTO lateness_reports
                   (meeting_id, member_id, reported_at_utc, deadline_at_utc) VALUES (?, ?, ?, ?)""",
                (meeting_id, member["id"], to_utc_iso(reported_at), to_utc_iso(deadline)),
            )
        except aiosqlite.IntegrityError as exc:
            raise ConflictError("lateness already reported") from exc

    async def set_attendance_draft(
        self, actor_id: int, meeting_id: int, member_id: int, draft_status: str
    ) -> None:
        role = await self.require_admin_permission(actor_id, "attendance")
        if draft_status not in {"absent", "late_unreported_arrived", "present"}:
            raise BusinessError("invalid draft status")
        now = to_utc_iso(utc_now())
        await self.db.execute(
            """INSERT INTO attendance_drafts
               (meeting_id, member_id, draft_status, marked_by_telegram_id, updated_at_utc)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(meeting_id, member_id) DO UPDATE SET
               draft_status=excluded.draft_status, marked_by_telegram_id=excluded.marked_by_telegram_id,
               updated_at_utc=excluded.updated_at_utc""",
            (meeting_id, member_id, draft_status, actor_id, now),
        )
        if role == Role.ADMIN:
            await self.audit(
                actor_id,
                "attendance.draft",
                "meeting",
                str(meeting_id),
                None,
                {"member_id": member_id, "draft_status": draft_status},
            )

    async def preview_finalize(self, actor_id: int, meeting_id: int) -> FinalizeSummary:
        await self.require_admin_permission(actor_id, "attendance")
        return await self._calculate_summary(meeting_id)

    async def finalize_meeting(self, actor_id: int, meeting_id: int) -> FinalizeSummary:
        await self.require_admin_permission(actor_id, "attendance")
        now = utc_now()
        async with self.db.transaction() as conn:
            meeting = await (
                await conn.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,))
            ).fetchone()
            if not meeting:
                raise BusinessError("meeting not found")
            if meeting["status"] == MeetingStatus.FINALIZED:
                summary = await self._summary_from_attendance_tx(conn, meeting_id)
                return FinalizeSummary(**summary, already_finalized=True)
            if from_utc_iso(meeting["starts_at_utc"]) > now:
                raise BusinessError("cannot finalize before meeting starts")

            candidates = await self._meeting_candidates_tx(conn, meeting)
            fines = 0
            counts = {"present": 0, "absent": 0, "excused": 0, "frozen": 0}
            timestamp = to_utc_iso(now)
            for member in candidates:
                status, physically_arrived, attendance_mode = await self._resolve_attendance_tx(
                    conn, meeting, member
                )
                a = int(status in COUNT_A)
                b = int(status in COUNT_B)
                await conn.execute(
                    """INSERT INTO attendance
                       (meeting_id, member_id, status, physically_arrived, attendance_mode,
                        absence_count_a, absence_count_b, finalized_at_utc, updated_at_utc)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(meeting_id, member_id) DO UPDATE SET status=excluded.status,
                       physically_arrived=excluded.physically_arrived,
                       attendance_mode=excluded.attendance_mode, absence_count_a=excluded.absence_count_a,
                       absence_count_b=excluded.absence_count_b, updated_at_utc=excluded.updated_at_utc""",
                    (
                        meeting_id,
                        member["id"],
                        status.value,
                        int(physically_arrived),
                        attendance_mode,
                        a,
                        b,
                        timestamp,
                        timestamp,
                    ),
                )
                if status == AttendanceStatus.PRESENT:
                    counts["present"] += 1
                elif status == AttendanceStatus.FROZEN:
                    counts["frozen"] += 1
                elif status in {
                    AttendanceStatus.EXCUSED_ILLNESS,
                    AttendanceStatus.EXCUSED_TRAVEL,
                    AttendanceStatus.EXCUSED_OTHER,
                }:
                    counts["excused"] += 1
                else:
                    counts["absent"] += 1
                if status == AttendanceStatus.ABSENT_UNEXCUSED and await self._upsert_fine_tx(
                    conn,
                    meeting_id,
                    member["id"],
                    FineReason.UNEXCUSED_ABSENCE,
                    int(await self._setting_tx(conn, "unexcused_absence_fine_cents", "1000")),
                    timestamp,
                ):
                    fines += 1
                excuse = await (
                    await conn.execute(
                        """SELECT * FROM excuses WHERE meeting_id=? AND member_id=? AND withdrawn_at_utc IS NULL""",
                        (meeting_id, member["id"]),
                    )
                ).fetchone()
                if (
                    excuse
                    and excuse["is_late"]
                    and excuse["emergency_status"]
                    in {DecisionStatus.NOT_REQUIRED, DecisionStatus.REJECTED}
                    and await self._upsert_fine_tx(
                        conn,
                        meeting_id,
                        member["id"],
                        FineReason.LATE_EXCUSE,
                        int(await self._setting_tx(conn, "late_excuse_fine_cents", "500")),
                        timestamp,
                    )
                ):
                    fines += 1
            await conn.execute(
                "UPDATE meetings SET status='finalized', finalized_at_utc=?, finalized_by_telegram_id=?, updated_at_utc=? WHERE id=?",
                (timestamp, actor_id, timestamp, meeting_id),
            )
            await self._audit_tx(
                conn,
                actor_id,
                "meeting.finalize",
                "meeting",
                str(meeting_id),
                dict(meeting),
                {**dict(meeting), "status": "finalized"},
            )
        # Re-evaluation happens outside the transaction and is idempotent.
        for member in candidates:
            await self.ensure_eligibility_alert_rows(int(member["id"]))
        return FinalizeSummary(**counts, fines=fines)

    async def _calculate_summary(self, meeting_id: int) -> FinalizeSummary:
        meeting = await self.db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
        if not meeting:
            raise BusinessError("meeting not found")
        if meeting["status"] == MeetingStatus.FINALIZED:
            rows = await self.db.fetchall(
                "SELECT status FROM attendance WHERE meeting_id=?", (meeting_id,)
            )
            values = self._count_statuses([AttendanceStatus(r["status"]) for r in rows])
            fines = await self.db.fetchone(
                "SELECT COUNT(*) c FROM fines WHERE meeting_id=?", (meeting_id,)
            )
            return FinalizeSummary(**values, fines=int(fines["c"]), already_finalized=True)
        async with self.db.transaction(immediate=False) as conn:
            candidates = await self._meeting_candidates_tx(conn, meeting)
            statuses = [
                (await self._resolve_attendance_tx(conn, meeting, m))[0] for m in candidates
            ]
        values = self._count_statuses(statuses)
        fine_count = sum(s == AttendanceStatus.ABSENT_UNEXCUSED for s in statuses)
        excuses = await self.db.fetchall(
            "SELECT is_late, emergency_status FROM excuses WHERE meeting_id=? AND withdrawn_at_utc IS NULL",
            (meeting_id,),
        )
        fine_count += sum(
            e["is_late"] and e["emergency_status"] in {"not_required", "rejected"} for e in excuses
        )
        return FinalizeSummary(**values, fines=fine_count)

    async def eligibility(self, member_id: int) -> Eligibility:
        meetings = await self.db.fetchall(
            "SELECT id FROM meetings WHERE status='finalized' ORDER BY starts_at_utc DESC LIMIT 4"
        )
        ids = tuple(int(m["id"]) for m in reversed(meetings))
        if not ids:
            return Eligibility(member_id, 0, 0, ())
        placeholders = ",".join("?" for _ in ids)
        rows = await self.db.fetchall(
            f"SELECT absence_count_a, absence_count_b FROM attendance WHERE member_id=? AND meeting_id IN ({placeholders})",
            (member_id, *ids),
        )
        return Eligibility(
            member_id,
            sum(int(r["absence_count_a"]) for r in rows),
            sum(int(r["absence_count_b"]) for r in rows),
            ids,
        )

    async def eligibility_watchlist(self) -> list[EligibilityRisk]:
        members = await self.db.fetchall(
            "SELECT id, display_name FROM members WHERE status='active'"
        )
        watchlist: list[EligibilityRisk] = []
        for member in members:
            result = await self.eligibility(int(member["id"]))
            if result.count_a < 2 and result.count_b < 1:
                continue
            watchlist.append(
                EligibilityRisk(
                    member_id=int(member["id"]),
                    display_name=member["display_name"],
                    count_a=result.count_a,
                    count_b=result.count_b,
                )
            )
        watchlist.sort(
            key=lambda item: (
                not item.eligible,
                -item.severity,
                -item.count_b,
                -item.count_a,
                item.display_name.casefold(),
            )
        )
        return watchlist

    async def ensure_eligibility_alert_rows(self, member_id: int) -> list[tuple[str, int]]:
        result = await self.eligibility(member_id)
        alerts: list[tuple[str, int]] = []
        for rule, value, thresholds in (
            ("A", result.count_a, {2, 3}),
            ("B", result.count_b, {1, 2}),
        ):
            if value not in thresholds:
                continue
            try:
                await self.db.execute(
                    """INSERT INTO eligibility_alerts
                       (member_id, window_fingerprint, rule_name, count_value, sent_at_utc)
                       VALUES (?, ?, ?, ?, ?)""",
                    (member_id, result.fingerprint, rule, value, to_utc_iso(utc_now())),
                )
            except aiosqlite.IntegrityError:
                continue
            alerts.append((rule, value))
        return alerts

    async def freeze_member(
        self, actor_id: int, member_id: int, starts_on: date, ends_on: date
    ) -> int:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        if starts_on > ends_on:
            raise BusinessError("freeze start must be before or equal to end")
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            member = await (
                await conn.execute(
                    "SELECT 1 FROM members WHERE id=? AND status='active'", (member_id,)
                )
            ).fetchone()
            if not member:
                raise BusinessError("active member required")
            cursor = await conn.execute(
                """INSERT INTO freeze_periods
                   (member_id, starts_on, ends_on, created_at_utc, created_by_telegram_id)
                   VALUES (?, ?, ?, ?, ?)""",
                (member_id, starts_on.isoformat(), ends_on.isoformat(), now, actor_id),
            )
            freeze_id = int(cursor.lastrowid or 0)
            await self._audit_tx(
                conn,
                actor_id,
                "member.freeze",
                "freeze_period",
                str(freeze_id),
                None,
                {
                    "member_id": member_id,
                    "starts_on": starts_on.isoformat(),
                    "ends_on": ends_on.isoformat(),
                },
            )
        return freeze_id

    async def is_frozen_at(self, member_id: int, instant: datetime) -> bool:
        local_date = instant.astimezone(self.zone).date().isoformat()
        row = await self.db.fetchone(
            """SELECT 1 FROM freeze_periods WHERE member_id=? AND starts_on<=? AND ends_on>=?
               AND (ended_early_at_utc IS NULL OR ended_early_at_utc>?) LIMIT 1""",
            (member_id, local_date, local_date, to_utc_iso(instant)),
        )
        return bool(row)

    async def end_freeze_early(self, actor_id: int, freeze_id: int) -> None:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        now = to_utc_iso(utc_now())
        await self.db.execute(
            "UPDATE freeze_periods SET ended_early_at_utc=? WHERE id=? AND ended_early_at_utc IS NULL",
            (now, freeze_id),
        )
        await self.audit(
            actor_id,
            "freeze.end_early",
            "freeze_period",
            str(freeze_id),
            None,
            {"ended_early_at_utc": now},
        )

    async def attendance_history(self, member_id: int, limit: int = 4) -> list[aiosqlite.Row]:
        return await self.db.fetchall(
            """SELECT a.*, m.title, m.content, m.starts_at_utc FROM attendance a
               JOIN meetings m ON m.id=a.meeting_id WHERE a.member_id=?
               ORDER BY m.starts_at_utc DESC LIMIT ?""",
            (member_id, limit),
        )

    async def member_fines(self, member_id: int) -> list[aiosqlite.Row]:
        return await self.db.fetchall(
            """SELECT f.*, m.title, m.starts_at_utc, fp.paid_at_utc FROM fines f
               JOIN meetings m ON m.id=f.meeting_id
               LEFT JOIN fine_payments fp ON fp.fine_id=f.id
               WHERE f.member_id=? ORDER BY m.starts_at_utc DESC""",
            (member_id,),
        )

    async def record_payment(self, actor_id: int, fine_id: int, note: str | None = None) -> None:
        await self.require_admin_permission(actor_id, "finance")
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            fine = await (
                await conn.execute("SELECT * FROM fines WHERE id=?", (fine_id,))
            ).fetchone()
            if not fine or fine["status"] != "unpaid":
                raise ConflictError("fine is not unpaid")
            await conn.execute(
                "INSERT INTO fine_payments(fine_id, amount_cents, paid_at_utc, recorded_by_telegram_id, note) VALUES (?, ?, ?, ?, ?)",
                (fine_id, fine["amount_cents"], now, actor_id, note),
            )
            await conn.execute(
                "UPDATE fines SET status='paid', updated_at_utc=? WHERE id=?", (now, fine_id)
            )
            await self._audit_tx(
                conn,
                actor_id,
                "fine.pay",
                "fine",
                str(fine_id),
                dict(fine),
                {**dict(fine), "status": "paid"},
                note,
            )

    async def waive_fine(self, actor_id: int, fine_id: int, reason: str) -> None:
        await self.require_admin_permission(actor_id, "finance")
        reason = reason.strip()
        if not reason:
            raise BusinessError("waiver reason is required")
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            fine = await (
                await conn.execute("SELECT * FROM fines WHERE id=?", (fine_id,))
            ).fetchone()
            if not fine or fine["status"] != "unpaid":
                raise ConflictError("only an unpaid fine can be waived")
            await conn.execute(
                "UPDATE fines SET status='waived', waived_reason=?, updated_at_utc=? WHERE id=?",
                (reason, now, fine_id),
            )
            await self._audit_tx(
                conn,
                actor_id,
                "fine.waive",
                "fine",
                str(fine_id),
                dict(fine),
                {**dict(fine), "status": "waived", "waived_reason": reason},
                reason,
            )

    async def adjust_unpaid_fine(
        self, actor_id: int, fine_id: int, amount_cents: int, reason: str
    ) -> None:
        await self.require_admin_permission(actor_id, "finance")
        reason = reason.strip()
        if amount_cents < 0 or not reason:
            raise BusinessError("amount and reason are required")
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            fine = await (
                await conn.execute("SELECT * FROM fines WHERE id=?", (fine_id,))
            ).fetchone()
            if not fine or fine["status"] != "unpaid":
                raise ConflictError(
                    "paid fines require an explicit external settlement; they are not changed"
                )
            await conn.execute(
                "UPDATE fines SET amount_cents=?, updated_at_utc=? WHERE id=?",
                (amount_cents, now, fine_id),
            )
            await self._audit_tx(
                conn,
                actor_id,
                "fine.adjust",
                "fine",
                str(fine_id),
                dict(fine),
                {**dict(fine), "amount_cents": amount_cents},
                reason,
            )

    async def record_paid_fine_settlement(
        self, actor_id: int, fine_id: int, settlement_type: str, reason: str
    ) -> None:
        """Record, but never execute, a full refund or accounting credit decision."""
        await self.require_admin_permission(actor_id, "finance")
        if settlement_type not in {"refund_recorded", "credit_recorded"}:
            raise BusinessError("invalid settlement type")
        reason = reason.strip()
        if not reason:
            raise BusinessError("settlement reason is required")
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            fine = await (
                await conn.execute("SELECT * FROM fines WHERE id=?", (fine_id,))
            ).fetchone()
            if not fine or fine["status"] != "paid":
                raise ConflictError("only a paid fine can receive a settlement record")
            try:
                cursor = await conn.execute(
                    """INSERT INTO financial_settlements
                       (fine_id, settlement_type, amount_cents, reason, created_at_utc, created_by_telegram_id)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (fine_id, settlement_type, fine["amount_cents"], reason, now, actor_id),
                )
            except aiosqlite.IntegrityError as exc:
                raise ConflictError("this fine already has a settlement record") from exc
            settlement_id = int(cursor.lastrowid or 0)
            await self._audit_tx(
                conn,
                actor_id,
                "fine.settlement_record",
                "financial_settlement",
                str(settlement_id),
                None,
                {
                    "fine_id": fine_id,
                    "settlement_type": settlement_type,
                    "amount_cents": fine["amount_cents"],
                    "reason": reason,
                },
                reason,
            )

    async def reopen_waived_fine(self, actor_id: int, fine_id: int) -> None:
        """Cancel an exemption and restore the fine to its full stored value."""
        await self.require_admin_permission(actor_id, "finance")
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            fine = await (
                await conn.execute("SELECT * FROM fines WHERE id=?", (fine_id,))
            ).fetchone()
            if not fine or fine["status"] != "waived":
                raise ConflictError("only a waived fine can be reopened")
            await conn.execute(
                """UPDATE fines SET status='unpaid',
                   amount_cents=COALESCE(original_amount_cents, amount_cents),
                   waived_reason=NULL, updated_at_utc=? WHERE id=?""",
                (now, fine_id),
            )
            await self._audit_tx(
                conn,
                actor_id,
                "fine.reopen",
                "fine",
                str(fine_id),
                dict(fine),
                {
                    **dict(fine),
                    "status": "unpaid",
                    "amount_cents": fine["original_amount_cents"] or fine["amount_cents"],
                    "waived_reason": None,
                },
            )

    async def correct_attendance(
        self,
        actor_id: int,
        meeting_id: int,
        member_id: int,
        status: AttendanceStatus,
        reason: str,
        *,
        physically_arrived: bool = False,
    ) -> bool:
        """Correct a finalized record without silently changing its financial history.

        Returns True when paid fines exist and require an explicit financial settlement.
        """
        await self.require_admin_permission(actor_id, "attendance")
        reason = reason.strip()
        if not reason:
            raise BusinessError("correction reason is required")
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            meeting = await (
                await conn.execute("SELECT status FROM meetings WHERE id=?", (meeting_id,))
            ).fetchone()
            if not meeting or meeting["status"] != MeetingStatus.FINALIZED:
                raise BusinessError("only finalized attendance can be corrected")
            before = await (
                await conn.execute(
                    "SELECT * FROM attendance WHERE meeting_id=? AND member_id=?",
                    (meeting_id, member_id),
                )
            ).fetchone()
            if not before:
                raise BusinessError("attendance record not found")
            a = int(status in COUNT_A)
            b = int(status in COUNT_B)
            await conn.execute(
                """UPDATE attendance SET status=?, physically_arrived=?, attendance_mode='in_person',
                   absence_count_a=?, absence_count_b=?, updated_at_utc=?
                   WHERE meeting_id=? AND member_id=?""",
                (status.value, int(physically_arrived), a, b, now, meeting_id, member_id),
            )
            excuse_type = {
                AttendanceStatus.EXCUSED_ILLNESS: ExcuseType.ILLNESS,
                AttendanceStatus.EXCUSED_TRAVEL: ExcuseType.TRAVEL,
                AttendanceStatus.EXCUSED_OTHER: ExcuseType.OTHER,
            }.get(status)
            active_excuse = await (
                await conn.execute(
                    """SELECT * FROM excuses WHERE meeting_id=? AND member_id=?
                   AND withdrawn_at_utc IS NULL""",
                    (meeting_id, member_id),
                )
            ).fetchone()
            if excuse_type and active_excuse:
                await conn.execute(
                    "UPDATE excuses SET excuse_type=? WHERE id=?",
                    (excuse_type.value, active_excuse["id"]),
                )
            elif excuse_type:
                await conn.execute(
                    """INSERT INTO excuses
                       (meeting_id, member_id, excuse_type, submitted_at_utc, is_late,
                        emergency_claimed, emergency_status)
                       VALUES (?, ?, ?, ?, 0, 0, 'not_required')""",
                    (meeting_id, member_id, excuse_type.value, now),
                )
            elif active_excuse:
                await conn.execute(
                    "DELETE FROM withdrawal_requests WHERE excuse_id=?",
                    (active_excuse["id"],),
                )
                await conn.execute(
                    "DELETE FROM audit_log WHERE entity_type='excuse' AND entity_id=?",
                    (str(active_excuse["id"]),),
                )
                await conn.execute(
                    """DELETE FROM notifications
                       WHERE idempotency_key IN (?, ?)""",
                    (
                        f"excuse-submitted:{active_excuse['id']}",
                        f"emergency-request:{active_excuse['id']}",
                    ),
                )
                await conn.execute(
                    "DELETE FROM excuses WHERE id=?", (active_excuse["id"],)
                )
            paid = await (
                await conn.execute(
                    "SELECT COUNT(*) c FROM fines WHERE meeting_id=? AND member_id=? AND status='paid'",
                    (meeting_id, member_id),
                )
            ).fetchone()
            await self._audit_tx(
                conn,
                actor_id,
                "attendance.correct",
                "attendance",
                f"{meeting_id}:{member_id}",
                dict(before),
                {
                    **dict(before),
                    "status": status.value,
                    "absence_count_a": a,
                    "absence_count_b": b,
                    "physically_arrived": int(physically_arrived),
                },
                reason,
            )
        await self.ensure_eligibility_alert_rows(member_id)
        return bool(paid["c"])

    async def get_setting(self, key: str, default: str | None = None) -> str:
        row = await self.db.fetchone("SELECT value FROM settings WHERE key=?", (key,))
        if row:
            return str(row["value"])
        if default is None:
            raise BusinessError(f"unknown setting: {key}")
        return default

    async def get_bool_setting(self, key: str) -> bool:
        return (await self.get_setting(key, "false")).lower() == "true"

    async def set_setting(self, actor_id: int, key: str, value: str) -> None:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        editable = {
            "emergency_approval_required",
            "lateness_enabled",
            "lateness_grace_minutes",
            "late_excuse_fine_cents",
            "unexcused_absence_fine_cents",
            "excuse_late_threshold_hours",
            "online_monthly_limit",
        }
        if key not in editable:
            raise BusinessError("setting is not editable")
        if (key.endswith("enabled") or key == "emergency_approval_required") and value not in {
            "true",
            "false",
        }:
            raise BusinessError("boolean setting must be true or false")
        if key == "lateness_grace_minutes" and (not value.isdigit() or not 1 <= int(value) <= 180):
            raise BusinessError("grace minutes must be between 1 and 180")
        if key in {"late_excuse_fine_cents", "unexcused_absence_fine_cents"} and (
            not value.isdigit() or not 0 <= int(value) <= 1_000_000
        ):
            raise BusinessError("fine value must be a non-negative integer")
        if key == "excuse_late_threshold_hours" and (
            not value.isdigit() or not 1 <= int(value) <= 168
        ):
            raise BusinessError("late threshold must be between 1 and 168 hours")
        if key == "online_monthly_limit" and (not value.isdigit() or not 1 <= int(value) <= 100):
            raise BusinessError("online monthly limit must be between 1 and 100")
        now = to_utc_iso(utc_now())
        await self.db.execute(
            """INSERT INTO settings(key, value, updated_at_utc, updated_by_telegram_id)
               VALUES (?, ?, ?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,
               updated_at_utc=excluded.updated_at_utc, updated_by_telegram_id=excluded.updated_by_telegram_id""",
            (key, value, now, actor_id),
        )
        await self.audit(actor_id, "setting.update", "setting", key, None, {"value": value})

    async def render_text(self, key: str, **values: Any) -> str:
        row = await self.db.fetchone(
            "SELECT value, allowed_variables_json FROM text_templates WHERE key=?", (key,)
        )
        if not row:
            raise BusinessError(f"unknown template: {key}")
        allowed = set(json.loads(row["allowed_variables_json"]))
        if set(values) != allowed:
            missing = allowed - set(values)
            extra = set(values) - allowed
            raise BusinessError(f"template variables mismatch; missing={missing}, extra={extra}")
        return str(row["value"]).format_map(values)

    async def update_text(self, actor_id: int, key: str, value: str) -> None:
        await self.require_role(actor_id, Role.SUPER_ADMIN)
        row = await self.db.fetchone("SELECT * FROM text_templates WHERE key=?", (key,))
        if not row:
            raise BusinessError("template not found")
        allowed = set(json.loads(row["allowed_variables_json"]))
        fields = {name for _, name, _, _ in string.Formatter().parse(value) if name}
        if fields != allowed:
            raise BusinessError(f"template must use exactly these variables: {sorted(allowed)}")
        now = to_utc_iso(utc_now())
        async with self.db.transaction() as conn:
            await conn.execute(
                "UPDATE text_templates SET value=?, updated_at_utc=?, updated_by_telegram_id=? WHERE key=?",
                (value, now, actor_id, key),
            )
            await conn.execute(
                """INSERT INTO text_template_history
                   (template_key, old_value, new_value, changed_at_utc, changed_by_telegram_id)
                   VALUES (?, ?, ?, ?, ?)""",
                (key, row["value"], value, now, actor_id),
            )
            await self._audit_tx(
                conn,
                actor_id,
                "text.update",
                "text_template",
                key,
                {"value": row["value"]},
                {"value": value},
            )

    async def restore_text(self, actor_id: int, key: str) -> None:
        if key not in DEFAULT_TEMPLATES:
            raise BusinessError("template not found")
        await self.update_text(actor_id, key, DEFAULT_TEMPLATES[key].value)

    async def audit(
        self,
        actor_id: int,
        action: str,
        entity_type: str,
        entity_id: str | None,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        reason: str | None = None,
    ) -> None:
        async with self.db.transaction() as conn:
            await self._audit_tx(
                conn, actor_id, action, entity_type, entity_id, before, after, reason
            )

    async def _resolve_attendance_tx(
        self, conn: aiosqlite.Connection, meeting: aiosqlite.Row, member: aiosqlite.Row
    ) -> tuple[AttendanceStatus, bool, str]:
        local_date = from_utc_iso(meeting["starts_at_utc"]).astimezone(self.zone).date().isoformat()
        frozen = await (
            await conn.execute(
                """SELECT 1 FROM freeze_periods WHERE member_id=? AND starts_on<=? AND ends_on>=?
               AND (ended_early_at_utc IS NULL OR ended_early_at_utc>?) LIMIT 1""",
                (member["id"], local_date, local_date, meeting["starts_at_utc"]),
            )
        ).fetchone()
        if frozen:
            return AttendanceStatus.FROZEN, False, "in_person"
        online = await (
            await conn.execute(
                "SELECT 1 FROM online_attendance_requests WHERE meeting_id=? AND member_id=?",
                (meeting["id"], member["id"]),
            )
        ).fetchone()
        if online:
            return AttendanceStatus.PRESENT, True, "online"
        excuse = await (
            await conn.execute(
                "SELECT * FROM excuses WHERE meeting_id=? AND member_id=? AND withdrawn_at_utc IS NULL",
                (meeting["id"], member["id"]),
            )
        ).fetchone()
        if excuse:
            draft = await (
                await conn.execute(
                    "SELECT draft_status FROM attendance_drafts WHERE meeting_id=? AND member_id=?",
                    (meeting["id"], member["id"]),
                )
            ).fetchone()
            if excuse["emergency_status"] == DecisionStatus.PENDING and not (
                draft and draft["draft_status"] == "absent"
            ):
                return AttendanceStatus.PRESENT, True, "in_person"
            return (
                AttendanceStatus(f"excused_{excuse['excuse_type']}"),
                bool(draft and draft["draft_status"] == "present"),
                "in_person",
            )
        draft = await (
            await conn.execute(
                "SELECT draft_status FROM attendance_drafts WHERE meeting_id=? AND member_id=?",
                (meeting["id"], member["id"]),
            )
        ).fetchone()
        late_report = await (
            await conn.execute(
                "SELECT 1 FROM lateness_reports WHERE meeting_id=? AND member_id=?",
                (meeting["id"], member["id"]),
            )
        ).fetchone()
        if draft and draft["draft_status"] == "late_unreported_arrived":
            return AttendanceStatus.LATE_UNREPORTED_ARRIVED, True, "in_person"
        if draft and draft["draft_status"] == "absent":
            if late_report:
                return AttendanceStatus.LATE_REPORTED_NO_SHOW, False, "in_person"
            return AttendanceStatus.ABSENT_UNEXCUSED, False, "in_person"
        return AttendanceStatus.PRESENT, True, "in_person"

    async def _meeting_candidates_tx(
        self, conn: aiosqlite.Connection, meeting: aiosqlite.Row
    ) -> list[aiosqlite.Row]:
        cursor = await conn.execute(
            """SELECT DISTINCT m.* FROM members m
               JOIN membership_periods mp ON mp.member_id=m.id
               WHERE mp.starts_at_utc<=?
                 AND (mp.ends_at_utc IS NULL OR mp.ends_at_utc>?)
               ORDER BY m.id""",
            (meeting["starts_at_utc"], meeting["starts_at_utc"]),
        )
        return list(await cursor.fetchall())

    async def _summary_from_attendance_tx(
        self, conn: aiosqlite.Connection, meeting_id: int
    ) -> dict[str, int]:
        rows = await (
            await conn.execute("SELECT status FROM attendance WHERE meeting_id=?", (meeting_id,))
        ).fetchall()
        counts = self._count_statuses([AttendanceStatus(r["status"]) for r in rows])
        fines = await (
            await conn.execute("SELECT COUNT(*) c FROM fines WHERE meeting_id=?", (meeting_id,))
        ).fetchone()
        return {**counts, "fines": int(fines["c"])}

    @staticmethod
    def _count_statuses(statuses: list[AttendanceStatus]) -> dict[str, int]:
        return {
            "present": sum(s == AttendanceStatus.PRESENT for s in statuses),
            "absent": sum(
                s
                in {
                    AttendanceStatus.ABSENT_UNEXCUSED,
                    AttendanceStatus.LATE_REPORTED_NO_SHOW,
                    AttendanceStatus.LATE_UNREPORTED_ARRIVED,
                }
                for s in statuses
            ),
            "excused": sum(
                s
                in {
                    AttendanceStatus.EXCUSED_ILLNESS,
                    AttendanceStatus.EXCUSED_TRAVEL,
                    AttendanceStatus.EXCUSED_OTHER,
                }
                for s in statuses
            ),
            "frozen": sum(s == AttendanceStatus.FROZEN for s in statuses),
        }

    async def _upsert_fine_tx(
        self,
        conn: aiosqlite.Connection,
        meeting_id: int,
        member_id: int,
        reason: FineReason,
        amount_cents: int,
        now: str,
    ) -> bool:
        cursor = await conn.execute(
            """INSERT OR IGNORE INTO fines
               (meeting_id, member_id, reason, amount_cents, original_amount_cents,
                status, created_at_utc, updated_at_utc)
               VALUES (?, ?, ?, ?, ?, 'unpaid', ?, ?)""",
            (meeting_id, member_id, reason.value, amount_cents, amount_cents, now, now),
        )
        return cursor.rowcount == 1

    async def _schedule_meeting_jobs_tx(
        self, conn: aiosqlite.Connection, meeting_id: int, starts_at: datetime
    ) -> None:
        reminder_at = starts_at - timedelta(hours=24)
        if reminder_at > utc_now():
            await conn.execute(
                """INSERT OR REPLACE INTO scheduled_jobs
                   (job_key, job_type, run_at_utc, payload_json, status)
                   VALUES (?, 'meeting_reminder', ?, ?, 'pending')""",
                (
                    f"meeting:{meeting_id}:reminder:{to_utc_iso(starts_at)}",
                    to_utc_iso(reminder_at),
                    json.dumps({"meeting_id": meeting_id}),
                ),
            )

    async def _setting_tx(self, conn: aiosqlite.Connection, key: str, default: str) -> str:
        row = await (
            await conn.execute("SELECT value FROM settings WHERE key=?", (key,))
        ).fetchone()
        return str(row["value"]) if row else default

    async def _audit_tx(
        self,
        conn: aiosqlite.Connection,
        actor_id: int,
        action: str,
        entity_type: str,
        entity_id: str | None,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        reason: str | None = None,
    ) -> None:
        await conn.execute(
            """INSERT INTO audit_log
               (actor_telegram_id, action, entity_type, entity_id, before_json, after_json, reason, created_at_utc)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                actor_id,
                action,
                entity_type,
                entity_id,
                json.dumps(before, ensure_ascii=False, default=str) if before is not None else None,
                json.dumps(after, ensure_ascii=False, default=str) if after is not None else None,
                reason,
                to_utc_iso(utc_now()),
            ),
        )
