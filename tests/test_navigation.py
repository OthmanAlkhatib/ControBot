from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import SUPER_ADMIN_ID, insert_attendance, insert_meeting

from controbot.backup import BackupService
from controbot.enums import Role
from controbot.main import configure_bot_menu
from controbot.notifications import NotificationService
from controbot.telegram_ui import TelegramUI
from controbot.time_utils import utc_now


class NavigationBot:
    def __init__(self) -> None:
        self.commands = None
        self.menu_button = None

    async def send_message(self, chat_id: int, text: str, reply_markup=None) -> None:
        return None

    async def set_my_commands(self, commands) -> None:
        self.commands = commands

    async def set_chat_menu_button(self, chat_id=None, menu_button=None) -> None:
        self.menu_button = menu_button


class NavigationQuery:
    def __init__(self) -> None:
        self.edits: list[tuple[str, object]] = []

    async def edit_message_text(self, text: str, reply_markup=None) -> None:
        self.edits.append((text, reply_markup))


class NavigationMessage:
    def __init__(self, text: str) -> None:
        self.text = text
        self.replies: list[tuple[str, object]] = []

    async def reply_text(self, text: str, reply_markup=None) -> None:
        self.replies.append((text, reply_markup))


@pytest.mark.asyncio
async def test_super_admin_control_panel_is_collapsible_reply_keyboard(service, db):
    bot = NavigationBot()
    ui = TelegramUI(
        db,
        service,
        NotificationService(db, bot, SUPER_ADMIN_ID, template_renderer=service.render_text),
        BackupService(db),
    )
    keyboard = await ui.admin_keyboard(SUPER_ADMIN_ID)
    labels = [button.text for row in keyboard.keyboard for button in row]
    assert keyboard.is_persistent is False
    assert await service.render_text("admin.button.meetings") in labels
    assert await service.render_text("admin.button.texts") in labels
    assert await service.render_text("admin.button.backup") in labels
    assert await service.render_text("button.back") in labels


@pytest.mark.asyncio
async def test_normal_admin_panel_only_exposes_allowed_attendance_section(service, db):
    supervisor_member_id = await service.add_member(SUPER_ADMIN_ID, 300, "admin")
    await service.add_admin(SUPER_ADMIN_ID, supervisor_member_id)
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    keyboard = await ui.admin_keyboard(300)
    labels = [button.text for row in keyboard.keyboard for button in row]
    assert labels == [
        await service.render_text("admin.button.attendance"),
        await service.render_text("button.back"),
    ]


@pytest.mark.asyncio
async def test_supervisor_is_selected_from_members_and_keeps_member_interface(service, db):
    member_id = await service.add_member(SUPER_ADMIN_ID, 300, "عضو مرشح")
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    query = NavigationQuery()
    update = SimpleNamespace(
        callback_query=query, effective_user=SimpleNamespace(id=SUPER_ADMIN_ID)
    )

    await ui._dispatch_callback(update, SimpleNamespace(), "admin:addadmin")
    callbacks = [
        button.callback_data
        for row in query.edits[-1][1].inline_keyboard
        for button in row
    ]
    assert f"adminmember:{member_id}" in callbacks
    assert await ui.get_state(SUPER_ADMIN_ID) is None

    await ui._dispatch_callback(update, SimpleNamespace(), f"adminmember:{member_id}")
    state = await ui.get_state(SUPER_ADMIN_ID)
    assert state[0] == "admin_permissions_pending"
    assert state[1]["telegram_id"] == 300

    await ui._dispatch_callback(update, SimpleNamespace(), "addpermchoose:1:0")
    await ui._dispatch_callback(update, SimpleNamespace(), "addpermsave:1")
    assert await service.role_for(300) == Role.ADMIN
    assert await service.admin_permissions(300) == (True, False)

    keyboard = await ui.main_keyboard(300)
    labels = [button.text for row in keyboard.keyboard for button in row]
    assert await service.render_text("button.next_meeting") in labels
    assert await service.render_text("button.fines") in labels
    assert await service.render_text("button.admin") in labels

    notification = await db.fetchone(
        """SELECT notification_type FROM notifications
           WHERE recipient_telegram_id=300 AND idempotency_key LIKE 'supervisor-added:%'"""
    )
    assert notification["notification_type"] == "admin_role_changed"


@pytest.mark.asyncio
async def test_member_management_separates_active_and_removed_members(service, db):
    active_id = await service.add_member(SUPER_ADMIN_ID, 301, "عضو نشط")
    removed_id = await service.add_member(SUPER_ADMIN_ID, 302, "عضو مزال")
    await service.remove_member(SUPER_ADMIN_ID, removed_id, "test")
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    query = NavigationQuery()
    update = SimpleNamespace(
        callback_query=query, effective_user=SimpleNamespace(id=SUPER_ADMIN_ID)
    )

    await ui._dispatch_callback(update, SimpleNamespace(), "admin:members")
    text, markup = query.edits[-1]
    assert "1" in text
    assert markup.inline_keyboard[0][0].callback_data == "admin:removedmembers"

    await ui._dispatch_callback(update, SimpleNamespace(), "admin:listmembers")
    text, markup = query.edits[-1]
    callbacks = [button.callback_data for row in markup.inline_keyboard for button in row]
    assert f"memberprofile:{active_id}" in callbacks
    assert f"memberprofile:{removed_id}" not in callbacks
    assert "عضو نشط" in str(markup.inline_keyboard)
    assert "عضو مزال" not in str(markup.inline_keyboard)

    await ui._dispatch_callback(update, SimpleNamespace(), "admin:removedmembers")
    text, markup = query.edits[-1]
    callbacks = [button.callback_data for row in markup.inline_keyboard for button in row]
    assert f"removedmemberprofile:{removed_id}" in callbacks
    assert f"removedmemberprofile:{active_id}" not in callbacks
    assert "عضو مزال" in str(markup.inline_keyboard)
    assert "عضو نشط" not in str(markup.inline_keyboard)

    await ui._dispatch_callback(
        update, SimpleNamespace(), f"removedmemberprofile:{removed_id}"
    )
    _, markup = query.edits[-1]
    callbacks = [button.callback_data for row in markup.inline_keyboard for button in row]
    assert "admin:removedmembers" in callbacks


@pytest.mark.asyncio
async def test_member_rename_flow_notifies_target_with_old_and_new_names(service, db):
    member_id = await service.add_member(SUPER_ADMIN_ID, 401, "اسم خاطئ")
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    query = NavigationQuery()
    callback_update = SimpleNamespace(
        callback_query=query, effective_user=SimpleNamespace(id=SUPER_ADMIN_ID)
    )
    await ui._dispatch_callback(
        callback_update, SimpleNamespace(), f"renamemember:{member_id}"
    )
    assert query.edits[-1][0] == await service.render_text(
        "admin.prompt.rename_member", old_name="اسم خاطئ"
    )
    message = NavigationMessage("الاسم الصحيح")
    await ui.text_router(
        SimpleNamespace(
            effective_user=SimpleNamespace(id=SUPER_ADMIN_ID), effective_message=message
        ),
        SimpleNamespace(user_data={}),
    )

    member = await db.fetchone("SELECT display_name FROM members WHERE id=?", (member_id,))
    assert member["display_name"] == "الاسم الصحيح"
    notification = await db.fetchone(
        """SELECT payload_json FROM notifications
           WHERE recipient_telegram_id=401 AND notification_type='member_updated'"""
    )
    notice = json.loads(notification["payload_json"])["text"]
    assert "اسم خاطئ" in notice
    assert "الاسم الصحيح" in notice
    assert "الاسم الصحيح" in message.replies[-1][0]


@pytest.mark.asyncio
async def test_freeze_picker_uses_member_names_and_freeze_notifies_member(service, db):
    member_id = await service.add_member(SUPER_ADMIN_ID, 402, "عضو للتجميد")
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    query = NavigationQuery()
    callback_update = SimpleNamespace(
        callback_query=query, effective_user=SimpleNamespace(id=SUPER_ADMIN_ID)
    )
    await ui._dispatch_callback(callback_update, SimpleNamespace(), "admin:newfreeze")
    callbacks = [
        button.callback_data
        for row in query.edits[-1][1].inline_keyboard
        for button in row
    ]
    assert f"freezemember:{member_id}" in callbacks
    assert "عضو للتجميد" in str(query.edits[-1][1].inline_keyboard)

    await ui._dispatch_callback(
        callback_update, SimpleNamespace(), f"freezemember:{member_id}"
    )
    start_message = NavigationMessage("10.12.2026")
    await ui.text_router(
        SimpleNamespace(
            effective_user=SimpleNamespace(id=SUPER_ADMIN_ID),
            effective_message=start_message,
        ),
        SimpleNamespace(user_data={}),
    )
    end_message = NavigationMessage("18.12.2026")
    await ui.text_router(
        SimpleNamespace(
            effective_user=SimpleNamespace(id=SUPER_ADMIN_ID), effective_message=end_message
        ),
        SimpleNamespace(user_data={}),
    )
    notification = await db.fetchone(
        """SELECT payload_json FROM notifications
           WHERE recipient_telegram_id=402 AND idempotency_key LIKE 'freeze-started:%'"""
    )
    notice = json.loads(notification["payload_json"])["text"]
    assert "10.12.2026" in notice
    assert "18.12.2026" in notice
    assert "عضو للتجميد" in end_message.replies[-1][0]


@pytest.mark.asyncio
async def test_finalize_queues_each_member_recorded_attendance_status(service, db):
    member_id = await service.add_member(SUPER_ADMIN_ID, 403, "عضو حاضر")
    meeting_id = await insert_meeting(
        db, title="مجلس الإشعار", start=utc_now() - timedelta(hours=2), finalized=True
    )
    await insert_attendance(db, meeting_id, member_id, "present", 0, 0)
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    await ui._post_finalize_notifications(meeting_id)
    notification = await db.fetchone(
        """SELECT payload_json FROM notifications
           WHERE recipient_telegram_id=403 AND notification_type='attendance_finalized'"""
    )
    notice = json.loads(notification["payload_json"])["text"]
    assert "مجلس الإشعار" in notice
    assert await service.render_text("label.attendance.present") in notice


@pytest.mark.asyncio
async def test_attendance_correction_notifies_target_with_before_and_after(service, db):
    member_id = await service.add_member(SUPER_ADMIN_ID, 405, "عضو مصحح حضوره")
    meeting_id = await insert_meeting(
        db, title="مجلس التصحيح", start=utc_now() - timedelta(hours=2), finalized=True
    )
    await insert_attendance(db, meeting_id, member_id, "present", 0, 0)
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    await ui.set_state(
        SUPER_ADMIN_ID,
        "correction_reason",
        {
            "meeting_id": meeting_id,
            "member_id": member_id,
            "status": "absent_unexcused",
        },
    )
    message = NavigationMessage("تصحيح بعد المراجعة")
    await ui.text_router(
        SimpleNamespace(
            effective_user=SimpleNamespace(id=SUPER_ADMIN_ID), effective_message=message
        ),
        SimpleNamespace(user_data={}),
    )
    notification = await db.fetchone(
        """SELECT payload_json FROM notifications
           WHERE recipient_telegram_id=405 AND notification_type='attendance_updated'"""
    )
    notice = json.loads(notification["payload_json"])["text"]
    assert "مجلس التصحيح" in notice
    assert await service.render_text("label.attendance.present") in notice
    assert await service.render_text("label.attendance.absent_unexcused") in notice
    assert "عضو مصحح حضوره" in message.replies[-1][0]


@pytest.mark.asyncio
async def test_secret_membership_repair_creates_backup_and_notifies_affected_member(service, db):
    member_id = await service.add_member(SUPER_ADMIN_ID, 404, "عضو مصحح")
    await service.remove_member(SUPER_ADMIN_ID, member_id)
    await service.add_member(SUPER_ADMIN_ID, 404, "عضو مصحح")
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    query = NavigationQuery()
    await ui._dispatch_callback(
        SimpleNamespace(
            callback_query=query, effective_user=SimpleNamespace(id=SUPER_ADMIN_ID)
        ),
        SimpleNamespace(),
        "repairmemberships:confirm",
    )
    periods = await db.fetchall(
        "SELECT id FROM membership_periods WHERE member_id=?", (member_id,)
    )
    assert len(periods) == 1
    assert await db.integrity_check()
    assert list((db.path.parent / "backups").glob("membership-history-before-*.db"))
    assert await db.fetchone(
        """SELECT id FROM notifications
           WHERE recipient_telegram_id=404
             AND idempotency_key=?""",
        (f"membership-history-repaired:{member_id}",),
    )


def test_admin_actions_do_not_use_ambiguous_generic_saved_message():
    source = (Path(__file__).parents[1] / "src" / "controbot" / "telegram_ui.py").read_text(
        encoding="utf-8"
    )
    assert 'self.t("admin.saved")' not in source


@pytest.mark.asyncio
async def test_excuse_inline_flow_has_contextual_back_button(service, db):
    await service.add_member(SUPER_ADMIN_ID, 200, "member")
    meeting_id = await service.create_meeting(
        SUPER_ADMIN_ID, "future", utc_now() + timedelta(days=2)
    )
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    query = NavigationQuery()
    update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=200))
    await ui._dispatch_callback(update, SimpleNamespace(), f"excuse:{meeting_id}")
    _, markup = query.edits[-1]
    callbacks = [button.callback_data for row in markup.inline_keyboard for button in row]
    assert f"membermeeting:{meeting_id}" in callbacks


@pytest.mark.asyncio
async def test_late_other_non_emergency_asks_reason_and_profile_hides_it_after_withdrawal(
    service, db
):
    member_id = await service.add_member(SUPER_ADMIN_ID, 200, "member")
    meeting_id = await service.create_meeting(
        SUPER_ADMIN_ID, "مجلس الأحد (29.11.2026)", utc_now() + timedelta(hours=6)
    )
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    query = NavigationQuery()
    update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=200))

    await ui._dispatch_callback(update, SimpleNamespace(), f"exsave:{meeting_id}:other:0")

    assert await ui.get_state(200) == (
        "excuse_reason",
        {"meeting_id": meeting_id, "kind": "other"},
    )
    assert query.edits[-1][0] == await service.render_text("excuse.ask_reason")

    message = NavigationMessage("ظرف عائلي متأخر")
    await ui.text_router(
        SimpleNamespace(effective_user=SimpleNamespace(id=200), effective_message=message),
        SimpleNamespace(user_data={}),
    )
    excuse = await db.fetchone(
        "SELECT id, reason_text FROM excuses WHERE meeting_id=? AND member_id=?",
        (meeting_id, member_id),
    )
    assert excuse["reason_text"] == "ظرف عائلي متأخر"

    profile = NavigationQuery()
    await ui._show_member_profile(profile, member_id)
    assert "ظرف عائلي متأخر" in profile.edits[-1][0]

    await service.withdraw_excuse_immediately(200, int(excuse["id"]))
    assert not await db.fetchone("SELECT id FROM excuses WHERE id=?", (excuse["id"],))
    profile_after_withdrawal = NavigationQuery()
    await ui._show_member_profile(profile_after_withdrawal, member_id)
    assert "ظرف عائلي متأخر" not in profile_after_withdrawal.edits[-1][0]


@pytest.mark.asyncio
async def test_command_menu_is_published_at_startup(service):
    bot = NavigationBot()
    await configure_bot_menu(bot, service)
    assert [command.command for command in bot.commands] == ["start", "help", "cancel", "admin"]
    assert bot.menu_button.type == "commands"


@pytest.mark.asyncio
async def test_reply_keyboard_back_moves_to_previous_form_step(service, db):
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    await ui.set_state(
        SUPER_ADMIN_ID,
        "meeting_time",
        {"title": "future", "date": "30.11.2026"},
    )
    message = NavigationMessage(await service.render_text("button.back"))
    user = SimpleNamespace(id=SUPER_ADMIN_ID)
    update = SimpleNamespace(effective_user=user, effective_message=message)

    await ui.text_router(update, SimpleNamespace(user_data={}))

    state = await ui.get_state(SUPER_ADMIN_ID)
    assert state == ("meeting_date", {"title": "future"})
    assert message.replies[-1][0] == await service.render_text("admin.prompt.date")
    markup = message.replies[-1][1]
    assert markup.inline_keyboard[0][0].callback_data == "stateback:1"


@pytest.mark.asyncio
async def test_meeting_creation_requests_content_and_editing_changes_only_selected_field(
    service, db
):
    await service.add_member(SUPER_ADMIN_ID, 200, "عضو")
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    local_start = (utc_now() + timedelta(days=3)).astimezone(service.zone)
    date_text = local_start.strftime("%d.%m.%Y")
    time_text = local_start.strftime("%H:%M")
    await ui.set_state(
        SUPER_ADMIN_ID,
        "meeting_time",
        {"title": "مجلس الأحد", "date": date_text},
    )

    time_message = NavigationMessage(time_text)
    await ui.text_router(
        SimpleNamespace(
            effective_user=SimpleNamespace(id=SUPER_ADMIN_ID),
            effective_message=time_message,
        ),
        SimpleNamespace(user_data={}),
    )
    state = await ui.get_state(SUPER_ADMIN_ID)
    assert state[0] == "meeting_content"
    assert time_message.replies[-1][0] == await service.render_text("admin.prompt.content")

    content_message = NavigationMessage("مراجعة الفصل الأول ومناقشة الأسئلة")
    await ui.text_router(
        SimpleNamespace(
            effective_user=SimpleNamespace(id=SUPER_ADMIN_ID),
            effective_message=content_message,
        ),
        SimpleNamespace(user_data={}),
    )
    meeting = await service.next_meeting()
    original_title = meeting["title"]
    original_start = meeting["starts_at_utc"]
    assert meeting["content"] == "مراجعة الفصل الأول ومناقشة الأسئلة"

    query = NavigationQuery()
    update = SimpleNamespace(
        callback_query=query, effective_user=SimpleNamespace(id=SUPER_ADMIN_ID)
    )
    await ui._dispatch_callback(update, SimpleNamespace(), f"editmeet:{meeting['id']}")
    callbacks = [
        button.callback_data
        for row in query.edits[-1][1].inline_keyboard
        for button in row
    ]
    assert f"editfield:{meeting['id']}:title" in callbacks
    assert f"editfield:{meeting['id']}:content" in callbacks
    assert f"deletemeetask:{meeting['id']}" in callbacks

    await ui._dispatch_callback(
        update, SimpleNamespace(), f"editfield:{meeting['id']}:content"
    )
    edit_message = NavigationMessage("مناقشة الفصل الثاني فقط")
    await ui.text_router(
        SimpleNamespace(
            effective_user=SimpleNamespace(id=SUPER_ADMIN_ID),
            effective_message=edit_message,
        ),
        SimpleNamespace(user_data={}),
    )
    updated = await db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting["id"],))
    assert updated["content"] == "مناقشة الفصل الثاني فقط"
    assert updated["title"] == original_title
    assert updated["starts_at_utc"] == original_start
    assert await db.fetchone(
        """SELECT id FROM notifications
           WHERE notification_type='meeting_changed' AND recipient_telegram_id=200"""
    )


@pytest.mark.asyncio
async def test_upcoming_meeting_delete_requires_confirmation_and_notifies_members(service, db):
    member_id = await service.add_member(SUPER_ADMIN_ID, 200, "عضو")
    meeting_id = await service.create_meeting(
        SUPER_ADMIN_ID,
        "مجلس قابل للحذف",
        utc_now() + timedelta(days=2),
        "محتوى المجلس",
    )
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    query = NavigationQuery()
    update = SimpleNamespace(
        callback_query=query, effective_user=SimpleNamespace(id=SUPER_ADMIN_ID)
    )

    await ui._dispatch_callback(update, SimpleNamespace(), f"deletemeetask:{meeting_id}")
    confirm_callbacks = [
        button.callback_data
        for row in query.edits[-1][1].inline_keyboard
        for button in row
    ]
    assert f"deletemeet:{meeting_id}" in confirm_callbacks
    assert f"editmeet:{meeting_id}" in confirm_callbacks

    await ui._dispatch_callback(update, SimpleNamespace(), f"deletemeet:{meeting_id}")
    assert not await db.fetchone("SELECT id FROM meetings WHERE id=?", (meeting_id,))
    notice = await db.fetchone(
        """SELECT notification_type, payload_json FROM notifications
           WHERE recipient_telegram_id=200 AND idempotency_key=?""",
        (f"meeting-deleted:{meeting_id}:member:{member_id}",),
    )
    assert notice["notification_type"] == "meeting_deleted"
    assert "مجلس قابل للحذف" in json.loads(notice["payload_json"])["text"]


@pytest.mark.asyncio
async def test_attendance_history_shows_meeting_content_in_spaced_blocks(service, db):
    member_id = await service.add_member(SUPER_ADMIN_ID, 200, "عضو")
    older_start = utc_now() - timedelta(days=14)
    newer_start = utc_now() - timedelta(days=7)
    older = await insert_meeting(db, title="مجلس الأحد", start=older_start, finalized=True)
    newer = await insert_meeting(db, title="مجلس تجريبي", start=newer_start, finalized=True)
    await db.execute("UPDATE meetings SET content='مناقشة موضوع المرض' WHERE id=?", (older,))
    await db.execute("UPDATE meetings SET content='مراجعة المحور التجريبي' WHERE id=?", (newer,))
    await insert_attendance(db, older, member_id, "excused_illness", 0, 0)
    await insert_attendance(db, newer, member_id, "present", 0, 0)
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    message = NavigationMessage("")

    await ui.show_attendance(
        SimpleNamespace(effective_user=SimpleNamespace(id=200), effective_message=message)
    )

    output = message.replies[-1][0]
    assert "✅ مجلس تجريبي" in output
    assert "| حاضر\nمحتوى المجلس: مراجعة المحور التجريبي" in output
    assert "\n\n🤒 مجلس الأحد" in output
    assert "| معتذر — مرض\nمحتوى المجلس: مناقشة موضوع المرض" in output


@pytest.mark.asyncio
async def test_reports_show_paginated_eligibility_watchlist_and_open_member_profile(service, db):
    danger_id = await service.add_member(SUPER_ADMIN_ID, 200, "عضو مستحق")
    warning_id = await service.add_member(SUPER_ADMIN_ID, 201, "عضو قريب")
    safe_id = await service.add_member(SUPER_ADMIN_ID, 202, "عضو آمن")
    meetings = [
        await insert_meeting(
            db,
            title=f"مجلس {index}",
            start=utc_now() - timedelta(days=28 - index * 7),
            finalized=True,
        )
        for index in range(4)
    ]
    for index, meeting_id in enumerate(meetings):
        await insert_attendance(
            db,
            meeting_id,
            danger_id,
            "absent_unexcused" if index < 2 else "present",
            1 if index < 2 else 0,
            1 if index < 2 else 0,
        )
        await insert_attendance(
            db,
            meeting_id,
            warning_id,
            "excused_other" if index < 2 else "present",
            1 if index < 2 else 0,
            0,
        )
        await insert_attendance(
            db,
            meeting_id,
            safe_id,
            "excused_other" if index == 0 else "present",
            1 if index == 0 else 0,
            0,
        )
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )
    query = NavigationQuery()
    await ui._show_reports(query)
    report_callbacks = [
        button.callback_data
        for row in query.edits[-1][1].inline_keyboard
        for button in row
    ]
    assert "eligibilityrisk:0" in report_callbacks

    update = SimpleNamespace(
        callback_query=query, effective_user=SimpleNamespace(id=SUPER_ADMIN_ID)
    )
    await ui._dispatch_callback(update, SimpleNamespace(), "eligibilityrisk:0")
    text, markup = query.edits[-1]
    assert text.index("عضو مستحق") < text.index("عضو قريب")
    assert "عضو آمن" not in text
    assert "رصيد الغياب المحتسب: 2/3" in text
    assert "الغياب دون اعتذار: 2/2" in text
    callbacks = [
        button.callback_data for row in markup.inline_keyboard for button in row
    ]
    assert f"riskmember:{danger_id}:0" in callbacks

    await ui._dispatch_callback(update, SimpleNamespace(), f"riskmember:{danger_id}:0")
    profile_callbacks = [
        button.callback_data
        for row in query.edits[-1][1].inline_keyboard
        for button in row
    ]
    assert "eligibilityrisk:0" in profile_callbacks


@pytest.mark.asyncio
async def test_existing_member_gets_one_recoverable_added_notification_with_keyboard(service, db):
    member_id = await service.add_member(SUPER_ADMIN_ID, 200, "member")
    ui = TelegramUI(
        db,
        service,
        NotificationService(
            db, NavigationBot(), SUPER_ADMIN_ID, template_renderer=service.render_text
        ),
        BackupService(db),
    )

    assert await ui.recover_member_added_notifications() == 1
    assert await ui.recover_member_added_notifications() == 0
    row = await db.fetchone(
        """SELECT payload_json, status FROM notifications
           WHERE idempotency_key=?""",
        (f"member-added:{member_id}",),
    )
    payload = json.loads(row["payload_json"])
    assert row["status"] == "pending"
    assert payload["text"] == await service.render_text("member.added", member_name="member")
    assert await service.render_text("button.next_meeting") in payload["reply_keyboard"][0]


@pytest.mark.asyncio
async def test_eligibility_labels_do_not_expose_internal_a_b_names(service):
    counted = await service.render_text("eligibility.rule.counted_absence")
    unexcused = await service.render_text("eligibility.rule.unexcused_absence")
    summary = await service.render_text("attendance.summary", rows="-", count_a=1, count_b=1)
    assert counted == "رصيد الغياب المحتسب"
    assert unexcused == "رصيد الغياب دون اعتذار"
    assert "عداد A" not in summary
    assert "عداد B" not in summary
