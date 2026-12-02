from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from conftest import SUPER_ADMIN_ID, insert_meeting

from controbot.backup import BackupService
from controbot.business import BusinessError, ConflictError, PermissionDenied
from controbot.defaults import DEFAULT_TEMPLATES
from controbot.enums import AttendanceStatus, ExcuseType, Role
from controbot.notifications import NotificationService
from controbot.telegram_ui import TelegramUI
from controbot.time_utils import to_utc_iso, utc_now


async def established_member(service, telegram_id: int = 200, name: str = "عضو") -> int:
    member_id = await service.add_member(SUPER_ADMIN_ID, telegram_id, name)
    start = to_utc_iso(utc_now() - timedelta(days=30))
    await service.db.execute("UPDATE members SET added_at_utc=? WHERE id=?", (start, member_id))
    await service.db.execute(
        "UPDATE membership_periods SET starts_at_utc=? WHERE member_id=?", (start, member_id)
    )
    return member_id


class SmokeBot:
    async def send_message(self, chat_id: int, text: str, reply_markup=None) -> None:
        return None


class SmokeQuery:
    def __init__(self) -> None:
        self.edits: list[tuple[str, object]] = []

    async def edit_message_text(self, text: str, reply_markup=None) -> None:
        self.edits.append((text, reply_markup))


class SmokeMessage:
    def __init__(self) -> None:
        self.replies: list[tuple[str, object]] = []

    async def reply_text(self, text: str, reply_markup=None) -> None:
        self.replies.append((text, reply_markup))


@pytest.mark.asyncio
async def test_super_admin_assigns_independent_admin_permissions(service, db):
    supervisor_member_id = await service.add_member(SUPER_ADMIN_ID, 300, "المشرف المالي")
    await service.add_admin(
        SUPER_ADMIN_ID,
        supervisor_member_id,
        can_attendance=False,
        can_finance=True,
    )
    assert await service.admin_permissions(300) == (False, True)

    member_id = await established_member(service)
    meeting_id = await insert_meeting(db, title="مجلس", start=utc_now() - timedelta(hours=1))
    with pytest.raises(PermissionDenied):
        await service.set_attendance_draft(300, meeting_id, member_id, "absent")

    await service.set_attendance_draft(SUPER_ADMIN_ID, meeting_id, member_id, "absent")
    await service.finalize_meeting(SUPER_ADMIN_ID, meeting_id)
    fine = await db.fetchone("SELECT id FROM fines WHERE meeting_id=?", (meeting_id,))
    await service.record_payment(300, int(fine["id"]))
    paid = await db.fetchone("SELECT status FROM fines WHERE id=?", (fine["id"],))
    assert paid["status"] == "paid"

    await service.update_admin_permissions(
        SUPER_ADMIN_ID, 300, can_attendance=True, can_finance=False
    )
    assert await service.admin_permissions(300) == (True, False)


@pytest.mark.asyncio
async def test_supervisor_role_requires_member_and_removal_keeps_membership(service, db):
    with pytest.raises(BusinessError):
        await service.add_admin(SUPER_ADMIN_ID, 999)

    member_id = await service.add_member(SUPER_ADMIN_ID, 300, "عضو مشرف")
    await service.add_admin(
        SUPER_ADMIN_ID, member_id, can_attendance=True, can_finance=True
    )
    assert await service.role_for(300) == Role.ADMIN

    await service.remove_admin(SUPER_ADMIN_ID, 300)
    member = await db.fetchone("SELECT status FROM members WHERE id=?", (member_id,))
    assert member["status"] == "active"
    assert await service.role_for(300) == Role.MEMBER


@pytest.mark.asyncio
async def test_join_links_consume_only_registration_or_reactivation(service, db):
    _, token = await service.create_join_link(SUPER_ADMIN_ID, 1)
    member_id, reactivated = await service.redeem_join_link(token, 201, "أحمد")
    assert reactivated is False
    link = await db.fetchone("SELECT use_count, active FROM join_links WHERE token=?", (token,))
    assert (link["use_count"], link["active"]) == (1, 0)

    _, second_token = await service.create_join_link(SUPER_ADMIN_ID, 1)
    same_member, changed = await service.redeem_join_link(second_token, 201, "أحمد")
    assert (same_member, changed) == (member_id, False)
    second = await db.fetchone(
        "SELECT use_count, active FROM join_links WHERE token=?", (second_token,)
    )
    assert (second["use_count"], second["active"]) == (0, 1)

    await service.remove_member(SUPER_ADMIN_ID, member_id)
    restored_member, reactivated = await service.redeem_join_link(second_token, 201, "أحمد")
    assert (restored_member, reactivated) == (member_id, True)
    periods = await db.fetchone(
        "SELECT COUNT(*) c FROM membership_periods WHERE member_id=?", (member_id,)
    )
    assert periods["c"] == 2


@pytest.mark.asyncio
async def test_online_monthly_limit_and_permanent_exemption(service, db):
    member_id = await established_member(service)
    first = await service.create_meeting(SUPER_ADMIN_ID, "الأول", utc_now() + timedelta(days=2))
    await service.update_meeting(SUPER_ADMIN_ID, first, online_url="https://example.test/one")
    assert await service.request_online_link(200, first) == "https://example.test/one"

    second = await insert_meeting(db, title="الثاني", start=utc_now() + timedelta(days=5))
    await service.update_meeting(SUPER_ADMIN_ID, second, online_url="https://example.test/two")
    with pytest.raises(ConflictError):
        await service.request_online_link(200, second)

    await service.set_online_exemption(SUPER_ADMIN_ID, member_id, True)
    assert await service.request_online_link(200, second) == "https://example.test/two"
    record = await db.fetchone(
        "SELECT exempt_from_limit FROM online_attendance_requests WHERE meeting_id=? AND member_id=?",
        (second, member_id),
    )
    assert record["exempt_from_limit"] == 1


@pytest.mark.asyncio
async def test_early_other_excuse_requires_reason_and_withdraws_immediately(service, db):
    member_id = await established_member(service)
    meeting_id = await service.create_meeting(
        SUPER_ADMIN_ID, "اعتذار", utc_now() + timedelta(days=2)
    )
    with pytest.raises(BusinessError):
        await service.submit_excuse(200, meeting_id, ExcuseType.OTHER, False)
    await service.submit_excuse(200, meeting_id, ExcuseType.OTHER, False, reason_text="ظرف عائلي")
    excuse = await db.fetchone(
        "SELECT id, reason_text FROM excuses WHERE meeting_id=? AND member_id=?",
        (meeting_id, member_id),
    )
    assert excuse["reason_text"] == "ظرف عائلي"
    assert await service.withdraw_excuse_immediately(200, int(excuse["id"])) is False
    assert not await db.fetchone("SELECT id FROM excuses WHERE id=?", (excuse["id"],))
    assert not await db.fetchone(
        "SELECT id FROM audit_log WHERE entity_type='excuse' AND entity_id=?",
        (str(excuse["id"]),),
    )


@pytest.mark.asyncio
async def test_late_non_emergency_other_excuse_requires_reason(service, db):
    member_id = await established_member(service)
    meeting_id = await service.create_meeting(
        SUPER_ADMIN_ID, "اعتذار متأخر", utc_now() + timedelta(hours=6)
    )

    with pytest.raises(BusinessError):
        await service.submit_excuse(200, meeting_id, ExcuseType.OTHER, False)

    await service.submit_excuse(
        200,
        meeting_id,
        ExcuseType.OTHER,
        False,
        reason_text="ظرف عائلي متأخر",
    )
    excuse = await db.fetchone(
        "SELECT member_id, is_late, emergency_claimed, reason_text FROM excuses WHERE meeting_id=?",
        (meeting_id,),
    )
    assert tuple(excuse) == (member_id, 1, 0, "ظرف عائلي متأخر")


@pytest.mark.asyncio
async def test_admin_exception_is_neither_attendance_nor_absence(service, db):
    member_id = await established_member(service)
    meeting_id = await insert_meeting(db, title="استثناء", start=utc_now() - timedelta(hours=1))
    await service.set_attendance_draft(SUPER_ADMIN_ID, meeting_id, member_id, "absent")
    await service.finalize_meeting(SUPER_ADMIN_ID, meeting_id)
    await service.correct_attendance(
        SUPER_ADMIN_ID, meeting_id, member_id, AttendanceStatus.ADMIN_EXCEPTION, "استثناء نادر"
    )
    row = await db.fetchone(
        "SELECT status, absence_count_a, absence_count_b FROM attendance WHERE meeting_id=?",
        (meeting_id,),
    )
    assert tuple(row) == ("admin_exception", 0, 0)


@pytest.mark.asyncio
async def test_reopening_waiver_restores_original_fine_value(service, db):
    member_id = await established_member(service)
    meeting_id = await insert_meeting(db, title="غرامة", start=utc_now() - timedelta(hours=1))
    await service.set_attendance_draft(SUPER_ADMIN_ID, meeting_id, member_id, "absent")
    await service.finalize_meeting(SUPER_ADMIN_ID, meeting_id)
    fine = await db.fetchone("SELECT id FROM fines WHERE meeting_id=?", (meeting_id,))
    await service.adjust_unpaid_fine(SUPER_ADMIN_ID, int(fine["id"]), 700, "تعديل")
    await service.waive_fine(SUPER_ADMIN_ID, int(fine["id"]), "إعفاء")
    await service.reopen_waived_fine(SUPER_ADMIN_ID, int(fine["id"]))
    reopened = await db.fetchone("SELECT status, amount_cents FROM fines WHERE id=?", (fine["id"],))
    assert tuple(reopened) == ("unpaid", 1000)


@pytest.mark.asyncio
async def test_extended_admin_and_member_views_render_without_template_mismatch(service, db):
    member_id = await established_member(service)
    meeting_id = await service.create_meeting(
        SUPER_ADMIN_ID, "مجلس قادم", utc_now() + timedelta(days=2)
    )
    await service.update_meeting(
        SUPER_ADMIN_ID, meeting_id, online_url="https://example.test/meeting"
    )
    ui = TelegramUI(
        db,
        service,
        NotificationService(db, SmokeBot(), SUPER_ADMIN_ID, template_renderer=service.render_text),
        BackupService(db),
    )
    view = await ui._member_meeting_view(200, meeting_id)
    assert view and "مجلس قادم" in view[0]

    query = SmokeQuery()
    await ui._show_settings(query)
    await ui._show_member_profile(query, member_id)
    await ui._show_reports(query)
    await ui._show_detailed_report(query)
    meeting = await db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
    assert "مجلس قادم" in await ui._meeting_admin_text(meeting)
    assert len(query.edits) == 4


@pytest.mark.asyncio
async def test_missing_online_link_is_shown_as_visible_message(service, db):
    await established_member(service)
    meeting_id = await service.create_meeting(
        SUPER_ADMIN_ID, "مجلس بلا رابط", utc_now() + timedelta(days=2)
    )
    ui = TelegramUI(
        db,
        service,
        NotificationService(db, SmokeBot(), SUPER_ADMIN_ID, template_renderer=service.render_text),
        BackupService(db),
    )
    query = SmokeQuery()
    update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=200))
    await ui._dispatch_callback(update, SimpleNamespace(), f"onlineask:{meeting_id}")
    assert query.edits[-1][0] == await service.render_text("online.unavailable")
    assert query.edits[-1][1].inline_keyboard[0][0].callback_data == f"membermeeting:{meeting_id}"


@pytest.mark.asyncio
async def test_fine_views_avoid_duplicate_date_and_use_distinct_status_icon(service, db):
    member_id = await established_member(service)
    start = utc_now() - timedelta(hours=1)
    date_text = start.astimezone(service.zone).strftime("%d.%m.%Y")
    meeting_id = await insert_meeting(db, title=f"مجلس الأحد ({date_text})", start=start)
    await service.set_attendance_draft(SUPER_ADMIN_ID, meeting_id, member_id, "absent")
    await service.finalize_meeting(SUPER_ADMIN_ID, meeting_id)
    ui = TelegramUI(
        db,
        service,
        NotificationService(db, SmokeBot(), SUPER_ADMIN_ID, template_renderer=service.render_text),
        BackupService(db),
    )
    message = SmokeMessage()
    await ui.show_fines(
        SimpleNamespace(effective_user=SimpleNamespace(id=200), effective_message=message)
    )
    text = message.replies[-1][0]
    assert text.count(date_text) == 1
    assert "🔴" in text

    query = SmokeQuery()
    await ui._show_fine_items(query, "status", 0)
    button = query.edits[-1][1].inline_keyboard[0][0]
    assert button.text.startswith("🔴")
    assert button.callback_data.startswith("fineopen:")


@pytest.mark.asyncio
async def test_permission_picker_marks_only_enabled_permissions(service, db):
    supervisor_member_id = await service.add_member(SUPER_ADMIN_ID, 300, "مشرف مالي")
    await service.add_admin(
        SUPER_ADMIN_ID,
        supervisor_member_id,
        can_attendance=False,
        can_finance=True,
    )
    ui = TelegramUI(
        db,
        service,
        NotificationService(db, SmokeBot(), SUPER_ADMIN_ID, template_renderer=service.render_text),
        BackupService(db),
    )
    query = SmokeQuery()
    await ui._show_admin_permission_picker(query, 300, "مشرف مالي", False, True)
    buttons = query.edits[-1][1].inline_keyboard
    assert not buttons[0][0].text.startswith("✅")
    assert buttons[1][0].text.startswith("✅")


@pytest.mark.asyncio
async def test_member_can_submit_again_after_withdrawing_excuse(service, db):
    member_id = await established_member(service)
    meeting_id = await service.create_meeting(
        SUPER_ADMIN_ID, "مجلس متغير", utc_now() + timedelta(days=2)
    )
    await service.submit_excuse(200, meeting_id, ExcuseType.ILLNESS, False)
    first = await db.fetchone(
        "SELECT id FROM excuses WHERE meeting_id=? AND member_id=? AND withdrawn_at_utc IS NULL",
        (meeting_id, member_id),
    )
    await service.withdraw_excuse_immediately(200, int(first["id"]))
    await service.submit_excuse(200, meeting_id, ExcuseType.TRAVEL, False)
    rows = await db.fetchall(
        "SELECT excuse_type, withdrawn_at_utc FROM excuses WHERE meeting_id=? AND member_id=? ORDER BY id",
        (meeting_id, member_id),
    )
    assert len(rows) == 1
    assert (rows[0]["excuse_type"], rows[0]["withdrawn_at_utc"]) == ("travel", None)


@pytest.mark.asyncio
async def test_membership_history_repair_merges_only_duplicate_periods(service, db):
    first_id = await service.add_member(SUPER_ADMIN_ID, 710, "عضو متعدد")
    first_start = to_utc_iso(utc_now() - timedelta(days=90))
    await db.execute("UPDATE members SET added_at_utc=? WHERE id=?", (first_start, first_id))
    await db.execute(
        "UPDATE membership_periods SET starts_at_utc=? WHERE member_id=?",
        (first_start, first_id),
    )
    await service.remove_member(SUPER_ADMIN_ID, first_id)
    await service.add_member(SUPER_ADMIN_ID, 710, "عضو متعدد")
    await service.remove_member(SUPER_ADMIN_ID, first_id)
    await service.add_member(SUPER_ADMIN_ID, 710, "عضو متعدد")

    single_id = await service.add_member(SUPER_ADMIN_ID, 711, "عضو ثابت")
    single_before = await db.fetchone(
        "SELECT * FROM membership_periods WHERE member_id=?", (single_id,)
    )

    member_count, extra_periods = await service.membership_history_repair_preview(SUPER_ADMIN_ID)
    assert (member_count, extra_periods) == (1, 2)
    repaired = await service.repair_membership_history(SUPER_ADMIN_ID)
    assert [int(row["id"]) for row in repaired] == [first_id]

    periods = await db.fetchall(
        "SELECT * FROM membership_periods WHERE member_id=?", (first_id,)
    )
    assert len(periods) == 1
    assert periods[0]["starts_at_utc"] == first_start
    assert periods[0]["ends_at_utc"] is None
    single_after = await db.fetchone(
        "SELECT * FROM membership_periods WHERE member_id=?", (single_id,)
    )
    assert dict(single_after) == dict(single_before)

    removed_id = await service.add_member(SUPER_ADMIN_ID, 713, "عضو مزال")
    await service.remove_member(SUPER_ADMIN_ID, removed_id)
    await service.add_member(SUPER_ADMIN_ID, 713, "عضو مزال")
    await service.remove_member(SUPER_ADMIN_ID, removed_id)
    removed = await db.fetchone(
        "SELECT removed_at_utc FROM members WHERE id=?", (removed_id,)
    )
    repaired = await service.repair_membership_history(SUPER_ADMIN_ID)
    assert [int(row["id"]) for row in repaired] == [removed_id]
    removed_periods = await db.fetchall(
        "SELECT ends_at_utc FROM membership_periods WHERE member_id=?", (removed_id,)
    )
    assert len(removed_periods) == 1
    assert removed_periods[0]["ends_at_utc"] == removed["removed_at_utc"]


@pytest.mark.asyncio
async def test_rename_member_keeps_supervisor_name_in_sync(service, db):
    member_id = await service.add_member(SUPER_ADMIN_ID, 712, "الاسم القديم")
    await service.add_admin(SUPER_ADMIN_ID, member_id, can_attendance=True)
    old_name, new_name = await service.rename_member(
        SUPER_ADMIN_ID, member_id, "الاسم الصحيح"
    )
    assert (old_name, new_name) == ("الاسم القديم", "الاسم الصحيح")
    member = await db.fetchone("SELECT display_name FROM members WHERE id=?", (member_id,))
    admin = await db.fetchone("SELECT display_name FROM admins WHERE telegram_id=712")
    assert member["display_name"] == "الاسم الصحيح"
    assert admin["display_name"] == "الاسم الصحيح"


@pytest.mark.asyncio
async def test_financial_change_queues_emoji_notification_for_target_member(service, db):
    member_id = await established_member(service)
    meeting_id = await insert_meeting(db, title="مجلس مالي", start=utc_now() - timedelta(hours=1))
    await service.set_attendance_draft(SUPER_ADMIN_ID, meeting_id, member_id, "absent")
    await service.finalize_meeting(SUPER_ADMIN_ID, meeting_id)
    before = await db.fetchone("SELECT * FROM fines WHERE meeting_id=?", (meeting_id,))
    await service.record_payment(SUPER_ADMIN_ID, int(before["id"]))
    ui = TelegramUI(
        db,
        service,
        NotificationService(db, SmokeBot(), SUPER_ADMIN_ID, template_renderer=service.render_text),
        BackupService(db),
    )
    await ui._notify_finance_change(
        SUPER_ADMIN_ID, int(before["id"]), await service.render_text("admin.button.pay"), before
    )
    notification = await db.fetchone(
        """SELECT recipient_telegram_id, payload_json FROM notifications
           WHERE notification_type='fine_updated' ORDER BY id DESC LIMIT 1"""
    )
    assert notification["recipient_telegram_id"] == 200
    assert json.loads(notification["payload_json"])["text"].startswith("💶")


def test_every_notification_template_starts_with_an_emoji():
    missing = [
        key
        for key, template in DEFAULT_TEMPLATES.items()
        if template.category == "notifications" and template.value[0].isalnum()
    ]
    assert missing == []
