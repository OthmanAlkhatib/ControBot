from __future__ import annotations

import ast
import asyncio
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import SUPER_ADMIN_ID, insert_meeting
from telegram.error import Forbidden, RetryAfter

from controbot.backup import BackupService
from controbot.defaults import DEFAULT_TEMPLATES
from controbot.notifications import NotificationService
from controbot.scheduler import SchedulerService
from controbot.telegram_ui import TelegramUI
from controbot.time_utils import to_utc_iso, utc_now


class FakeBot:
    def __init__(self, blocked_id: int | None = None) -> None:
        self.blocked_id = blocked_id
        self.sent: list[int] = []

    async def send_message(self, chat_id: int, text: str, reply_markup=None) -> None:
        if chat_id == self.blocked_id:
            raise Forbidden("bot was blocked by the user")
        self.sent.append(chat_id)


class RetryOnceBot(FakeBot):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    async def send_message(self, chat_id: int, text: str, reply_markup=None) -> None:
        self.calls += 1
        if self.calls == 1:
            raise RetryAfter(timedelta(seconds=1))
        await super().send_message(chat_id, text, reply_markup)


class FakeQuery:
    def __init__(self, data: str = "") -> None:
        self.data = data
        self.answers: list[tuple[object, bool]] = []
        self.edits: list[tuple[str, object]] = []

    async def answer(self, text=None, show_alert: bool = False) -> None:
        self.answers.append((text, show_alert))

    async def edit_message_text(self, text: str, reply_markup=None) -> None:
        self.edits.append((text, reply_markup))


@pytest.mark.asyncio
async def test_concurrent_finalize_does_not_duplicate_fines(service, db):
    member_id = await service.add_member(SUPER_ADMIN_ID, 200, "متزامن")
    await db.execute(
        "UPDATE members SET added_at_utc=? WHERE id=?",
        (to_utc_iso(utc_now() - timedelta(days=1)), member_id),
    )
    await db.execute(
        "UPDATE membership_periods SET starts_at_utc=? WHERE member_id=?",
        (to_utc_iso(utc_now() - timedelta(days=1)), member_id),
    )
    meeting_id = await insert_meeting(db, title="ضغط مزدوج", start=utc_now() - timedelta(hours=1))
    await service.set_attendance_draft(SUPER_ADMIN_ID, meeting_id, member_id, "absent")
    results = await asyncio.gather(
        service.finalize_meeting(SUPER_ADMIN_ID, meeting_id),
        service.finalize_meeting(SUPER_ADMIN_ID, meeting_id),
    )
    assert sum(result.already_finalized for result in results) == 1
    row = await db.fetchone("SELECT COUNT(*) c FROM fines WHERE meeting_id=?", (meeting_id,))
    assert row["c"] == 1


@pytest.mark.asyncio
async def test_blocked_member_does_not_stop_batch_and_alerts_admin(service, db):
    await service.add_member(SUPER_ADMIN_ID, 200, "محظور")
    bot = FakeBot(blocked_id=200)
    notifications = NotificationService(
        db, bot, SUPER_ADMIN_ID, max_retries=3, template_renderer=service.render_text
    )
    await notifications.enqueue("blocked", 200, "test", "رسالة")
    await notifications.enqueue("other", 201, "test", "رسالة")
    assert await notifications.process_due() == 2
    assert bot.sent == [201]
    failed = await db.fetchone("SELECT status FROM notifications WHERE idempotency_key='blocked'")
    alert = await db.fetchone(
        "SELECT id FROM notifications WHERE idempotency_key LIKE 'delivery-failure:%'"
    )
    assert failed["status"] == "failed_permanent"
    assert alert is not None


@pytest.mark.asyncio
async def test_restart_recovers_in_progress_rows(service, db):
    now = to_utc_iso(utc_now())
    await db.execute(
        """INSERT INTO scheduled_jobs(job_key, job_type, run_at_utc, payload_json, status)
           VALUES ('recover-job', 'test', ?, '{}', 'running')""",
        (now,),
    )
    await db.execute(
        """INSERT INTO notifications
           (idempotency_key, recipient_telegram_id, notification_type, payload_json,
            status, attempts, available_at_utc, created_at_utc)
           VALUES ('recover-notification', 200, 'test', '{"text":"x"}', 'sending', 1, ?, ?)""",
        (now, now),
    )
    notifications = NotificationService(db, FakeBot(), SUPER_ADMIN_ID)
    scheduler = SchedulerService(db, service, notifications)
    await scheduler.recover()
    job = await db.fetchone("SELECT status FROM scheduled_jobs WHERE job_key='recover-job'")
    notification = await db.fetchone(
        "SELECT status FROM notifications WHERE idempotency_key='recover-notification'"
    )
    assert job["status"] == "pending"
    assert notification["status"] == "pending"


@pytest.mark.asyncio
async def test_retry_after_is_delayed_then_sent_once(service, db, monkeypatch):
    monkeypatch.setenv("PTB_TIMEDELTA", "1")
    bot = RetryOnceBot()
    notifications = NotificationService(
        db, bot, SUPER_ADMIN_ID, max_retries=3, template_renderer=service.render_text
    )
    await notifications.enqueue("retry-after", 201, "meeting_reminder", "test")
    await notifications.process_due()
    first = await db.fetchone(
        "SELECT status, attempts, available_at_utc FROM notifications WHERE idempotency_key='retry-after'"
    )
    assert first["status"] == "pending"
    assert first["attempts"] == 1
    assert first["available_at_utc"] > to_utc_iso(utc_now())
    await db.execute(
        "UPDATE notifications SET available_at_utc=? WHERE idempotency_key='retry-after'",
        (to_utc_iso(utc_now() - timedelta(seconds=1)),),
    )
    await notifications.process_due()
    second = await db.fetchone(
        "SELECT status, attempts FROM notifications WHERE idempotency_key='retry-after'"
    )
    assert (second["status"], second["attempts"]) == ("sent", 2)
    assert bot.sent == [201]


@pytest.mark.asyncio
async def test_successful_withdrawal_notice_is_not_retained(service, db):
    bot = FakeBot()
    notifications = NotificationService(
        db, bot, SUPER_ADMIN_ID, template_renderer=service.render_text
    )
    await notifications.enqueue(
        "excuse-withdrawn:41:now", SUPER_ADMIN_ID, "admin_action", "🔔 سحب اعتذار"
    )

    assert await notifications.process_due() == 1
    assert bot.sent == [SUPER_ADMIN_ID]
    assert not await db.fetchone(
        "SELECT id FROM notifications WHERE idempotency_key='excuse-withdrawn:41:now'"
    )


@pytest.mark.asyncio
async def test_stale_admin_callback_is_rejected_server_side(service, db):
    await service.add_member(SUPER_ADMIN_ID, 200, "member")
    notifications = NotificationService(
        db, FakeBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
    )
    ui = TelegramUI(db, service, notifications, BackupService(db))
    query = FakeQuery("admin:members")
    update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=200))
    await ui.callback_router(update, SimpleNamespace())
    assert len(query.answers) == 2
    assert query.answers[-1][1] is True
    assert query.answers[-1][0] == await service.render_text("unauthorized")


@pytest.mark.asyncio
async def test_text_template_browser_searches_and_paginates(service, db):
    notifications = NotificationService(
        db, FakeBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
    )
    ui = TelegramUI(db, service, notifications, BackupService(db))
    query = FakeQuery()
    context = SimpleNamespace(user_data={"text_search": "admin"})
    await ui._show_texts(query, context, page=0)
    assert query.edits
    text, markup = query.edits[-1]
    assert "1" in text
    callbacks = [button.callback_data for row in markup.inline_keyboard for button in row]
    assert "textpage:1" in callbacks
    assert "textsearch:1" in callbacks


def test_visible_arabic_text_is_centralized_in_defaults():
    source_root = Path(__file__).parents[1] / "src" / "controbot"
    violations = []
    for path in source_root.glob("*.py"):
        if path.name == "defaults.py":
            continue
        text = path.read_text(encoding="utf-8")
        if any("\u0600" <= character <= "\u06ff" for character in text):
            violations.append(path.name)
    assert violations == []


def test_every_literal_ui_template_key_exists():
    ui_path = Path(__file__).parents[1] / "src" / "controbot" / "telegram_ui.py"
    tree = ast.parse(ui_path.read_text(encoding="utf-8"))
    keys = {
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "t"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, str)
    }
    assert keys <= set(DEFAULT_TEMPLATES)


@pytest.mark.asyncio
async def test_renamed_reply_button_keeps_old_alias_and_refreshes_without_start(service, db):
    await service.add_member(SUPER_ADMIN_ID, 200, "member")
    notifications = NotificationService(
        db, FakeBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
    )
    ui = TelegramUI(db, service, notifications, BackupService(db))
    old_value = await service.render_text("button.next_meeting")
    new_value = "NEXT-MEETING-NEW"
    await service.update_text(SUPER_ADMIN_ID, "button.next_meeting", new_value)
    aliases = await ui._button_aliases()
    assert aliases[old_value] == "next_meeting"
    assert aliases[new_value] == "next_meeting"
    await ui._refresh_keyboards(SUPER_ADMIN_ID)
    queued = await db.fetchone(
        """SELECT payload_json FROM notifications
           WHERE notification_type='keyboard_refresh' AND recipient_telegram_id=200"""
    )
    assert new_value in queued["payload_json"]
