from __future__ import annotations

import json
import logging

from telegram.ext import Application, ContextTypes

from .business import BusinessService
from .database import Database
from .notifications import NotificationService
from .time_utils import from_utc_iso, to_utc_iso, utc_now

logger = logging.getLogger(__name__)


class SchedulerService:
    def __init__(
        self,
        db: Database,
        business: BusinessService,
        notifications: NotificationService,
    ) -> None:
        self.db = db
        self.business = business
        self.notifications = notifications

    def install(self, application: Application) -> None:
        if application.job_queue is None:
            raise RuntimeError("python-telegram-bot job-queue extra is required")
        application.job_queue.run_repeating(
            self._tick, interval=15, first=1, name="persistent-job-tick"
        )
        application.job_queue.run_repeating(
            self._notification_tick, interval=5, first=2, name="notification-tick"
        )

    async def recover(self) -> None:
        # A process may have died while a job was marked running. Return it to pending.
        await self.db.execute("UPDATE scheduled_jobs SET status='pending' WHERE status='running'")
        await self.db.execute("UPDATE notifications SET status='pending' WHERE status='sending'")
        await self._enqueue_due_freeze_notifications()

    async def _tick(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        rows = await self.db.fetchall(
            """SELECT * FROM scheduled_jobs WHERE status='pending' AND run_at_utc<=?
               ORDER BY run_at_utc LIMIT 20""",
            (to_utc_iso(utc_now()),),
        )
        for row in rows:
            claimed = await self.db.execute(
                "UPDATE scheduled_jobs SET status='running' WHERE id=? AND status='pending'",
                (row["id"],),
            )
            if claimed.rowcount != 1:
                continue
            try:
                await self._run_job(row)
            except Exception as exc:
                logger.exception("Scheduled job %s failed", row["job_key"])
                await self.db.execute(
                    "UPDATE scheduled_jobs SET status='failed', last_error=? WHERE id=?",
                    (f"{type(exc).__name__}: {exc}"[:1000], row["id"]),
                )
            else:
                await self.db.execute(
                    "UPDATE scheduled_jobs SET status='completed', completed_at_utc=? WHERE id=?",
                    (to_utc_iso(utc_now()), row["id"]),
                )
        await self._enqueue_due_freeze_notifications()

    async def _notification_tick(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.notifications.process_due()

    async def _run_job(self, row) -> None:
        payload = json.loads(row["payload_json"])
        if row["job_type"] == "meeting_reminder":
            await self._meeting_reminder(int(payload["meeting_id"]), str(row["job_key"]))
            return
        raise ValueError(f"Unknown scheduled job type: {row['job_type']}")

    async def _meeting_reminder(self, meeting_id: int, job_key: str) -> None:
        meeting = await self.db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
        if not meeting or from_utc_iso(meeting["starts_at_utc"]) <= utc_now():
            return
        members = await self.business.expected_members(meeting_id)
        text = await self.business.render_text("meeting.reminder", meeting_title=meeting["title"])
        for member in members:
            excuse = await self.db.fetchone(
                "SELECT 1 FROM excuses WHERE meeting_id=? AND member_id=? AND withdrawn_at_utc IS NULL",
                (meeting_id, member["id"]),
            )
            if excuse:
                continue
            await self.notifications.enqueue(
                f"{job_key}:member:{member['id']}",
                int(member["telegram_id"]),
                "meeting_reminder",
                text,
            )

    async def _enqueue_due_freeze_notifications(self) -> None:
        local_today = utc_now().astimezone(self.business.zone).date()
        rows = await self.db.fetchall(
            """SELECT f.id, f.member_id, f.ends_on, m.telegram_id
               FROM freeze_periods f JOIN members m ON m.id=f.member_id
               WHERE f.ended_early_at_utc IS NULL AND f.ends_on < ?""",
            (local_today.isoformat(),),
        )
        text = await self.business.render_text("freeze.ended")
        for row in rows:
            await self.notifications.enqueue(
                f"freeze-ended:{row['id']}:{row['ends_on']}",
                int(row["telegram_id"]),
                "freeze_ended",
                text,
            )
