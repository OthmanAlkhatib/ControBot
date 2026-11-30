from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from telegram import Bot, ReplyKeyboardMarkup
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError, TimedOut

from .database import Database
from .time_utils import to_utc_iso, utc_now

logger = logging.getLogger(__name__)


class NotificationService:
    def __init__(
        self,
        db: Database,
        bot: Bot,
        super_admin_id: int,
        max_retries: int = 3,
        template_renderer: Callable[..., Awaitable[str]] | None = None,
    ) -> None:
        self.db = db
        self.bot = bot
        self.super_admin_id = super_admin_id
        self.max_retries = max_retries
        self.template_renderer = template_renderer
        self._worker_lock = asyncio.Lock()

    async def enqueue(
        self,
        idempotency_key: str,
        recipient_telegram_id: int,
        notification_type: str,
        text: str,
        *,
        reply_keyboard: list[list[str]] | None = None,
        available_at=None,
    ) -> bool:
        payload: dict[str, Any] = {"text": text}
        if reply_keyboard:
            payload["reply_keyboard"] = reply_keyboard
        now = utc_now()
        cursor = await self.db.execute(
            """INSERT OR IGNORE INTO notifications
               (idempotency_key, recipient_telegram_id, notification_type, payload_json,
                status, attempts, available_at_utc, created_at_utc)
               VALUES (?, ?, ?, ?, 'pending', 0, ?, ?)""",
            (
                idempotency_key,
                recipient_telegram_id,
                notification_type,
                json.dumps(payload, ensure_ascii=False),
                to_utc_iso(available_at or now),
                to_utc_iso(now),
            ),
        )
        return cursor.rowcount == 1

    async def process_due(self, limit: int = 50) -> int:
        if self._worker_lock.locked():
            return 0
        async with self._worker_lock:
            rows = await self.db.fetchall(
                """SELECT * FROM notifications
                   WHERE status='pending' AND available_at_utc<=?
                   ORDER BY id LIMIT ?""",
                (to_utc_iso(utc_now()), limit),
            )
            for row in rows:
                await self._deliver(row)
            return len(rows)

    async def _deliver(self, row) -> None:
        notification_id = int(row["id"])
        claimed = await self.db.execute(
            "UPDATE notifications SET status='sending', attempts=attempts+1 WHERE id=? AND status='pending'",
            (notification_id,),
        )
        if claimed.rowcount != 1:
            return
        payload = json.loads(row["payload_json"])
        markup = None
        if payload.get("reply_keyboard"):
            markup = ReplyKeyboardMarkup(
                payload["reply_keyboard"], resize_keyboard=True, is_persistent=False
            )
        attempted_at = to_utc_iso(utc_now())
        try:
            await self.bot.send_message(
                chat_id=int(row["recipient_telegram_id"]),
                text=payload["text"],
                reply_markup=markup,
            )
        except Forbidden as exc:
            await self._record_failure(row, exc, permanent=True, attempted_at=attempted_at)
        except BadRequest as exc:
            permanent = (
                "chat not found" in str(exc).lower() or "user is deactivated" in str(exc).lower()
            )
            await self._record_failure(row, exc, permanent=permanent, attempted_at=attempted_at)
        except RetryAfter as exc:
            retry_after = float(
                exc.retry_after.total_seconds()
                if hasattr(exc.retry_after, "total_seconds")
                else exc.retry_after
            )
            await self._record_failure(
                row, exc, permanent=False, attempted_at=attempted_at, delay=max(1, retry_after)
            )
        except (TimedOut, NetworkError) as exc:
            await self._record_failure(row, exc, permanent=False, attempted_at=attempted_at)
        except TelegramError as exc:
            await self._record_failure(row, exc, permanent=False, attempted_at=attempted_at)
        else:
            async with self.db.transaction() as conn:
                if str(row["idempotency_key"]).startswith("excuse-withdrawn:"):
                    await conn.execute("DELETE FROM notifications WHERE id=?", (notification_id,))
                else:
                    await conn.execute(
                        """UPDATE notifications
                           SET status='sent', sent_at_utc=?, last_error=NULL WHERE id=?""",
                        (attempted_at, notification_id),
                    )
                    await conn.execute(
                        """INSERT INTO delivery_attempts
                           (notification_id, attempted_at_utc, success, permanent_failure)
                           VALUES (?, ?, 1, 0)""",
                        (notification_id, attempted_at),
                    )

    async def _record_failure(
        self, row, exc: Exception, *, permanent: bool, attempted_at: str, delay: float | None = None
    ) -> None:
        notification_id = int(row["id"])
        attempts = int(row["attempts"]) + 1
        error = f"{type(exc).__name__}: {exc}"[:1000]
        if not permanent and attempts >= self.max_retries:
            permanent = True
        if permanent:
            status = "failed_permanent"
            available = row["available_at_utc"]
        else:
            status = "pending"
            backoff = delay if delay is not None else min(300, 2**attempts)
            available = to_utc_iso(utc_now() + timedelta(seconds=backoff))
        async with self.db.transaction() as conn:
            await conn.execute(
                "UPDATE notifications SET status=?, available_at_utc=?, last_error=? WHERE id=?",
                (status, available, error, notification_id),
            )
            await conn.execute(
                """INSERT INTO delivery_attempts
                   (notification_id, attempted_at_utc, success, permanent_failure, error_text)
                   VALUES (?, ?, 0, ?, ?)""",
                (notification_id, attempted_at, int(permanent), error),
            )
            if permanent:
                await conn.execute(
                    """UPDATE members SET delivery_blocked=1, last_delivery_error=?
                       WHERE telegram_id=?""",
                    (error, row["recipient_telegram_id"]),
                )
        logger.warning(
            "Notification %s to Telegram ID %s failed%s: %s",
            row["notification_type"],
            row["recipient_telegram_id"],
            " permanently" if permanent else " temporarily",
            error,
        )
        if permanent and int(row["recipient_telegram_id"]) != self.super_admin_id:
            member = await self.db.fetchone(
                "SELECT display_name FROM members WHERE telegram_id=?",
                (row["recipient_telegram_id"],),
            )
            if self.template_renderer:
                try:
                    notification_label = await self.template_renderer(
                        f"label.notification.{row['notification_type']}"
                    )
                except Exception:
                    notification_label = row["notification_type"]
                unknown = await self.template_renderer("label.unknown_user")
                text = await self.template_renderer(
                    "delivery.failed_admin",
                    notification_type=notification_label,
                    member_name=member["display_name"] if member else unknown,
                    telegram_id=row["recipient_telegram_id"],
                    error=error,
                )
            else:
                text = (
                    f"Delivery of {row['notification_type']} to "
                    f"{member['display_name'] if member else 'unknown user'} "
                    f"({row['recipient_telegram_id']}) failed: {error}"
                )
            await self.enqueue(
                f"delivery-failure:{notification_id}",
                self.super_admin_id,
                "delivery_failure",
                text,
            )
