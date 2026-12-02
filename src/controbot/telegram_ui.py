from __future__ import annotations

import json
import logging
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .backup import BackupError, BackupService
from .business import BusinessError, BusinessService, ConflictError, PermissionDenied
from .database import Database
from .enums import AttendanceStatus, DecisionStatus, ExcuseType, Role
from .notifications import NotificationService
from .time_utils import berlin_datetime, from_utc_iso, to_utc_iso, utc_now

logger = logging.getLogger(__name__)


class _ReplyQueryAdapter:
    """Let reply-keyboard navigation reuse section rendering without editing old messages."""

    def __init__(self, message, user) -> None:
        self.message = message
        self.from_user = user

    async def edit_message_text(self, text: str, reply_markup=None) -> None:
        await self.message.reply_text(text, reply_markup=reply_markup)


class TelegramUI:
    def __init__(
        self,
        db: Database,
        business: BusinessService,
        notifications: NotificationService,
        backup: BackupService,
    ) -> None:
        self.db = db
        self.business = business
        self.notifications = notifications
        self.backup = backup

    def install(self, application) -> None:
        application.add_handler(CommandHandler("start", self.start))
        application.add_handler(CommandHandler("help", self.help))
        application.add_handler(CommandHandler("cancel", self.cancel))
        application.add_handler(CommandHandler("admin", self.show_admin_menu))
        application.add_handler(
            CommandHandler("repair_membership_history", self.repair_membership_history_command)
        )
        application.add_handler(CallbackQueryHandler(self.callback_router))
        application.add_handler(MessageHandler(filters.Document.ALL, self.document_router))
        application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.text_router))

    async def t(self, key: str, **values: Any) -> str:
        return await self.business.render_text(key, **values)

    async def excuse_label(self, value: ExcuseType | str) -> str:
        key = value.value if isinstance(value, ExcuseType) else value
        return await self.t(f"label.excuse.{key}")

    async def attendance_label(self, status: str) -> str:
        return await self.t(f"label.attendance.{status}")

    async def _recorded_attendance_label(self, status: str, attendance_mode: str | None) -> str:
        if status == "present" and attendance_mode == "online":
            return await self.t("label.attendance.online")
        return await self.attendance_label(status)

    async def fine_reason_label(self, reason: str) -> str:
        return await self.t(f"label.fine.{reason}")

    async def fine_status_label(self, status: str) -> str:
        label = await self.t(f"label.fine.{status}")
        icon = self._fine_status_icon(status)
        return label if label.startswith(icon) else f"{icon} {label}"

    async def eligibility_rule_label(self, rule: str) -> str:
        key = "counted_absence" if rule == "A" else "unexcused_absence"
        return await self.t(f"eligibility.rule.{key}")

    async def back_button(self, callback_data: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(await self.t("button.back"), callback_data=callback_data)

    async def back_markup(self, callback_data: str) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup([[await self.back_button(callback_data)]])

    async def main_keyboard(self, telegram_id: int) -> ReplyKeyboardMarkup:
        rows: list[list[str]] = []
        member = await self.business.member_by_telegram_id(telegram_id)
        if member and member["status"] == "active":
            rows.extend(
                [
                    [await self.t("button.next_meeting"), await self.t("button.attendance")],
                    [await self.t("button.fines"), await self.t("button.rules")],
                ]
            )
        role = await self.business.role_for(telegram_id)
        if role in {Role.ADMIN, Role.SUPER_ADMIN}:
            rows.append([await self.t("button.admin")])
        return ReplyKeyboardMarkup(rows or [["/start"]], resize_keyboard=True, is_persistent=False)

    async def admin_keyboard(self, telegram_id: int) -> ReplyKeyboardMarkup:
        role = await self.business.require_role(telegram_id, Role.ADMIN, Role.SUPER_ADMIN)
        if role == Role.ADMIN:
            can_attendance, can_finance = await self.business.admin_permissions(telegram_id)
            rows = []
            if can_attendance:
                rows.append([await self.t("admin.button.attendance")])
            if can_finance:
                rows.append(
                    [await self.t("admin.button.fines"), await self.t("admin.button.reports")]
                )
        else:
            rows = [
                [await self.t("admin.button.meetings"), await self.t("admin.button.attendance")],
                [await self.t("admin.button.members"), await self.t("admin.button.admins")],
                [await self.t("admin.button.approvals"), await self.t("admin.button.fines")],
                [await self.t("admin.button.freezes"), await self.t("admin.button.settings")],
                [await self.t("admin.button.texts"), await self.t("admin.button.refresh")],
                [await self.t("admin.button.backup"), await self.t("admin.button.reports")],
            ]
        rows.append([await self.t("button.back")])
        return ReplyKeyboardMarkup(rows, resize_keyboard=True, is_persistent=False)

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        message = update.effective_message
        if not user or not message:
            return
        member = await self.business.member_by_telegram_id(user.id)
        role = await self.business.role_for(user.id)
        token = (
            context.args[0][5:] if context.args and context.args[0].startswith("join_") else None
        )
        if token:
            if member and member["status"] == "active":
                await message.reply_text(
                    await self.t("join.already_active"),
                    reply_markup=await self.main_keyboard(user.id),
                )
                return
            if not await self.business.join_link_available(token):
                await message.reply_text(await self.t("join.invalid"))
                return
            await self.set_state(user.id, "join_name", {"token": token})
            await message.reply_text(await self.t("join.prompt.name"))
            return
        if not member and role not in {Role.ADMIN, Role.SUPER_ADMIN}:
            await message.reply_text(await self.t("welcome.unknown", telegram_id=user.id))
            return
        text = (
            await self.t("welcome.member", member_name=member["display_name"])
            if member
            else await self.t("admin.menu")
        )
        await message.reply_text(text, reply_markup=await self.main_keyboard(user.id))

    async def help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if update.effective_message:
            await update.effective_message.reply_text(await self.t("help"))

    async def cancel(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if update.effective_user:
            await self.clear_state(update.effective_user.id)
        if update.effective_message:
            await update.effective_message.reply_text(await self.t("cancelled"))

    async def repair_membership_history_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        user, message = update.effective_user, update.effective_message
        if not user or not message:
            return
        try:
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
        except PermissionDenied:
            await message.reply_text(await self.t("unauthorized"))
            return
        member_count, extra_periods = await self.business.membership_history_repair_preview(user.id)
        if not member_count:
            await message.reply_text(await self.t("membership_repair.none"))
            return
        await message.reply_text(
            await self.t(
                "membership_repair.preview",
                member_count=member_count,
                extra_periods=extra_periods,
            ),
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            await self.t("label.confirm"),
                            callback_data="repairmemberships:confirm",
                        ),
                        InlineKeyboardButton(
                            await self.t("label.cancel"), callback_data="adminhome:1"
                        ),
                    ]
                ]
            ),
        )

    async def text_router(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        message = update.effective_message
        if not user or not message or message.text is None:
            return
        aliases = await self._button_aliases()
        action = aliases.get(message.text)
        state = await self.get_state(user.id)
        if state and action == "main":
            await self._state_back(
                _ReplyQueryAdapter(message, user), user.id, context, state[0], state[1]
            )
            return
        if state and action:
            await self.clear_state(user.id)
        elif state:
            await self.handle_state_input(update, context, state[0], state[1])
            return
        if action == "next_meeting":
            await self.show_next_meeting(update)
        elif action == "attendance":
            await self.show_attendance(update)
        elif action == "fines":
            await self.show_fines(update)
        elif action == "rules":
            await message.reply_text(await self.t("rules"))
        elif action == "admin":
            await self.show_admin_menu(update)
        elif action == "main":
            await message.reply_text(
                await self.t(
                    "welcome.member",
                    member_name=(await self.business.member_by_telegram_id(user.id))[
                        "display_name"
                    ],
                )
                if await self.business.member_by_telegram_id(user.id)
                else await self.t("help"),
                reply_markup=await self.main_keyboard(user.id),
            )
        elif action and action.startswith("admin_section:"):
            section = action.split(":", 1)[1]
            adapter = _ReplyQueryAdapter(message, user)
            adapted_update = SimpleNamespace(callback_query=adapter, effective_user=user)
            await self._admin_callback(adapted_update, context, [section])
        else:
            await message.reply_text(await self.t("help"))

    async def _button_aliases(self) -> dict[str, str]:
        keys = {
            "button.next_meeting": "next_meeting",
            "button.attendance": "attendance",
            "button.fines": "fines",
            "button.rules": "rules",
            "button.admin": "admin",
            "button.back": "main",
            "admin.button.meetings": "admin_section:meetings",
            "admin.button.attendance": "admin_section:attendance",
            "admin.button.members": "admin_section:members",
            "admin.button.admins": "admin_section:admins",
            "admin.button.approvals": "admin_section:approvals",
            "admin.button.fines": "admin_section:fines",
            "admin.button.freezes": "admin_section:freezes",
            "admin.button.settings": "admin_section:settings",
            "admin.button.texts": "admin_section:texts",
            "admin.button.refresh": "admin_section:refresh",
            "admin.button.backup": "admin_section:backup",
            "admin.button.reports": "admin_section:reports",
            "admin.button.online_access": "admin_section:onlineaccess",
        }
        result: dict[str, str] = {}
        for key, action in keys.items():
            row = await self.db.fetchone("SELECT value FROM text_templates WHERE key=?", (key,))
            if row:
                result[row["value"]] = action
            history = await self.db.fetchall(
                "SELECT old_value, new_value FROM text_template_history WHERE template_key=? ORDER BY id DESC LIMIT 10",
                (key,),
            )
            for item in history:
                result[item["old_value"]] = action
                result[item["new_value"]] = action
        return result

    async def _state_back(
        self,
        responder,
        user_id: int,
        context: ContextTypes.DEFAULT_TYPE,
        state: str,
        data: dict[str, Any],
    ) -> None:
        previous: dict[str, tuple[str, str, dict[str, Any]]] = {
            "meeting_date": ("meeting_title", "admin.prompt.title", {}),
            "meeting_time": ("meeting_date", "admin.prompt.date", {"title": data.get("title")}),
            "meeting_content": (
                "meeting_time",
                "admin.prompt.time",
                {"title": data.get("title"), "date": data.get("date")},
            ),
            "member_name": ("member_id", "admin.prompt.member_id", {}),
            "admin_name": ("admin_id", "admin.prompt.admin_id", {}),
            "freeze_end": (
                "freeze_start",
                "admin.prompt.freeze_start",
                {"member_id": data.get("member_id")},
            ),
            "adjust_fine_reason": (
                "adjust_fine_amount",
                "admin.prompt.fine_amount",
                {"fine_id": data.get("fine_id")},
            ),
        }
        if state in {
            "edit_meeting_title",
            "edit_meeting_date",
            "edit_meeting_time",
            "edit_meeting_content",
        }:
            await self.clear_state(user_id)
            await self._show_meeting_edit_fields(responder, int(data["meeting_id"]))
            return
        if state == "freeze_start":
            await self.clear_state(user_id)
            await self._show_freeze_member_picker(responder)
            return
        if state == "correction_reason":
            await self.clear_state(user_id)
            await self._show_correction_statuses(
                responder,
                int(data["meeting_id"]),
                int(data["member_id"]),
            )
            return
        if state == "excuse_reason":
            await self.clear_state(user_id)
            view = await self._member_meeting_view(user_id, int(data["meeting_id"]))
            if view:
                await responder.edit_message_text(view[0], reply_markup=view[1])
            return
        step = previous.get(state)
        if step:
            previous_state, prompt_key, previous_data = step
            clean_data = {key: value for key, value in previous_data.items() if value is not None}
            await self.set_state(user_id, previous_state, clean_data)
            await responder.edit_message_text(
                await self.t(prompt_key),
                reply_markup=await self.back_markup("stateback:1"),
            )
            return

        section_by_state = {
            "meeting_title": "meetings",
            "meeting_content": "meetings",
            "member_id": "members",
            "admin_id": "admins",
            "grace_minutes": "settings",
            "edit_text": "texts",
            "text_search": "texts",
            "waive_reason": "fines",
            "adjust_fine_amount": "fines",
            "settlement_reason": "fines",
            "edit_meeting_title": "meetings",
            "edit_meeting_date": "meetings",
            "edit_meeting_time": "meetings",
            "edit_meeting_content": "meetings",
            "restore_document": "backup",
            "join_uses": "members",
            "online_link": "meetings",
            "setting_integer": "settings",
            "rename_member": "members",
            "excuse_reason": None,
        }
        await self.clear_state(user_id)
        section = section_by_state.get(state)
        if not section:
            await responder.edit_message_text(await self.t("admin.inline_back_hint"))
            return
        adapted_update = SimpleNamespace(
            callback_query=responder,
            effective_user=SimpleNamespace(id=user_id),
        )
        await self._admin_callback(adapted_update, context, [section])

    async def show_next_meeting(self, update: Update) -> None:
        user, message = update.effective_user, update.effective_message
        if not user or not message:
            return
        try:
            view = await self._member_meeting_view(user.id)
        except PermissionDenied:
            await message.reply_text(await self.t("unauthorized"))
            return
        if view is None:
            await message.reply_text(await self.t("meeting.none"))
            return
        text, markup = view
        await message.reply_text(text, reply_markup=markup)

    async def _member_meeting_view(
        self, telegram_id: int, meeting_id: int | None = None
    ) -> tuple[str, InlineKeyboardMarkup | None] | None:
        member = await self.business.member_by_telegram_id(telegram_id)
        if not member:
            raise PermissionDenied("member required")
        meeting = (
            await self.db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
            if meeting_id is not None
            else await self.business.next_meeting()
        )
        if not meeting:
            return None
        local_start = from_utc_iso(meeting["starts_at_utc"]).astimezone(self.business.zone)
        frozen = await self.business.is_frozen_at(
            int(member["id"]), from_utc_iso(meeting["starts_at_utc"])
        )
        excuse = await self.db.fetchone(
            "SELECT * FROM excuses WHERE meeting_id=? AND member_id=? AND withdrawn_at_utc IS NULL",
            (meeting["id"], member["id"]),
        )
        online = await self.db.fetchone(
            "SELECT 1 FROM online_attendance_requests WHERE meeting_id=? AND member_id=?",
            (meeting["id"], member["id"]),
        )
        if frozen:
            status = await self.attendance_label("frozen")
        elif online:
            status = await self.t("label.attendance.online")
        elif excuse:
            status = await self.attendance_label(f"excused_{excuse['excuse_type']}")
        else:
            status = await self.t("label.member.expected")
        text = await self.t(
            "meeting.member_view",
            meeting_title=meeting["title"],
            meeting_date=local_start.strftime("%d.%m.%Y"),
            meeting_time=local_start.strftime("%H:%M"),
            meeting_content=meeting["content"] or await self.t("label.not_set"),
            member_status=status,
        )
        buttons: list[list[InlineKeyboardButton]] = []
        if excuse:
            buttons.append(
                [
                    InlineKeyboardButton(
                        await self.t("button.withdraw"), callback_data=f"wdnow:{excuse['id']}"
                    )
                ]
            )
        elif not frozen and not online:
            buttons.append(
                [
                    InlineKeyboardButton(
                        await self.t("button.excuse"), callback_data=f"excuse:{meeting['id']}"
                    )
                ]
            )
            if meeting["lateness_enabled"]:
                deadline = from_utc_iso(meeting["starts_at_utc"]) + timedelta(
                    minutes=meeting["lateness_grace_minutes"]
                )
                if utc_now() <= deadline:
                    buttons.append(
                        [
                            InlineKeyboardButton(
                                await self.t("button.late"), callback_data=f"late:{meeting['id']}"
                            )
                        ]
                    )
        if not online:
            buttons.append(
                [
                    InlineKeyboardButton(
                        await self.t("button.online"), callback_data=f"onlineask:{meeting['id']}"
                    )
                ]
            )
        return text, InlineKeyboardMarkup(buttons) if buttons else None

    async def show_attendance(self, update: Update) -> None:
        user, message = update.effective_user, update.effective_message
        if not user or not message:
            return
        member = await self.business.member_by_telegram_id(user.id)
        if not member:
            await message.reply_text(await self.t("unauthorized"))
            return
        rows = await self.business.attendance_history(int(member["id"]), 4)
        if not rows:
            await message.reply_text(await self.t("attendance.empty"))
            return
        rendered_rows = []
        for row in rows:
            icon = {
                "present": "✅",
                "excused_illness": "🤒",
                "excused_travel": "✈️",
                "excused_other": "📝",
                "absent_unexcused": "❌",
                "late_reported_no_show": "⏳",
                "late_unreported_arrived": "⌛",
                "frozen": "⏸️",
                "admin_exception": "🛡️",
            }.get(row["status"], "•")
            if row["status"] == "present" and row["attendance_mode"] == "online":
                icon = "🌐"
                label = await self.t("label.attendance.online")
            else:
                label = await self.attendance_label(row["status"])
            if label.startswith(icon):
                label = label[len(icon) :].strip()
            meeting_text = self._meeting_title_with_date(row["title"], row["starts_at_utc"])
            content = row["content"].strip() or await self.t("label.not_set")
            rendered_rows.append(
                await self.t(
                    "attendance.row",
                    status_icon=icon,
                    meeting_text=meeting_text,
                    attendance_label=label,
                    meeting_content=content,
                )
            )
        rendered = "\n\n".join(rendered_rows)
        eligibility = await self.business.eligibility(int(member["id"]))
        await message.reply_text(
            await self.t(
                "attendance.summary",
                rows=rendered,
                count_a=eligibility.count_a,
                count_b=eligibility.count_b,
            )
        )

    async def show_fines(self, update: Update) -> None:
        user, message = update.effective_user, update.effective_message
        if not user or not message:
            return
        member = await self.business.member_by_telegram_id(user.id)
        if not member:
            await message.reply_text(await self.t("unauthorized"))
            return
        rows = await self.business.member_fines(int(member["id"]))
        if not rows:
            await message.reply_text(await self.t("fines.empty"))
            return
        rendered_rows = []
        for row in rows:
            meeting_text = self._meeting_title_with_date(row["title"], row["starts_at_utc"])
            status = await self.fine_status_label(row["status"])
            value = f" — {row['amount_cents'] / 100:.2f} €" if row["status"] == "unpaid" else ""
            rendered_rows.append(f"• {meeting_text}\n  {status}{value}")
        rendered = "\n".join(rendered_rows)
        remaining = sum(r["amount_cents"] for r in rows if r["status"] == "unpaid")
        await message.reply_text(
            await self.t(
                "fines.summary",
                rows=rendered,
                remaining=f"{remaining / 100:.2f}",
            )
        )

    async def show_admin_menu(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE | None = None
    ) -> None:
        user, message = update.effective_user, update.effective_message
        if not user or not message:
            return
        role = await self.business.role_for(user.id)
        if role not in {Role.ADMIN, Role.SUPER_ADMIN}:
            await message.reply_text(await self.t("unauthorized"))
            return
        await message.reply_text(
            await self.t("admin.reply_keyboard_ready"),
            reply_markup=await self.admin_keyboard(user.id),
        )

    async def callback_router(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        user = update.effective_user
        if not query or not user or not query.data:
            return
        await query.answer()
        try:
            await self._dispatch_callback(update, context, query.data)
        except PermissionDenied:
            await query.answer(await self.t("unauthorized"), show_alert=True)
        except (BusinessError, ConflictError):
            await query.answer(await self.t("admin.error.invalid_action"), show_alert=True)

    async def _dispatch_callback(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, data: str
    ) -> None:
        query, user = update.callback_query, update.effective_user
        assert query and user
        parts = data.split(":")
        action = parts[0]
        if action == "repairmemberships":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            backup_name = f"membership-history-before-{utc_now().strftime('%Y%m%d-%H%M%S')}.db"
            backup_path = self.db.path.parent / "backups" / backup_name
            await self.backup.export(backup_path)
            repaired_members = await self.business.repair_membership_history(user.id)
            for member in repaired_members:
                await self.notifications.enqueue(
                    f"membership-history-repaired:{member['id']}",
                    int(member["telegram_id"]),
                    "member_updated",
                    await self.t("membership_repair.member_notice"),
                )
            await query.edit_message_text(
                await self.t(
                    "membership_repair.done",
                    member_count=len(repaired_members),
                    backup_name=backup_name,
                ),
                reply_markup=await self.back_markup("admin:members"),
            )
        elif action == "excuse":
            meeting_id = int(parts[1])
            keyboard = [
                [
                    InlineKeyboardButton(
                        await self.excuse_label(kind),
                        callback_data=f"exctype:{meeting_id}:{kind.value}",
                    )
                ]
                for kind in ExcuseType
            ]
            keyboard.append(
                [
                    InlineKeyboardButton(
                        await self.t("button.back"), callback_data=f"membermeeting:{meeting_id}"
                    )
                ]
            )
            await query.edit_message_text(
                await self.t("excuse.choose_type"), reply_markup=InlineKeyboardMarkup(keyboard)
            )
        elif action == "exctype":
            meeting_id, kind = int(parts[1]), parts[2]
            meeting = await self.db.fetchone(
                "SELECT starts_at_utc FROM meetings WHERE id=?", (meeting_id,)
            )
            if not meeting:
                raise BusinessError("meeting not found")
            threshold = int(await self.business.get_setting("excuse_late_threshold_hours", "12"))
            is_late = utc_now() > from_utc_iso(meeting["starts_at_utc"]) - timedelta(
                hours=threshold
            )
            if is_late:
                keyboard = InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                await self.t("label.yes"),
                                callback_data=f"exsave:{meeting_id}:{kind}:1",
                            ),
                            InlineKeyboardButton(
                                await self.t("label.no"),
                                callback_data=f"exsave:{meeting_id}:{kind}:0",
                            ),
                        ],
                        [
                            InlineKeyboardButton(
                                await self.t("button.back"), callback_data=f"excuse:{meeting_id}"
                            )
                        ],
                    ]
                )
                await query.edit_message_text(
                    await self.t("excuse.ask_emergency"), reply_markup=keyboard
                )
            elif kind == ExcuseType.OTHER:
                await self.set_state(
                    user.id, "excuse_reason", {"meeting_id": meeting_id, "kind": kind}
                )
                await query.edit_message_text(
                    await self.t("excuse.ask_reason"),
                    reply_markup=await self.back_markup("stateback:1"),
                )
            else:
                await self._save_excuse(query, user.id, meeting_id, ExcuseType(kind), False)
        elif action == "exsave":
            meeting_id, kind, emergency = int(parts[1]), ExcuseType(parts[2]), parts[3] == "1"
            if kind == ExcuseType.OTHER and not emergency:
                await self.set_state(
                    user.id, "excuse_reason", {"meeting_id": meeting_id, "kind": kind.value}
                )
                await query.edit_message_text(
                    await self.t("excuse.ask_reason"),
                    reply_markup=await self.back_markup("stateback:1"),
                )
            else:
                await self._save_excuse(query, user.id, meeting_id, kind, emergency)
        elif action == "wdnow":
            excuse = await self.db.fetchone(
                """SELECT e.meeting_id, m.display_name, mt.title FROM excuses e
                   JOIN members m ON m.id=e.member_id JOIN meetings mt ON mt.id=e.meeting_id
                   WHERE e.id=?""",
                (int(parts[1]),),
            )
            await self.business.withdraw_excuse_immediately(user.id, int(parts[1]))
            await query.edit_message_text(
                await self.t("excuse.withdrawn"),
                reply_markup=await self.back_markup(f"membermeeting:{excuse['meeting_id']}"),
            )
            await self.notifications.enqueue(
                f"excuse-withdrawn:{parts[1]}:{to_utc_iso(utc_now())}",
                self.business.super_admin_id,
                "admin_action",
                await self.t(
                    "excuse.member_notice",
                    member_name=excuse["display_name"],
                    meeting_title=excuse["title"],
                    action=await self.t("excuse.action.withdrawn"),
                ),
            )
        elif action == "onlineask":
            meeting_id = int(parts[1])
            member = await self.business.member_by_telegram_id(user.id)
            meeting = await self.db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
            if not meeting or not meeting["online_url"]:
                await query.edit_message_text(
                    await self.t("online.unavailable"),
                    reply_markup=await self.back_markup(f"membermeeting:{meeting_id}"),
                )
                return
            if await self.business.is_frozen_at(
                int(member["id"]), from_utc_iso(meeting["starts_at_utc"])
            ):
                await query.edit_message_text(
                    await self.t("online.frozen"),
                    reply_markup=await self.back_markup(f"membermeeting:{meeting_id}"),
                )
                return
            excuse = await self.db.fetchone(
                "SELECT 1 FROM excuses WHERE meeting_id=? AND member_id=? AND withdrawn_at_utc IS NULL",
                (meeting_id, member["id"]),
            )
            if excuse:
                await query.edit_message_text(
                    await self.t("online.excused"),
                    reply_markup=await self.back_markup(f"membermeeting:{meeting_id}"),
                )
                return
            await query.edit_message_text(
                await self.t("online.confirm"),
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                await self.t("label.confirm"),
                                callback_data=f"onlineconfirm:{meeting_id}",
                            ),
                            InlineKeyboardButton(
                                await self.t("label.cancel"),
                                callback_data=f"membermeeting:{meeting_id}",
                            ),
                        ]
                    ]
                ),
            )
        elif action == "onlineconfirm":
            meeting_id = int(parts[1])
            try:
                online_url = await self.business.request_online_link(user.id, meeting_id)
            except ConflictError as exc:
                key = "online.used"
                if "frozen" in str(exc):
                    key = "online.frozen"
                elif "excuse" in str(exc):
                    key = "online.excused"
                await query.edit_message_text(
                    await self.t(key),
                    reply_markup=await self.back_markup(f"membermeeting:{meeting_id}"),
                )
                return
            row = await self.db.fetchone(
                """SELECT m.display_name, mt.title FROM members m JOIN meetings mt ON mt.id=?
                   WHERE m.telegram_id=?""",
                (meeting_id, user.id),
            )
            await query.edit_message_text(
                await self.t("online.delivered", online_url=online_url),
                reply_markup=await self.back_markup(f"membermeeting:{meeting_id}"),
            )
            await self.notifications.enqueue(
                f"online-request:{meeting_id}:{user.id}",
                self.business.super_admin_id,
                "admin_action",
                await self.t(
                    "online.admin_notice",
                    member_name=row["display_name"],
                    meeting_title=row["title"],
                ),
            )
        elif action == "late":
            await self.business.report_lateness(user.id, int(parts[1]))
            row = await self.db.fetchone(
                """SELECT m.display_name, mt.title FROM members m JOIN meetings mt ON mt.id=?
                   WHERE m.telegram_id=?""",
                (int(parts[1]), user.id),
            )
            await query.edit_message_text(
                await self.t("late.saved"),
                reply_markup=await self.back_markup(f"membermeeting:{parts[1]}"),
            )
            await self.notifications.enqueue(
                f"lateness-report:{parts[1]}:{user.id}",
                self.business.super_admin_id,
                "admin_action",
                await self.t(
                    "late.admin_notice", member_name=row["display_name"], meeting_title=row["title"]
                ),
            )
        elif action == "membermeeting":
            view = await self._member_meeting_view(user.id, int(parts[1]))
            if view is None:
                await query.edit_message_text(await self.t("meeting.none"))
            else:
                await query.edit_message_text(view[0], reply_markup=view[1])
        elif action == "adminhome":
            await query.edit_message_text(await self.t("admin.inline_back_hint"))
        elif action == "flowcancel":
            await self.clear_state(user.id)
            await self._admin_callback(update, context, [parts[1]])
        elif action == "stateback":
            state = await self.get_state(user.id)
            if state:
                await self._state_back(query, user.id, context, state[0], state[1])
            else:
                await query.edit_message_text(await self.t("admin.inline_back_hint"))
        elif action == "admin":
            await self._admin_callback(update, context, parts[1:])
        elif action == "draft":
            await self.business.set_attendance_draft(
                user.id, int(parts[1]), int(parts[2]), parts[3]
            )
            member = await self.db.fetchone(
                "SELECT display_name FROM members WHERE id=?", (int(parts[2]),)
            )
            await query.answer(
                await self.t(
                    "admin.attendance.draft_saved",
                    member_name=member["display_name"],
                    attendance_status=await self.t(f"label.draft.{parts[3]}"),
                ),
                show_alert=False,
            )
            await self._show_attendance_members(query, int(parts[1]))
        elif action == "preview":
            summary = await self.business.preview_finalize(user.id, int(parts[1]))
            detail = await self._attendance_report_text(int(parts[1]))
            text = (
                (
                    await self.t(
                        "meeting.finalize_preview",
                        present_count=summary.present,
                        absent_count=summary.absent,
                        excused_count=summary.excused,
                        fine_count=summary.fines,
                    )
                )
                + "\n\n"
                + detail
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                await self.t("admin.button.finalize"),
                                callback_data=f"finalize:{parts[1]}",
                            ),
                            InlineKeyboardButton(
                                await self.t("admin.button.return_edit"),
                                callback_data=f"attlist:{parts[1]}",
                            ),
                        ]
                    ]
                ),
            )
        elif action == "finalize":
            summary = await self.business.finalize_meeting(user.id, int(parts[1]))
            await self._post_finalize_notifications(int(parts[1]))
            await query.edit_message_text(
                await self.t(
                    "meeting.finalized_summary",
                    present_count=summary.present,
                    absent_count=summary.absent,
                    excused_count=summary.excused,
                    fine_count=summary.fines,
                )
            )
            if await self.business.role_for(user.id) == Role.ADMIN:
                await self._notify_admin_action(
                    user.id, "meeting.finalize", await self._attendance_report_text(int(parts[1]))
                )
        elif action == "attlist":
            await self._show_attendance_members(
                query, int(parts[1]), int(parts[2]) if len(parts) > 2 else 0
            )
        elif action == "attpage":
            await self._show_attendance_members(query, int(parts[1]), int(parts[2]))
        elif action == "attreport":
            meeting_id = int(parts[1])
            await query.edit_message_text(
                await self.t(
                    "admin.attendance.report", report=await self._attendance_report_text(meeting_id)
                ),
                reply_markup=await self.back_markup(
                    f"corrmeet:{meeting_id}"
                    if len(parts) > 2 and parts[2] == "1"
                    else f"attlist:{meeting_id}"
                ),
            )
        elif action == "emdec":
            target = await self.db.fetchone(
                """SELECT m.telegram_id, m.display_name, mt.title AS meeting_title
                   FROM excuses e JOIN members m ON m.id=e.member_id
                   JOIN meetings mt ON mt.id=e.meeting_id WHERE e.id=?""",
                (int(parts[1]),),
            )
            await self.business.decide_emergency(user.id, int(parts[1]), parts[2] == "1")
            if target:
                key = "emergency.approved" if parts[2] == "1" else "emergency.rejected"
                await self.notifications.enqueue(
                    f"emergency-decision:{parts[1]}",
                    int(target["telegram_id"]),
                    "emergency_decision",
                    await self.t(key),
                )
            await query.edit_message_text(
                await self.t(
                    "admin.success",
                    action=await self.t("admin.action.emergency_decision"),
                    details=f"{target['display_name']} — {target['meeting_title']} — {await self.t(key)}",
                ),
                reply_markup=await self.back_markup("admin:approvals"),
            )
        elif action == "wddec":
            target = await self.db.fetchone(
                """SELECT m.telegram_id, m.display_name, mt.title AS meeting_title
                   FROM withdrawal_requests wr JOIN excuses e ON e.id=wr.excuse_id
                   JOIN members m ON m.id=e.member_id JOIN meetings mt ON mt.id=e.meeting_id
                   WHERE wr.id=?""",
                (int(parts[1]),),
            )
            financial_conflict = await self.business.decide_withdrawal(
                user.id, int(parts[1]), parts[2] == "1"
            )
            if target:
                key = "excuse.withdraw_approved" if parts[2] == "1" else "excuse.withdraw_rejected"
                await self.notifications.enqueue(
                    f"withdrawal-decision:{parts[1]}",
                    int(target["telegram_id"]),
                    "withdrawal_decision",
                    await self.t(key),
                )
            suffix = await self.t("admin.correction.payment_conflict") if financial_conflict else ""
            await query.edit_message_text(
                (
                    await self.t(
                        "admin.success",
                        action=await self.t("admin.action.withdrawal_decision"),
                        details=f"{target['display_name']} — {target['meeting_title']} — {await self.t(key)}",
                    )
                )
                + suffix,
                reply_markup=await self.back_markup("admin:approvals"),
            )
        elif action == "payfine":
            before = await self.db.fetchone("SELECT * FROM fines WHERE id=?", (int(parts[1]),))
            await self.business.record_payment(user.id, int(parts[1]))
            await self._notify_finance_change(
                user.id, int(parts[1]), await self.t("admin.button.pay"), before
            )
            await query.edit_message_text(
                await self.t(
                    "admin.success",
                    action=await self.t("admin.button.pay"),
                    details=f"#{parts[1]}",
                ),
                reply_markup=await self.back_markup("admin:fines"),
            )
        elif action == "reopenfine":
            before = await self.db.fetchone("SELECT * FROM fines WHERE id=?", (int(parts[1]),))
            await self.business.reopen_waived_fine(user.id, int(parts[1]))
            await self._notify_finance_change(
                user.id, int(parts[1]), await self.t("admin.button.reopen"), before
            )
            await query.edit_message_text(
                await self.t(
                    "admin.success",
                    action=await self.t("admin.button.reopen"),
                    details=f"#{parts[1]}",
                ),
                reply_markup=await self.back_markup("admin:fines"),
            )
        elif action == "fineview":
            await self._show_fine_groups(query, parts[1])
        elif action == "fineitems":
            await self._show_fine_items(query, parts[1], int(parts[2]))
        elif action == "fineopen":
            await self._show_fine_detail(query, int(parts[1]), parts[2], int(parts[3]))
        elif action == "waivefine":
            await self.set_state(user.id, "waive_reason", {"fine_id": int(parts[1])})
            await query.edit_message_text(
                await self.t("admin.prompt.waiver_reason"),
                reply_markup=await self.back_markup("flowcancel:fines"),
            )
        elif action == "adjustfine":
            await self.set_state(user.id, "adjust_fine_amount", {"fine_id": int(parts[1])})
            await query.edit_message_text(
                await self.t("admin.prompt.fine_amount"),
                reply_markup=await self.back_markup("flowcancel:fines"),
            )
        elif action == "settlefine":
            settlement_type = "refund_recorded" if parts[2] == "refund" else "credit_recorded"
            await self.set_state(
                user.id,
                "settlement_reason",
                {"fine_id": int(parts[1]), "settlement_type": settlement_type},
            )
            await query.edit_message_text(
                await self.t("admin.prompt.settlement_reason"),
                reply_markup=await self.back_markup("flowcancel:fines"),
            )
        elif action == "remmemberask":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            member = await self.db.fetchone(
                "SELECT display_name FROM members WHERE id=?", (int(parts[1]),)
            )
            await query.edit_message_text(
                await self.t("admin.remove_member.confirm", member_name=member["display_name"]),
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                await self.t("admin.button.confirm_remove"),
                                callback_data=f"remmember:{parts[1]}",
                            ),
                            InlineKeyboardButton(
                                await self.t("label.cancel"), callback_data="admin:listmembers"
                            ),
                        ]
                    ]
                ),
            )
        elif action == "renamemember":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            member = await self.db.fetchone(
                "SELECT id, display_name FROM members WHERE id=? AND status='active'",
                (int(parts[1]),),
            )
            if not member:
                raise BusinessError("active member not found")
            await self.set_state(
                user.id,
                "rename_member",
                {"member_id": int(member["id"]), "old_name": member["display_name"]},
            )
            await query.edit_message_text(
                await self.t("admin.prompt.rename_member", old_name=member["display_name"]),
                reply_markup=await self.back_markup(f"memberprofile:{member['id']}"),
            )
        elif action == "memberprofile":
            await self._show_member_profile(query, int(parts[1]))
        elif action == "removedmemberprofile":
            await self._show_member_profile(
                query, int(parts[1]), back_callback="admin:removedmembers"
            )
        elif action == "remmember":
            member = await self.db.fetchone(
                "SELECT telegram_id, display_name FROM members WHERE id=?", (int(parts[1]),)
            )
            await self.business.remove_member(user.id, int(parts[1]), "telegram_confirmed_removal")
            await self.notifications.enqueue(
                f"member-removed:{parts[1]}:{to_utc_iso(utc_now())}",
                int(member["telegram_id"]),
                "member_updated",
                await self.t("member.removed_notice"),
            )
            await query.edit_message_text(
                await self.t(
                    "admin.success",
                    action=await self.t("admin.button.remove_member"),
                    details=member["display_name"],
                ),
                reply_markup=await self.back_markup("admin:listmembers"),
            )
        elif action == "remadminask":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            await query.edit_message_text(
                await self.t("admin.remove_admin.confirm"),
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                await self.t("label.confirm"), callback_data=f"remadmin:{parts[1]}"
                            ),
                            InlineKeyboardButton(
                                await self.t("label.cancel"), callback_data="admin:admins"
                            ),
                        ]
                    ]
                ),
            )
        elif action == "adminprofile":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            admin = await self.db.fetchone(
                "SELECT * FROM admins WHERE telegram_id=? AND active=1", (int(parts[1]),)
            )
            if not admin:
                raise BusinessError("admin not found")
            permissions = await self._permission_label(
                bool(admin["can_attendance"]), bool(admin["can_finance"])
            )
            await query.edit_message_text(
                await self.t(
                    "admin.admin_row", admin_name=admin["display_name"], permissions=permissions
                ),
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                await self.t("admin.button.admin_permissions"),
                                callback_data=f"adminperms:{admin['telegram_id']}",
                            )
                        ],
                        [
                            InlineKeyboardButton(
                                await self.t(
                                    "admin.button.remove_admin_named",
                                    admin_name=admin["display_name"],
                                ),
                                callback_data=f"remadminask:{admin['telegram_id']}",
                            )
                        ],
                        [await self.back_button("admin:admins")],
                    ]
                ),
            )
        elif action == "adminmember":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            member = await self.db.fetchone(
                """SELECT id, telegram_id, display_name FROM members
                   WHERE id=? AND status='active'""",
                (int(parts[1]),),
            )
            if not member:
                raise BusinessError("active member not found")
            existing = await self.db.fetchone(
                "SELECT 1 FROM admins WHERE telegram_id=? AND active=1",
                (member["telegram_id"],),
            )
            if existing:
                raise ConflictError("member is already a supervisor")
            form = {
                "member_id": int(member["id"]),
                "telegram_id": int(member["telegram_id"]),
                "display_name": member["display_name"],
                "can_attendance": False,
                "can_finance": False,
            }
            await self.set_state(user.id, "admin_permissions_pending", form)
            await self._show_new_admin_permission_picker(query, form)
        elif action == "adminmemberpage":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            await self._show_admin_member_picker(query, int(parts[1]))
        elif action == "adminperms":
            admin = await self.db.fetchone(
                """SELECT display_name, can_attendance, can_finance FROM admins
                   WHERE telegram_id=? AND active=1""",
                (int(parts[1]),),
            )
            await self._show_admin_permission_picker(
                query,
                int(parts[1]),
                admin["display_name"],
                bool(admin["can_attendance"]),
                bool(admin["can_finance"]),
            )
        elif action == "permchoose":
            admin = await self.db.fetchone(
                "SELECT display_name FROM admins WHERE telegram_id=? AND active=1",
                (int(parts[1]),),
            )
            await self._show_admin_permission_picker(
                query,
                int(parts[1]),
                admin["display_name"],
                parts[2] == "1",
                parts[3] == "1",
            )
        elif action in {"permsave", "permset"}:
            admin = await self.db.fetchone(
                "SELECT display_name FROM admins WHERE telegram_id=? AND active=1",
                (int(parts[1]),),
            )
            await self.business.update_admin_permissions(
                user.id, int(parts[1]), can_attendance=parts[2] == "1", can_finance=parts[3] == "1"
            )
            permissions = await self._permission_label(parts[2] == "1", parts[3] == "1")
            await self.notifications.enqueue(
                f"supervisor-permissions:{parts[1]}:{to_utc_iso(utc_now())}",
                int(parts[1]),
                "admin_role_changed",
                await self.t("admin.permissions_changed_notice", permissions=permissions),
            )
            await query.edit_message_text(
                await self.t(
                    "admin.success",
                    action=await self.t("admin.button.admin_permissions"),
                    details=f"{admin['display_name']} — {permissions}",
                ),
                reply_markup=await self.back_markup(f"adminprofile:{parts[1]}"),
            )
        elif action == "addpermchoose":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            state = await self.get_state(user.id)
            if not state or state[0] != "admin_permissions_pending":
                raise BusinessError("admin form expired")
            form = state[1]
            form["can_attendance"] = parts[1] == "1"
            form["can_finance"] = parts[2] == "1"
            await self.set_state(user.id, "admin_permissions_pending", form)
            await self._show_new_admin_permission_picker(query, form)
        elif action in {"addpermsave", "addadminperm"}:
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            state = await self.get_state(user.id)
            if not state or state[0] != "admin_permissions_pending":
                raise BusinessError("admin form expired")
            form = state[1]
            can_attendance = (
                parts[1] == "1" if action == "addadminperm" else bool(form["can_attendance"])
            )
            can_finance = parts[2] == "1" if action == "addadminperm" else bool(form["can_finance"])
            await self.business.add_admin(
                user.id,
                int(form["member_id"]),
                can_attendance=can_attendance,
                can_finance=can_finance,
            )
            permissions = await self._permission_label(can_attendance, can_finance)
            await self.notifications.enqueue(
                f"supervisor-added:{form['telegram_id']}:{to_utc_iso(utc_now())}",
                int(form["telegram_id"]),
                "admin_role_changed",
                await self.t("admin.promoted_notice", permissions=permissions),
            )
            await self.clear_state(user.id)
            await query.edit_message_text(
                await self.t(
                    "admin.success",
                    action=await self.t("admin.button.add_admin"),
                    details=f"{form['display_name']} — {permissions}",
                ),
                reply_markup=await self.back_markup("admin:admins"),
            )
        elif action == "remadmin":
            telegram_id = int(parts[1])
            admin = await self.db.fetchone(
                "SELECT display_name FROM admins WHERE telegram_id=?", (telegram_id,)
            )
            await self.business.remove_admin(user.id, telegram_id)
            await self.notifications.enqueue(
                f"supervisor-removed:{telegram_id}:{to_utc_iso(utc_now())}",
                telegram_id,
                "admin_role_changed",
                await self.t("admin.supervision_removed_notice"),
            )
            await query.edit_message_text(
                await self.t(
                    "admin.success",
                    action=await self.t("admin.button.remove_admin_named", admin_name=admin["display_name"]),
                    details=admin["display_name"],
                ),
                reply_markup=await self.back_markup("admin:admins"),
            )
        elif action == "unfreezeask":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            await query.edit_message_text(
                await self.t("admin.unfreeze.confirm"),
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                await self.t("label.confirm"), callback_data=f"unfreeze:{parts[1]}"
                            ),
                            InlineKeyboardButton(
                                await self.t("label.cancel"), callback_data="admin:freezes"
                            ),
                        ]
                    ]
                ),
            )
        elif action == "unfreeze":
            freeze = await self.db.fetchone(
                """SELECT f.id, m.telegram_id, m.display_name FROM freeze_periods f
                   JOIN members m ON m.id=f.member_id WHERE f.id=?""",
                (int(parts[1]),),
            )
            await self.business.end_freeze_early(user.id, int(parts[1]))
            await self.notifications.enqueue(
                f"freeze-ended:{parts[1]}:{to_utc_iso(utc_now())}",
                int(freeze["telegram_id"]),
                "member_updated",
                await self.t("member.freeze_ended_by_admin"),
            )
            await query.edit_message_text(
                await self.t(
                    "admin.success",
                    action=await self.t("admin.action.unfreeze"),
                    details=freeze["display_name"],
                ),
                reply_markup=await self.back_markup("admin:freezes"),
            )
        elif action == "editmeet":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            await self.clear_state(user.id)
            await self._show_meeting_edit_fields(query, int(parts[1]))
        elif action == "deletemeetask":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            meeting = await self.db.fetchone(
                "SELECT * FROM meetings WHERE id=?", (int(parts[1]),)
            )
            if not meeting:
                raise BusinessError("meeting not found")
            local_start = from_utc_iso(meeting["starts_at_utc"]).astimezone(
                self.business.zone
            )
            await query.edit_message_text(
                await self.t(
                    "admin.meeting.delete_confirm",
                    meeting_title=meeting["title"],
                    meeting_date=local_start.strftime("%d.%m.%Y"),
                    meeting_time=local_start.strftime("%H:%M"),
                ),
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                await self.t("admin.button.confirm_delete_meeting"),
                                callback_data=f"deletemeet:{meeting['id']}",
                            )
                        ],
                        [await self.back_button(f"editmeet:{meeting['id']}")],
                    ]
                ),
            )
        elif action == "deletemeet":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            meeting_id = int(parts[1])
            recipients = await self.business.expected_members(meeting_id)
            meeting = await self.business.delete_upcoming_meeting(user.id, meeting_id)
            local_start = from_utc_iso(meeting["starts_at_utc"]).astimezone(
                self.business.zone
            )
            notice = await self.t(
                "meeting.deleted_notice",
                meeting_title=meeting["title"],
                meeting_date=local_start.strftime("%d.%m.%Y"),
                meeting_time=local_start.strftime("%H:%M"),
            )
            for member in recipients:
                await self.notifications.enqueue(
                    f"meeting-deleted:{meeting_id}:member:{member['id']}",
                    int(member["telegram_id"]),
                    "meeting_deleted",
                    notice,
                )
            await query.edit_message_text(
                await self.t("admin.meeting.deleted"),
                reply_markup=await self.back_markup("admin:meetings"),
            )
        elif action == "editfield":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            meeting_id, field = int(parts[1]), parts[2]
            meeting = await self.db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
            if not meeting:
                raise BusinessError("meeting not found")
            local_start = from_utc_iso(meeting["starts_at_utc"]).astimezone(self.business.zone)
            if field == "title":
                await self.set_state(user.id, "edit_meeting_title", {"meeting_id": meeting_id})
                prompt = await self.t(
                    "admin.prompt.edit_title", meeting_title=meeting["title"]
                )
            elif field == "date":
                await self.set_state(
                    user.id,
                    "edit_meeting_date",
                    {"meeting_id": meeting_id, "time": local_start.strftime("%H:%M")},
                )
                prompt = await self.t(
                    "admin.prompt.edit_date", meeting_date=local_start.strftime("%d.%m.%Y")
                )
            elif field == "time":
                await self.set_state(
                    user.id,
                    "edit_meeting_time",
                    {"meeting_id": meeting_id, "date": local_start.strftime("%d.%m.%Y")},
                )
                prompt = await self.t(
                    "admin.prompt.edit_time", meeting_time=local_start.strftime("%H:%M")
                )
            elif field == "content":
                await self.set_state(
                    user.id, "edit_meeting_content", {"meeting_id": meeting_id}
                )
                prompt = await self.t(
                    "admin.prompt.edit_content",
                    meeting_content=meeting["content"] or await self.t("label.not_set"),
                )
            elif field == "online":
                await self.set_state(user.id, "online_link", {"meeting_id": meeting_id})
                prompt = await self.t("admin.prompt.online_link")
            else:
                raise BusinessError("unknown meeting field")
            await query.edit_message_text(
                prompt, reply_markup=await self.back_markup(f"editmeet:{meeting_id}")
            )
        elif action == "onlinelink":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            await self.set_state(user.id, "online_link", {"meeting_id": int(parts[1])})
            await query.edit_message_text(
                await self.t("admin.prompt.online_link"),
                reply_markup=await self.back_markup("flowcancel:meetings"),
            )
        elif action == "corrmeet":
            await self._show_correction_members(query, int(parts[1]))
        elif action == "corrmember":
            await self._show_correction_statuses(query, int(parts[1]), int(parts[2]))
        elif action == "corrstatus":
            await self.set_state(
                user.id,
                "correction_reason",
                {
                    "meeting_id": int(parts[1]),
                    "member_id": int(parts[2]),
                    "status": parts[3],
                },
            )
            await query.edit_message_text(
                await self.t("admin.prompt.correction_reason"),
                reply_markup=await self.back_markup("stateback:1"),
            )
        elif action == "setting":
            await self._setting_callback(query, user.id, parts[1:])
        elif action == "settingnum":
            names = {
                "late_excuse_fine_cents": "admin.button.edit_late_fine",
                "unexcused_absence_fine_cents": "admin.button.edit_absence_fine",
                "excuse_late_threshold_hours": "admin.button.edit_threshold",
                "online_monthly_limit": "admin.button.edit_online_limit",
            }
            key = parts[1]
            await self.set_state(user.id, "setting_integer", {"key": key})
            await query.edit_message_text(
                await self.t("admin.prompt.setting_integer", setting_name=await self.t(names[key])),
                reply_markup=await self.back_markup("flowcancel:settings"),
            )
        elif action == "joinkind":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            if parts[1] == "limited":
                await self.set_state(user.id, "join_uses", {})
                await query.edit_message_text(
                    await self.t("admin.prompt.join_uses"),
                    reply_markup=await self.back_markup("flowcancel:members"),
                )
            else:
                await self._create_join_link_view(query, context, user.id, None)
        elif action == "joinstop":
            await self.business.disable_join_link(user.id, int(parts[1]))
            await query.edit_message_text(
                await self.t(
                    "admin.success",
                    action=await self.t("admin.button.disable_link"),
                    details=f"#{parts[1]}",
                ),
                reply_markup=await self.back_markup("admin:joinstop"),
            )
        elif action == "onlineexempt":
            active = parts[2] == "1"
            member = await self.db.fetchone(
                "SELECT telegram_id, display_name FROM members WHERE id=?", (int(parts[1]),)
            )
            await self.business.set_online_exemption(user.id, int(parts[1]), active)
            state_label = await self.t("label.enabled" if active else "label.disabled")
            await self.notifications.enqueue(
                f"online-exemption:{parts[1]}:{to_utc_iso(utc_now())}",
                int(member["telegram_id"]),
                "member_updated",
                await self.t("member.online_exemption_changed", state=state_label),
            )
            await self._show_online_access(
                query,
                await self.t(
                    "admin.success",
                    action=await self.t("admin.button.online_access"),
                    details=f"{member['display_name']} — {state_label}",
                ),
            )
        elif action == "freezepage":
            await self._show_freeze_member_picker(query, int(parts[1]))
        elif action == "freezemember":
            await self.business.require_role(user.id, Role.SUPER_ADMIN)
            member = await self.db.fetchone(
                "SELECT id FROM members WHERE id=? AND status='active'", (int(parts[1]),)
            )
            if not member:
                raise BusinessError("active member not found")
            await self.set_state(user.id, "freeze_start", {"member_id": int(parts[1])})
            await query.edit_message_text(
                await self.t("admin.prompt.freeze_start"),
                reply_markup=await self.back_markup("admin:newfreeze"),
            )
        elif action == "reportdetail":
            await self.business.require_admin_permission(user.id, "finance")
            await self._show_detailed_report(query)
        elif action == "eligibilityrisk":
            await self.business.require_admin_permission(user.id, "finance")
            await self._show_eligibility_watchlist(query, int(parts[1]))
        elif action == "riskmember":
            await self.business.require_admin_permission(user.id, "finance")
            await self._show_member_profile(
                query,
                int(parts[1]),
                back_callback=f"eligibilityrisk:{int(parts[2])}",
            )
        elif action == "textr":
            await self.business.restore_text(user.id, parts[1])
            await query.edit_message_text(
                await self.t(
                    "admin.success",
                    action=await self.t("admin.button.restore_default"),
                    details=parts[1],
                ),
                reply_markup=await self.back_markup("admin:texts"),
            )
        elif action == "textedit":
            key = parts[1]
            await self.set_state(user.id, "edit_text", {"key": key})
            row = await self.db.fetchone("SELECT value FROM text_templates WHERE key=?", (key,))
            await query.edit_message_text(
                await self.t("admin.prompt.text_value", current_value=row["value"]),
                reply_markup=await self.back_markup("flowcancel:texts"),
            )
        elif action == "textpage":
            await self._show_texts(query, context, int(parts[1]))
        elif action == "textsearch":
            await self.set_state(user.id, "text_search", {})
            await query.edit_message_text(
                await self.t("admin.prompt.text_search"),
                reply_markup=await self.back_markup("flowcancel:texts"),
            )
        elif action == "refreshdo":
            await self._refresh_keyboards(user.id)
            await query.edit_message_text(
                await self.t("admin.refresh_queued"),
                reply_markup=await self.back_markup("admin:texts"),
            )
        elif action == "backupexport":
            await self._export_backup(query, context)
        elif action == "restoreconfirm":
            await self._confirm_restore(query, user.id, context, parts[1])
        elif action == "noop":
            return

    async def _save_excuse(
        self,
        query,
        user_id: int,
        meeting_id: int,
        kind: ExcuseType,
        emergency: bool,
        reason_text: str | None = None,
    ) -> None:
        status = await self.business.submit_excuse(
            user_id, meeting_id, kind, emergency, reason_text=reason_text
        )
        text = await self.t(
            "excuse.pending" if status == DecisionStatus.PENDING else "excuse.saved"
        )
        await query.edit_message_text(
            text, reply_markup=await self.back_markup(f"membermeeting:{meeting_id}")
        )
        row = await self.db.fetchone(
            """SELECT e.id, e.reason_text, m.display_name, mt.title FROM excuses e
               JOIN members m ON m.id=e.member_id JOIN meetings mt ON mt.id=e.meeting_id
               WHERE e.meeting_id=? AND m.telegram_id=? AND e.withdrawn_at_utc IS NULL""",
            (meeting_id, user_id),
        )
        if status == DecisionStatus.PENDING:
            await self.notifications.enqueue(
                f"emergency-request:{row['id']}",
                self.business.super_admin_id,
                "emergency_request",
                await self.t(
                    "admin.emergency_request_notice",
                    member_name=row["display_name"],
                    meeting_title=row["title"],
                    excuse_type=await self.excuse_label(kind),
                ),
            )
        else:
            notice = await self.t(
                "excuse.member_notice",
                member_name=row["display_name"],
                meeting_title=row["title"],
                action=await self.t("excuse.action.submitted"),
            )
            if row["reason_text"]:
                notice += "\n" + await self.t(
                    "excuse.notice_reason", reason_text=row["reason_text"]
                )
            await self.notifications.enqueue(
                f"excuse-submitted:{row['id']}",
                self.business.super_admin_id,
                "admin_action",
                notice,
            )

    async def _admin_callback(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, parts: list[str]
    ) -> None:
        query, user = update.callback_query, update.effective_user
        assert query and user
        section = parts[0]
        role = await self.business.require_role(user.id, Role.ADMIN, Role.SUPER_ADMIN)
        if role == Role.ADMIN:
            if section == "attendance":
                await self.business.require_admin_permission(user.id, "attendance")
            elif section in {"fines", "reports"}:
                await self.business.require_admin_permission(user.id, "finance")
            else:
                raise PermissionDenied("super admin only")
        if section == "meetings":
            meetings = await self.db.fetchall(
                "SELECT * FROM meetings WHERE starts_at_utc>? ORDER BY starts_at_utc LIMIT 1",
                (to_utc_iso(utc_now()),),
            )
            buttons = [
                [
                    InlineKeyboardButton(
                        await self.t("admin.button.create_meeting"),
                        callback_data="admin:newmeeting",
                    )
                ]
            ]
            for meeting in meetings:
                buttons.append(
                    [
                        InlineKeyboardButton(
                            await self.t(
                                "admin.button.edit_meeting_named", meeting_title=meeting["title"]
                            ),
                            callback_data=f"editmeet:{meeting['id']}",
                        )
                    ]
                )
                buttons.append(
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.set_online_link"),
                            callback_data=f"onlinelink:{meeting['id']}",
                        )
                    ]
                )
            buttons.append([await self.back_button("adminhome:1")])
            text = (
                await self._meeting_admin_text(meetings[0])
                if meetings
                else await self.t("admin.meetings.title")
            )
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons))
        elif section == "newmeeting":
            await self.set_state(user.id, "meeting_title", {})
            await query.edit_message_text(
                await self.t("admin.prompt.title"),
                reply_markup=await self.back_markup("flowcancel:meetings"),
            )
        elif section == "members":
            active_count_row = await self.db.fetchone(
                "SELECT COUNT(*) AS count FROM members WHERE status='active'"
            )
            await query.edit_message_text(
                await self.t(
                    "admin.members.summary", active_count=int(active_count_row["count"])
                ),
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                await self.t("admin.button.removed_members"),
                                callback_data="admin:removedmembers",
                            )
                        ],
                        [
                            InlineKeyboardButton(
                                await self.t("admin.button.generate_link"),
                                callback_data="admin:joincreate",
                            )
                        ],
                        [
                            InlineKeyboardButton(
                                await self.t("admin.button.disable_link"),
                                callback_data="admin:joinstop",
                            )
                        ],
                        [
                            InlineKeyboardButton(
                                await self.t("admin.button.member_list"),
                                callback_data="admin:listmembers",
                            )
                        ],
                        [
                            InlineKeyboardButton(
                                await self.t("admin.button.online_access"),
                                callback_data="admin:onlineaccess",
                            )
                        ],
                        [await self.back_button("adminhome:1")],
                    ]
                ),
            )
        elif section == "joincreate":
            await query.edit_message_text(
                await self.t("admin.button.generate_link"),
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                await self.t("admin.button.limited_link"),
                                callback_data="joinkind:limited",
                            )
                        ],
                        [
                            InlineKeyboardButton(
                                await self.t("admin.button.unlimited_link"),
                                callback_data="joinkind:unlimited",
                            )
                        ],
                        [await self.back_button("admin:members")],
                    ]
                ),
            )
        elif section == "joinstop":
            links = await self.db.fetchall(
                "SELECT * FROM join_links WHERE active=1 ORDER BY id DESC LIMIT 30"
            )
            buttons = []
            for link in links:
                maximum = (
                    await self.t("label.join.unlimited")
                    if link["max_uses"] is None
                    else str(link["max_uses"])
                )
                usage = f"{link['use_count']}/{maximum}"
                buttons.append(
                    [
                        InlineKeyboardButton(
                            await self.t("admin.join.row", link_id=link["id"], usage=usage),
                            callback_data=f"joinstop:{link['id']}",
                        )
                    ]
                )
            buttons.append([await self.back_button("admin:members")])
            await query.edit_message_text(
                await self.t("admin.join.active_title")
                if links
                else await self.t("admin.no_items"),
                reply_markup=InlineKeyboardMarkup(buttons),
            )
        elif section == "listmembers":
            await self._list_members(query)
        elif section == "removedmembers":
            await self._list_removed_members(query)
        elif section == "admins":
            admins = await self.db.fetchall(
                """SELECT telegram_id, display_name, can_attendance, can_finance FROM admins
                   WHERE active=1 AND role='admin' ORDER BY display_name"""
            )
            buttons = [
                [
                    InlineKeyboardButton(
                        await self.t("admin.button.add_admin"), callback_data="admin:addadmin"
                    )
                ]
            ]
            for admin in admins:
                permissions = await self._permission_label(
                    bool(admin["can_attendance"]), bool(admin["can_finance"])
                )
                buttons.append(
                    [
                        InlineKeyboardButton(
                            await self.t(
                                "admin.admin_row",
                                admin_name=admin["display_name"],
                                permissions=permissions,
                            ),
                            callback_data=f"adminprofile:{admin['telegram_id']}",
                        )
                    ]
                )
            buttons.append([await self.back_button("adminhome:1")])
            await query.edit_message_text(
                await self.t("admin.admins.title"), reply_markup=InlineKeyboardMarkup(buttons)
            )
        elif section == "addadmin":
            await self.clear_state(user.id)
            await self._show_admin_member_picker(query)
        elif section == "attendance":
            rows = await self.db.fetchall(
                "SELECT * FROM meetings WHERE starts_at_utc<=? AND status='open' ORDER BY starts_at_utc DESC LIMIT 10",
                (to_utc_iso(utc_now()),),
            )
            buttons = [
                [InlineKeyboardButton(f"🟢 {r['title']}", callback_data=f"attlist:{r['id']}")]
                for r in rows
            ]
            finalized = await self.db.fetchall(
                "SELECT id, title FROM meetings WHERE status='finalized' ORDER BY starts_at_utc DESC LIMIT 10"
            )
            for row in finalized:
                buttons.append(
                    [
                        InlineKeyboardButton(
                            f"🏁 {await self.t('admin.button.correct_meeting_named', meeting_title=row['title'])}",
                            callback_data=f"corrmeet:{row['id']}",
                        )
                    ]
                )
            has_meetings = bool(buttons)
            buttons.append([await self.back_button("adminhome:1")])
            if has_meetings:
                await query.edit_message_text(
                    await self.t("admin.choose_meeting"), reply_markup=InlineKeyboardMarkup(buttons)
                )
            else:
                await query.edit_message_text(
                    await self.t("admin.no_items"), reply_markup=InlineKeyboardMarkup(buttons)
                )
        elif section == "approvals":
            await self._show_approvals(query)
        elif section == "settings":
            await self._show_settings(query)
        elif section == "texts":
            context.user_data.pop("text_search", None)
            await self._show_texts(query, context)
        elif section == "refresh":
            await query.edit_message_text(
                await self.t("admin.refresh_confirm"),
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                await self.t("label.confirm"), callback_data="refreshdo:1"
                            ),
                            InlineKeyboardButton(
                                await self.t("label.cancel"), callback_data="admin:texts"
                            ),
                        ]
                    ]
                ),
            )
        elif section == "backup":
            await query.edit_message_text(
                await self.t("admin.backup.title"),
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                await self.t("admin.button.export_backup"),
                                callback_data="backupexport:1",
                            )
                        ],
                        [
                            InlineKeyboardButton(
                                await self.t("admin.button.restore_backup"),
                                callback_data="admin:restore",
                            )
                        ],
                        [await self.back_button("adminhome:1")],
                    ]
                ),
            )
        elif section == "restore":
            await self.set_state(user.id, "restore_document", {})
            await query.edit_message_text(
                await self.t("backup.warning"),
                reply_markup=await self.back_markup("flowcancel:backup"),
            )
        elif section == "fines":
            await self._show_unpaid_fines(query)
        elif section == "onlineaccess":
            await self._show_online_access(query)
        elif section == "freezes":
            freezes = await self.db.fetchall(
                """SELECT f.id, f.ends_on, m.display_name FROM freeze_periods f JOIN members m ON m.id=f.member_id
                   WHERE f.ended_early_at_utc IS NULL AND f.ends_on>=? ORDER BY f.ends_on""",
                (utc_now().astimezone(self.business.zone).date().isoformat(),),
            )
            buttons = [
                [
                    InlineKeyboardButton(
                        await self.t("admin.button.new_freeze"), callback_data="admin:newfreeze"
                    )
                ]
            ]
            for freeze in freezes:
                buttons.append(
                    [
                        InlineKeyboardButton(
                            await self.t(
                                "admin.button.unfreeze_named",
                                member_name=freeze["display_name"],
                                end_date=freeze["ends_on"],
                            ),
                            callback_data=f"unfreezeask:{freeze['id']}",
                        )
                    ]
                )
            buttons.append([await self.back_button("adminhome:1")])
            await query.edit_message_text(
                await self.t("admin.freezes.title"), reply_markup=InlineKeyboardMarkup(buttons)
            )
        elif section == "newfreeze":
            await self.clear_state(user.id)
            await self._show_freeze_member_picker(query)
        elif section == "reports":
            await self._show_reports(query)

    async def _show_freeze_member_picker(self, query, page: int = 0) -> None:
        page_size = 8
        count_row = await self.db.fetchone(
            "SELECT COUNT(*) AS count FROM members WHERE status='active'"
        )
        total = int(count_row["count"])
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(max(0, page), pages - 1)
        members = await self.db.fetchall(
            """SELECT id, display_name FROM members WHERE status='active'
               ORDER BY display_name COLLATE NOCASE LIMIT ? OFFSET ?""",
            (page_size, page * page_size),
        )
        buttons = [
            [
                InlineKeyboardButton(
                    f"👤 {member['display_name']}",
                    callback_data=f"freezemember:{member['id']}",
                )
            ]
            for member in members
        ]
        navigation = []
        if page > 0:
            navigation.append(
                InlineKeyboardButton(
                    await self.t("label.previous"), callback_data=f"freezepage:{page - 1}"
                )
            )
        if page < pages - 1:
            navigation.append(
                InlineKeyboardButton(
                    await self.t("label.next"), callback_data=f"freezepage:{page + 1}"
                )
            )
        if navigation:
            buttons.append(navigation)
        buttons.append([await self.back_button("admin:freezes")])
        await query.edit_message_text(
            await self.t("admin.freeze.member_picker")
            if members
            else await self.t("admin.no_items"),
            reply_markup=InlineKeyboardMarkup(buttons),
        )

    async def _show_attendance_members(self, query, meeting_id: int, page: int = 0) -> None:
        members = await self.business.meeting_roster(meeting_id)
        if not members:
            await query.edit_message_text(
                await self.t("admin.no_items"),
                reply_markup=await self.back_markup("admin:attendance"),
            )
            return
        page_size = 8
        max_page = max(0, (len(members) - 1) // page_size)
        page = min(max(page, 0), max_page)
        rows = []
        for member in members[page * page_size : (page + 1) * page_size]:
            draft = await self.db.fetchone(
                "SELECT draft_status FROM attendance_drafts WHERE meeting_id=? AND member_id=?",
                (meeting_id, member["id"]),
            )
            if member["is_frozen"]:
                rows.append(
                    [InlineKeyboardButton(f"⏸️ {member['display_name']}", callback_data="noop")]
                )
                continue
            if member["online_requested"]:
                rows.append(
                    [InlineKeyboardButton(f"🌐 {member['display_name']}", callback_data="noop")]
                )
                continue
            if draft:
                mark = "❌" if draft["draft_status"] == "absent" else "✅"
            elif member["excuse_id"] and member["emergency_status"] != DecisionStatus.PENDING:
                mark = "❌"
            else:
                mark = "✅"
            member_row = [
                InlineKeyboardButton(
                    f"{mark} {member['display_name']}",
                    callback_data=f"draft:{meeting_id}:{member['id']}:{'present' if mark == '❌' else 'absent'}",
                )
            ]
            if not member["excuse_id"]:
                member_row.append(
                    InlineKeyboardButton(
                        await self.t("admin.button.arrived_late"),
                        callback_data=f"draft:{meeting_id}:{member['id']}:late_unreported_arrived",
                    )
                )
            rows.append(member_row)
        nav = []
        if page > 0:
            nav.append(
                InlineKeyboardButton(
                    await self.t("label.previous"), callback_data=f"attpage:{meeting_id}:{page - 1}"
                )
            )
        if page < max_page:
            nav.append(
                InlineKeyboardButton(
                    await self.t("label.next"), callback_data=f"attpage:{meeting_id}:{page + 1}"
                )
            )
        if nav:
            rows.append(nav)
        rows.insert(
            0,
            [
                InlineKeyboardButton(
                    await self.t("admin.button.detailed_report"),
                    callback_data=f"attreport:{meeting_id}:0",
                )
            ],
        )
        rows.append(
            [
                InlineKeyboardButton(
                    await self.t("button.finalize_meeting"), callback_data=f"preview:{meeting_id}"
                )
            ]
        )
        rows.append([await self.back_button("admin:attendance")])
        await query.edit_message_text(
            await self.t("admin.attendance.instructions", page=page + 1, pages=max_page + 1),
            reply_markup=InlineKeyboardMarkup(rows),
        )

    async def _show_approvals(self, query) -> None:
        emergencies = await self.db.fetchall(
            """SELECT e.id, m.display_name, mt.title FROM excuses e
               JOIN members m ON m.id=e.member_id JOIN meetings mt ON mt.id=e.meeting_id
               WHERE e.emergency_status='pending' ORDER BY e.id"""
        )
        withdrawals = await self.db.fetchall(
            """SELECT wr.id, m.display_name, mt.title FROM withdrawal_requests wr
               JOIN excuses e ON e.id=wr.excuse_id JOIN members m ON m.id=e.member_id
               JOIN meetings mt ON mt.id=e.meeting_id WHERE wr.status='pending' ORDER BY wr.id"""
        )
        has_requests = bool(emergencies or withdrawals)
        rows = []
        for r in emergencies:
            rows.append(
                [
                    InlineKeyboardButton(
                        await self.t(
                            "admin.approval.emergency_row",
                            member_name=r["display_name"],
                            meeting_title=r["title"],
                        ),
                        callback_data="noop",
                    )
                ]
            )
            rows.append(
                [
                    InlineKeyboardButton(
                        await self.t("label.approve"), callback_data=f"emdec:{r['id']}:1"
                    ),
                    InlineKeyboardButton(
                        await self.t("label.reject"), callback_data=f"emdec:{r['id']}:0"
                    ),
                ]
            )
        for r in withdrawals:
            rows.append(
                [
                    InlineKeyboardButton(
                        await self.t(
                            "admin.approval.withdrawal_row",
                            member_name=r["display_name"],
                            meeting_title=r["title"],
                        ),
                        callback_data="noop",
                    )
                ]
            )
            rows.append(
                [
                    InlineKeyboardButton(
                        await self.t("label.approve"), callback_data=f"wddec:{r['id']}:1"
                    ),
                    InlineKeyboardButton(
                        await self.t("label.reject"), callback_data=f"wddec:{r['id']}:0"
                    ),
                ]
            )
        rows.append([await self.back_button("adminhome:1")])
        await query.edit_message_text(
            await self.t("admin.approvals.title")
            if has_requests
            else await self.t("admin.no_items"),
            reply_markup=InlineKeyboardMarkup(rows),
        )

    async def _show_settings(self, query, notice: str | None = None) -> None:
        emergency = await self.business.get_bool_setting("emergency_approval_required")
        lateness = await self.business.get_bool_setting("lateness_enabled")
        grace = await self.business.get_setting("lateness_grace_minutes")
        late_fine = int(await self.business.get_setting("late_excuse_fine_cents")) / 100
        absence_fine = int(await self.business.get_setting("unexcused_absence_fine_cents")) / 100
        threshold = await self.business.get_setting("excuse_late_threshold_hours")
        online_limit = await self.business.get_setting("online_monthly_limit")
        summary = await self.t(
            "admin.settings.summary",
            emergency_state=await self.t("label.enabled" if emergency else "label.disabled"),
            lateness_state=await self.t("label.enabled" if lateness else "label.disabled"),
            grace=grace,
            late_fine=f"{late_fine:.2f}",
            absence_fine=f"{absence_fine:.2f}",
            threshold=threshold,
            online_limit=online_limit,
        )
        await query.edit_message_text(
            f"{notice}\n\n{summary}" if notice else summary,
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.toggle_emergency"),
                            callback_data=f"setting:emergency_approval_required:{str(not emergency).lower()}",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.toggle_lateness"),
                            callback_data=f"setting:lateness_enabled:{str(not lateness).lower()}",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.edit_grace"),
                            callback_data="setting:grace:ask",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.edit_late_fine"),
                            callback_data="settingnum:late_excuse_fine_cents",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.edit_absence_fine"),
                            callback_data="settingnum:unexcused_absence_fine_cents",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.edit_threshold"),
                            callback_data="settingnum:excuse_late_threshold_hours",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.edit_online_limit"),
                            callback_data="settingnum:online_monthly_limit",
                        )
                    ],
                    [await self.back_button("adminhome:1")],
                ]
            ),
        )

    async def _setting_callback(self, query, user_id: int, parts: list[str]) -> None:
        if parts[0] == "grace":
            await self.set_state(user_id, "grace_minutes", {})
            await query.edit_message_text(
                await self.t("admin.prompt.grace"),
                reply_markup=await self.back_markup("flowcancel:settings"),
            )
            return
        await self.business.set_setting(user_id, parts[0], parts[1])
        action_key = {
            "emergency_approval_required": "admin.button.toggle_emergency",
            "lateness_enabled": "admin.button.toggle_lateness",
        }[parts[0]]
        await self._show_settings(
            query,
            await self.t(
                "admin.success",
                action=await self.t(action_key),
                details=await self.t("label.enabled" if parts[1] == "true" else "label.disabled"),
            ),
        )

    async def _show_texts(self, query, context: ContextTypes.DEFAULT_TYPE, page: int = 0) -> None:
        search = str(context.user_data.get("text_search", "")).strip()
        page_size = 8
        where = ""
        params: list[Any] = []
        if search:
            where = "WHERE key LIKE ? OR category LIKE ? OR value LIKE ?"
            pattern = f"%{search}%"
            params = [pattern, pattern, pattern]
        count = await self.db.fetchone(f"SELECT COUNT(*) c FROM text_templates {where}", params)
        total = int(count["c"])
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(max(0, page), pages - 1)
        rows = await self.db.fetchall(
            f"SELECT key, category, value FROM text_templates {where} ORDER BY category, key LIMIT ? OFFSET ?",
            (*params, page_size, page * page_size),
        )
        keyboard = [
            [
                InlineKeyboardButton(
                    f"{r['category']} — {r['key']}", callback_data=f"textedit:{r['key']}"
                )
            ]
            for r in rows
        ]
        nav = []
        if page > 0:
            nav.append(
                InlineKeyboardButton(
                    await self.t("label.previous"), callback_data=f"textpage:{page - 1}"
                )
            )
        if page < pages - 1:
            nav.append(
                InlineKeyboardButton(
                    await self.t("label.next"), callback_data=f"textpage:{page + 1}"
                )
            )
        if nav:
            keyboard.append(nav)
        keyboard.append(
            [
                InlineKeyboardButton(
                    await self.t("admin.button.search_texts"), callback_data="textsearch:1"
                )
            ]
        )
        keyboard.append([await self.back_button("adminhome:1")])
        text = await self.t("admin.texts.page", page=page + 1, pages=pages)
        if not rows:
            text += "\n" + await self.t("admin.no_items")
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))

    async def _list_members(self, query) -> None:
        rows = await self.db.fetchall(
            """SELECT id, display_name, telegram_id FROM members
               WHERE status='active' ORDER BY display_name LIMIT 30"""
        )
        if not rows:
            await query.edit_message_text(
                await self.t("admin.no_items"),
                reply_markup=await self.back_markup("admin:members"),
            )
            return
        buttons = [
            [
                InlineKeyboardButton(
                    f"✅ {r['display_name']} — {r['telegram_id']}",
                    callback_data=f"memberprofile:{r['id']}",
                )
            ]
            for r in rows
        ]
        buttons.append([await self.back_button("admin:members")])
        await query.edit_message_text(
            await self.t("admin.members.choose"), reply_markup=InlineKeyboardMarkup(buttons)
        )

    async def _list_removed_members(self, query) -> None:
        rows = await self.db.fetchall(
            """SELECT id, display_name, telegram_id FROM members
               WHERE status='removed' ORDER BY display_name LIMIT 30"""
        )
        if not rows:
            await query.edit_message_text(
                await self.t("admin.no_items"),
                reply_markup=await self.back_markup("admin:members"),
            )
            return
        buttons = [
            [
                InlineKeyboardButton(
                    f"⛔ {row['display_name']} — {row['telegram_id']}",
                    callback_data=f"removedmemberprofile:{row['id']}",
                )
            ]
            for row in rows
        ]
        buttons.append([await self.back_button("admin:members")])
        await query.edit_message_text(
            await self.t("admin.removed_members.choose", removed_count=len(rows)),
            reply_markup=InlineKeyboardMarkup(buttons),
        )

    async def _show_unpaid_fines(self, query) -> None:
        await query.edit_message_text(
            await self.t("admin.fines.title"),
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.fines_by_member"),
                            callback_data="fineview:member",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.fines_by_meeting"),
                            callback_data="fineview:meeting",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.fines_by_status"),
                            callback_data="fineview:status",
                        )
                    ],
                    [await self.back_button("adminhome:1")],
                ]
            ),
        )

    async def _show_fine_groups(self, query, group_type: str) -> None:
        buttons: list[list[InlineKeyboardButton]] = []
        if group_type == "member":
            rows = await self.db.fetchall(
                """SELECT m.id, m.display_name, COUNT(f.id) total,
                          SUM(CASE WHEN f.status='unpaid' THEN 1 ELSE 0 END) open_count
                   FROM members m LEFT JOIN fines f ON f.member_id=m.id
                   GROUP BY m.id ORDER BY m.display_name LIMIT 50"""
            )
            title = await self.t("admin.fines.choose_member")
            for row in rows:
                key = "open" if row["open_count"] else "settled" if row["total"] else "none"
                buttons.append(
                    [
                        InlineKeyboardButton(
                            f"{row['display_name']} — {await self.t(f'label.fine.group.{key}')}",
                            callback_data=f"fineitems:member:{row['id']}",
                        )
                    ]
                )
        elif group_type == "meeting":
            rows = await self.db.fetchall(
                """SELECT mt.id, mt.title, COUNT(f.id) total,
                          SUM(CASE WHEN f.status='unpaid' THEN 1 ELSE 0 END) open_count
                   FROM meetings mt LEFT JOIN fines f ON f.meeting_id=mt.id
                   GROUP BY mt.id ORDER BY mt.starts_at_utc DESC LIMIT 50"""
            )
            title = await self.t("admin.fines.choose_meeting")
            for row in rows:
                key = "open" if row["open_count"] else "settled" if row["total"] else "none"
                buttons.append(
                    [
                        InlineKeyboardButton(
                            f"{row['title']} — {await self.t(f'label.fine.group.{key}')}",
                            callback_data=f"fineitems:meeting:{row['id']}",
                        )
                    ]
                )
        else:
            await self._show_fine_items(query, "status", 0)
            return
        buttons.append([await self.back_button("admin:fines")])
        await query.edit_message_text(title, reply_markup=InlineKeyboardMarkup(buttons))

    async def _show_fine_items(self, query, group_type: str, group_id: int) -> None:
        where = ""
        params: tuple[Any, ...] = ()
        if group_type == "member":
            where, params = "WHERE f.member_id=?", (group_id,)
        elif group_type == "meeting":
            where, params = "WHERE f.meeting_id=?", (group_id,)
        rows = await self.db.fetchall(
            f"""SELECT f.*, m.display_name, mt.title, mt.starts_at_utc
                 FROM fines f JOIN members m ON m.id=f.member_id
                 JOIN meetings mt ON mt.id=f.meeting_id {where}
                 ORDER BY CASE f.status WHEN 'unpaid' THEN 0 WHEN 'waived' THEN 1 ELSE 2 END,
                          mt.starts_at_utc DESC LIMIT 20""",
            params,
        )
        buttons: list[list[InlineKeyboardButton]] = []
        for row in rows:
            buttons.append(
                [
                    InlineKeyboardButton(
                        await self.t(
                            "admin.fine.list_row",
                            status_icon=self._fine_status_icon(row["status"]),
                            fine_id=row["id"],
                            member_name=row["display_name"],
                        ),
                        callback_data=f"fineopen:{row['id']}:{group_type}:{group_id}",
                    )
                ]
            )
        back = "admin:fines" if group_type == "status" else f"fineview:{group_type}"
        buttons.append([await self.back_button(back)])
        await query.edit_message_text(
            await self.t("admin.fines.title") if rows else await self.t("admin.no_items"),
            reply_markup=InlineKeyboardMarkup(buttons),
        )

    @staticmethod
    def _fine_status_icon(status: str) -> str:
        return {"unpaid": "🔴", "waived": "🟡", "paid": "✅"}.get(status, "⚪")

    async def _show_fine_detail(self, query, fine_id: int, group_type: str, group_id: int) -> None:
        row = await self.db.fetchone(
            """SELECT f.*, m.display_name, mt.title, fs.id AS settlement_id
               FROM fines f JOIN members m ON m.id=f.member_id
               JOIN meetings mt ON mt.id=f.meeting_id
               LEFT JOIN financial_settlements fs ON fs.fine_id=f.id
               WHERE f.id=?""",
            (fine_id,),
        )
        if not row:
            raise BusinessError("fine not found")
        buttons: list[list[InlineKeyboardButton]] = []
        if row["status"] == "unpaid":
            buttons.append(
                [
                    InlineKeyboardButton(
                        await self.t("admin.button.pay"), callback_data=f"payfine:{fine_id}"
                    ),
                    InlineKeyboardButton(
                        await self.t("admin.button.waive"), callback_data=f"waivefine:{fine_id}"
                    ),
                    InlineKeyboardButton(
                        await self.t("admin.button.adjust"), callback_data=f"adjustfine:{fine_id}"
                    ),
                ]
            )
        elif row["status"] == "waived":
            buttons.append(
                [
                    InlineKeyboardButton(
                        await self.t("admin.button.reopen"),
                        callback_data=f"reopenfine:{fine_id}",
                    )
                ]
            )
        elif row["status"] == "paid" and not row["settlement_id"]:
            buttons.append(
                [
                    InlineKeyboardButton(
                        await self.t("admin.button.refund"),
                        callback_data=f"settlefine:{fine_id}:refund",
                    ),
                    InlineKeyboardButton(
                        await self.t("admin.button.credit"),
                        callback_data=f"settlefine:{fine_id}:credit",
                    ),
                ]
            )
        buttons.append([await self.back_button(f"fineitems:{group_type}:{group_id}")])
        await query.edit_message_text(
            await self.t(
                "admin.fine.item",
                fine_id=row["id"],
                fine_status=await self.fine_status_label(row["status"]),
                member_name=row["display_name"],
                meeting_title=row["title"],
                amount=f"{row['amount_cents'] / 100:.2f}",
            ),
            reply_markup=InlineKeyboardMarkup(buttons),
        )

    async def handle_state_input(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, state: str, data: dict[str, Any]
    ) -> None:
        user, message = update.effective_user, update.effective_message
        assert user and message and message.text is not None
        text = message.text.strip()
        try:
            if state == "join_name":
                member_id, reactivated = await self.business.redeem_join_link(
                    data["token"], user.id, text
                )
                await self.clear_state(user.id)
                member = await self.db.fetchone("SELECT * FROM members WHERE id=?", (member_id,))
                await message.reply_text(
                    await self.t("join.completed", member_name=member["display_name"]),
                    reply_markup=await self.main_keyboard(user.id),
                )
                await self.notifications.enqueue(
                    f"join-member:{member_id}:{to_utc_iso(utc_now())}",
                    self.business.super_admin_id,
                    "admin_action",
                    await self.t(
                        "join.admin_notice",
                        member_name=member["display_name"],
                        telegram_id=user.id,
                        join_state=await self.t(
                            "join.state.reactivated" if reactivated else "join.state.new"
                        ),
                    ),
                )
            elif state == "excuse_reason":
                await self._save_excuse(
                    _ReplyQueryAdapter(message, user),
                    user.id,
                    int(data["meeting_id"]),
                    ExcuseType(data["kind"]),
                    False,
                    text,
                )
                await self.clear_state(user.id)
            elif state == "meeting_title":
                await self.set_state(user.id, "meeting_date", {"title": text})
                await message.reply_text(
                    await self.t("admin.prompt.date"),
                    reply_markup=await self.back_markup("stateback:1"),
                )
            elif state == "meeting_date":
                datetime.strptime(text, "%d.%m.%Y")
                data["date"] = text
                await self.set_state(user.id, "meeting_time", data)
                await message.reply_text(
                    await self.t("admin.prompt.time"),
                    reply_markup=await self.back_markup("stateback:1"),
                )
            elif state == "meeting_time":
                berlin_datetime(data["date"], text, self.business.zone)
                data["time"] = text
                await self.set_state(user.id, "meeting_content", data)
                await message.reply_text(
                    await self.t("admin.prompt.content"),
                    reply_markup=await self.back_markup("stateback:1"),
                )
            elif state == "meeting_content":
                start = berlin_datetime(data["date"], data["time"], self.business.zone)
                meeting_id = await self.business.create_meeting(
                    user.id, data["title"], start, text
                )
                await self.clear_state(user.id)
                await self._announce_meeting(meeting_id)
                await message.reply_text(
                    await self.t("meeting.created"),
                    reply_markup=await self.back_markup("admin:meetings"),
                )
            elif state == "member_id":
                data["telegram_id"] = int(text)
                await self.set_state(user.id, "member_name", data)
                await message.reply_text(
                    await self.t("admin.prompt.member_name"),
                    reply_markup=await self.back_markup("stateback:1"),
                )
            elif state == "member_name":
                member_id = await self.business.add_member(user.id, int(data["telegram_id"]), text)
                await self.clear_state(user.id)
                member = await self.db.fetchone("SELECT * FROM members WHERE id=?", (member_id,))
                if member:
                    await self._enqueue_member_added(member)
                await message.reply_text(
                    await self.t(
                        "admin.success",
                        action=await self.t("admin.button.add_member"),
                        details=f"{member['display_name']} — {member['telegram_id']}",
                    ),
                    reply_markup=await self.back_markup("admin:members"),
                )
            elif state == "rename_member":
                member = await self.db.fetchone(
                    "SELECT telegram_id FROM members WHERE id=? AND status='active'",
                    (int(data["member_id"]),),
                )
                if not member:
                    raise BusinessError("active member not found")
                old_name, new_name = await self.business.rename_member(
                    user.id, int(data["member_id"]), text
                )
                await self.clear_state(user.id)
                await self.notifications.enqueue(
                    f"member-renamed:{data['member_id']}:{to_utc_iso(utc_now())}",
                    int(member["telegram_id"]),
                    "member_updated",
                    await self.t(
                        "member.name_changed", old_name=old_name, new_name=new_name
                    ),
                )
                await message.reply_text(
                    await self.t(
                        "admin.success",
                        action=await self.t("admin.button.rename_member"),
                        details=f"{old_name} → {new_name}",
                    ),
                    reply_markup=await self.back_markup(
                        f"memberprofile:{int(data['member_id'])}"
                    ),
                )
            elif state == "join_uses":
                uses = int(text)
                if uses < 1:
                    raise BusinessError("invalid uses")
                await self.clear_state(user.id)
                await self._create_join_link_view(
                    _ReplyQueryAdapter(message, user), context, user.id, uses
                )
            elif state == "online_link":
                online_url = None if text == "-" else text
                await self.business.update_meeting(
                    user.id, int(data["meeting_id"]), online_url=online_url
                )
                await self.clear_state(user.id)
                meeting = await self.db.fetchone(
                    "SELECT title FROM meetings WHERE id=?", (int(data["meeting_id"]),)
                )
                recipients = await self.db.fetchall(
                    """SELECT m.telegram_id FROM online_attendance_requests o
                       JOIN members m ON m.id=o.member_id WHERE o.meeting_id=?""",
                    (int(data["meeting_id"]),),
                )
                notice = await self.t(
                    "online.link_changed",
                    meeting_title=meeting["title"],
                    online_state=online_url or await self.t("label.not_set"),
                )
                for recipient in recipients:
                    await self.notifications.enqueue(
                        f"online-link-changed:{data['meeting_id']}:{to_utc_iso(utc_now())}:{recipient['telegram_id']}",
                        int(recipient["telegram_id"]),
                        "admin_action",
                        notice,
                    )
                await message.reply_text(
                    await self.t(
                        "admin.success",
                        action=await self.t("admin.button.set_online_link"),
                        details=f"{meeting['title']} — {online_url or await self.t('label.not_set')}",
                    ),
                    reply_markup=await self.back_markup("admin:meetings"),
                )
            elif state == "setting_integer":
                key = data["key"]
                setting_names = {
                    "late_excuse_fine_cents": "admin.button.edit_late_fine",
                    "unexcused_absence_fine_cents": "admin.button.edit_absence_fine",
                    "excuse_late_threshold_hours": "admin.button.edit_threshold",
                    "online_monthly_limit": "admin.button.edit_online_limit",
                }
                if key in {"late_excuse_fine_cents", "unexcused_absence_fine_cents"}:
                    value = str(int(round(float(text.replace(",", ".")) * 100)))
                else:
                    value = str(int(text))
                await self.business.set_setting(user.id, key, value)
                await self.clear_state(user.id)
                await message.reply_text(
                    await self.t(
                        "admin.success", action=await self.t(setting_names[key]), details=text
                    ),
                    reply_markup=await self.back_markup("admin:settings"),
                )
            elif state == "grace_minutes":
                await self.business.set_setting(user.id, "lateness_grace_minutes", text)
                await self.clear_state(user.id)
                await message.reply_text(
                    await self.t(
                        "admin.success",
                        action=await self.t("admin.button.edit_grace"),
                        details=text,
                    ),
                    reply_markup=await self.back_markup("admin:settings"),
                )
            elif state == "edit_text":
                await self.business.update_text(user.id, data["key"], text)
                await self.clear_state(user.id)
                await message.reply_text(
                    await self.t(
                        "admin.success",
                        action=await self.t("admin.button.texts"),
                        details=data["key"],
                    ),
                    reply_markup=InlineKeyboardMarkup(
                        [
                            [
                                InlineKeyboardButton(
                                    await self.t("admin.button.restore_default"),
                                    callback_data=f"textr:{data['key']}",
                                )
                            ],
                            [await self.back_button("admin:texts")],
                        ]
                    ),
                )
            elif state == "text_search":
                context.user_data["text_search"] = text
                await self.clear_state(user.id)
                search = f"%{text}%"
                rows = await self.db.fetchall(
                    """SELECT key, category FROM text_templates
                       WHERE key LIKE ? OR category LIKE ? OR value LIKE ?
                       ORDER BY category, key LIMIT 8""",
                    (search, search, search),
                )
                count = await self.db.fetchone(
                    """SELECT COUNT(*) c FROM text_templates
                       WHERE key LIKE ? OR category LIKE ? OR value LIKE ?""",
                    (search, search, search),
                )
                keyboard = [
                    [
                        InlineKeyboardButton(
                            f"{r['category']} — {r['key']}", callback_data=f"textedit:{r['key']}"
                        )
                    ]
                    for r in rows
                ]
                if int(count["c"]) > 8:
                    keyboard.append(
                        [
                            InlineKeyboardButton(
                                await self.t("label.next"), callback_data="textpage:1"
                            )
                        ]
                    )
                keyboard.append(
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.search_texts"), callback_data="textsearch:1"
                        )
                    ]
                )
                keyboard.append([await self.back_button("admin:texts")])
                await message.reply_text(
                    await self.t("admin.texts.choose") if rows else await self.t("admin.no_items"),
                    reply_markup=InlineKeyboardMarkup(keyboard),
                )
            elif state == "freeze_start":
                parsed = datetime.strptime(text, "%d.%m.%Y").date()
                data["starts_on"] = parsed.isoformat()
                await self.set_state(user.id, "freeze_end", data)
                await message.reply_text(
                    await self.t("admin.prompt.freeze_end"),
                    reply_markup=await self.back_markup("stateback:1"),
                )
            elif state == "freeze_end":
                start = datetime.fromisoformat(data["starts_on"]).date()
                end = datetime.strptime(text, "%d.%m.%Y").date()
                member = await self.db.fetchone(
                    "SELECT telegram_id, display_name FROM members WHERE id=? AND status='active'",
                    (int(data["member_id"]),),
                )
                freeze_id = await self.business.freeze_member(
                    user.id, int(data["member_id"]), start, end
                )
                await self.clear_state(user.id)
                await self.notifications.enqueue(
                    f"freeze-started:{freeze_id}",
                    int(member["telegram_id"]),
                    "member_updated",
                    await self.t(
                        "member.freeze_started",
                        start_date=start.strftime("%d.%m.%Y"),
                        end_date=end.strftime("%d.%m.%Y"),
                    ),
                )
                await message.reply_text(
                    await self.t(
                        "admin.success",
                        action=await self.t("admin.button.new_freeze"),
                        details=f"{member['display_name']} — {start.strftime('%d.%m.%Y')} → {end.strftime('%d.%m.%Y')}",
                    ),
                    reply_markup=await self.back_markup("admin:freezes"),
                )
            elif state == "waive_reason":
                before = await self.db.fetchone(
                    "SELECT * FROM fines WHERE id=?", (int(data["fine_id"]),)
                )
                await self.business.waive_fine(user.id, int(data["fine_id"]), text)
                await self._notify_finance_change(
                    user.id, int(data["fine_id"]), await self.t("admin.button.waive"), before
                )
                await self.clear_state(user.id)
                await message.reply_text(
                    await self.t(
                        "admin.success",
                        action=await self.t("admin.button.waive"),
                        details=f"#{data['fine_id']}",
                    ),
                    reply_markup=await self.back_markup("admin:fines"),
                )
            elif state == "adjust_fine_amount":
                normalized = text.replace(",", ".")
                amount_cents = int(round(float(normalized) * 100))
                if amount_cents < 0:
                    raise BusinessError("invalid amount")
                data["amount_cents"] = amount_cents
                await self.set_state(user.id, "adjust_fine_reason", data)
                await message.reply_text(
                    await self.t("admin.prompt.fine_reason"),
                    reply_markup=await self.back_markup("stateback:1"),
                )
            elif state == "adjust_fine_reason":
                before = await self.db.fetchone(
                    "SELECT * FROM fines WHERE id=?", (int(data["fine_id"]),)
                )
                await self.business.adjust_unpaid_fine(
                    user.id, int(data["fine_id"]), int(data["amount_cents"]), text
                )
                await self._notify_finance_change(
                    user.id, int(data["fine_id"]), await self.t("admin.button.adjust"), before
                )
                await self.clear_state(user.id)
                await message.reply_text(
                    await self.t(
                        "admin.success",
                        action=await self.t("admin.button.adjust"),
                        details=f"#{data['fine_id']} — {int(data['amount_cents']) / 100:.2f} €",
                    ),
                    reply_markup=await self.back_markup("admin:fines"),
                )
            elif state == "settlement_reason":
                before = await self.db.fetchone(
                    "SELECT * FROM fines WHERE id=?", (int(data["fine_id"]),)
                )
                await self.business.record_paid_fine_settlement(
                    user.id, int(data["fine_id"]), data["settlement_type"], text
                )
                await self._notify_finance_change(
                    user.id,
                    int(data["fine_id"]),
                    await self.t(
                        "admin.button.refund"
                        if data["settlement_type"] == "refund_recorded"
                        else "admin.button.credit"
                    ),
                    before,
                )
                await self.clear_state(user.id)
                await message.reply_text(
                    (
                        await self.t(
                            "admin.success",
                            action=await self.t(
                                "admin.button.refund"
                                if data["settlement_type"] == "refund_recorded"
                                else "admin.button.credit"
                            ),
                            details=f"#{data['fine_id']}",
                        )
                    )
                    + await self.t("admin.settlement.recorded"),
                    reply_markup=await self.back_markup("admin:fines"),
                )
            elif state == "edit_meeting_title":
                await self.business.update_meeting(
                    user.id, int(data["meeting_id"]), title=text
                )
                await self._finish_meeting_field_edit(
                    message, user.id, int(data["meeting_id"]), "title"
                )
            elif state == "edit_meeting_date":
                datetime.strptime(text, "%d.%m.%Y")
                start = berlin_datetime(text, data["time"], self.business.zone)
                await self.business.update_meeting(
                    user.id, int(data["meeting_id"]), starts_at=start
                )
                await self._finish_meeting_field_edit(
                    message, user.id, int(data["meeting_id"]), "date"
                )
            elif state == "edit_meeting_time":
                start = berlin_datetime(data["date"], text, self.business.zone)
                await self.business.update_meeting(
                    user.id, int(data["meeting_id"]), starts_at=start
                )
                await self._finish_meeting_field_edit(
                    message, user.id, int(data["meeting_id"]), "time"
                )
            elif state == "edit_meeting_content":
                await self.business.update_meeting(
                    user.id, int(data["meeting_id"]), content=text
                )
                await self._finish_meeting_field_edit(
                    message, user.id, int(data["meeting_id"]), "content"
                )
            elif state == "correction_reason":
                before = await self.db.fetchone(
                    """SELECT a.status, a.attendance_mode, m.telegram_id, m.display_name,
                              mt.title AS meeting_title
                       FROM attendance a JOIN members m ON m.id=a.member_id
                       JOIN meetings mt ON mt.id=a.meeting_id
                       WHERE a.meeting_id=? AND a.member_id=?""",
                    (int(data["meeting_id"]), int(data["member_id"])),
                )
                conflict = await self.business.correct_attendance(
                    user.id,
                    int(data["meeting_id"]),
                    int(data["member_id"]),
                    AttendanceStatus(data["status"]),
                    text,
                    physically_arrived=data["status"] in {"present", "late_unreported_arrived"},
                )
                await self.clear_state(user.id)
                after = await self.db.fetchone(
                    "SELECT status, attendance_mode FROM attendance WHERE meeting_id=? AND member_id=?",
                    (int(data["meeting_id"]), int(data["member_id"])),
                )
                old_status = await self._recorded_attendance_label(
                    before["status"], before["attendance_mode"]
                )
                new_status = await self._recorded_attendance_label(
                    after["status"], after["attendance_mode"]
                )
                await self.notifications.enqueue(
                    f"attendance-corrected:{data['meeting_id']}:{data['member_id']}:{to_utc_iso(utc_now())}",
                    int(before["telegram_id"]),
                    "attendance_updated",
                    await self.t(
                        "attendance.corrected_notice",
                        meeting_title=before["meeting_title"],
                        old_status=old_status,
                        new_status=new_status,
                    ),
                )
                if await self.business.role_for(user.id) == Role.ADMIN:
                    await self._notify_admin_action(
                        user.id,
                        "attendance.correct",
                        f"meeting:{data['meeting_id']}/member:{data['member_id']}/{data['status']}",
                    )
                suffix = await self.t("admin.correction.payment_conflict") if conflict else ""
                await message.reply_text(
                    (
                        await self.t(
                            "admin.success",
                            action=await self.t("admin.action.attendance_correct"),
                            details=f"{before['display_name']} — {old_status} → {new_status}",
                        )
                    )
                    + suffix,
                    reply_markup=await self.back_markup("admin:attendance"),
                )
        except (ValueError, BusinessError):
            section_by_state = {
                "meeting_title": "meetings",
                "meeting_date": "meetings",
                "meeting_time": "meetings",
                "meeting_content": "meetings",
                "member_id": "members",
                "member_name": "members",
                "rename_member": "members",
                "admin_id": "admins",
                "admin_name": "admins",
                "grace_minutes": "settings",
                "edit_text": "texts",
                "text_search": "texts",
                "freeze_start": "freezes",
                "freeze_end": "freezes",
                "waive_reason": "fines",
                "adjust_fine_amount": "fines",
                "adjust_fine_reason": "fines",
                "settlement_reason": "fines",
                "edit_meeting_title": "meetings",
                "edit_meeting_date": "meetings",
                "edit_meeting_time": "meetings",
                "edit_meeting_content": "meetings",
                "correction_reason": "attendance",
                "join_name": "adminhome",
                "excuse_reason": "adminhome",
                "join_uses": "members",
                "online_link": "meetings",
                "setting_integer": "settings",
                "admin_permissions_pending": "admins",
            }
            section = section_by_state.get(state, "adminhome")
            callback = "adminhome:1" if section == "adminhome" else f"flowcancel:{section}"
            await message.reply_text(
                await self.t("admin.error.invalid_input"),
                reply_markup=await self.back_markup(callback),
            )

    async def document_router(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user, message = update.effective_user, update.effective_message
        if not user or not message or not message.document:
            return
        state = await self.get_state(user.id)
        if not state or state[0] != "restore_document":
            return
        await self.business.require_role(user.id, Role.SUPER_ADMIN)
        temp_dir = Path(tempfile.gettempdir()) / "controbot-restore"
        temp_dir.mkdir(parents=True, exist_ok=True)
        path = temp_dir / f"restore-{user.id}-{message.document.file_unique_id}.db"
        file = await context.bot.get_file(message.document.file_id)
        await file.download_to_drive(path)
        try:
            await self.backup.validate_restore(path)
        except BackupError:
            logger.warning("Rejected invalid restore file from Telegram ID %s", user.id)
            await message.reply_text(await self.t("backup.invalid"))
            return
        token = message.document.file_unique_id.replace(":", "_")
        context.bot_data.setdefault("restore_files", {})[token] = str(path)
        await self.clear_state(user.id)
        await message.reply_text(
            await self.t("backup.confirm_restore"),
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            await self.t("label.confirm"), callback_data=f"restoreconfirm:{token}"
                        ),
                        InlineKeyboardButton(
                            await self.t("label.cancel"), callback_data="admin:backup"
                        ),
                    ]
                ]
            ),
        )

    async def _confirm_restore(
        self, query, user_id: int, context: ContextTypes.DEFAULT_TYPE, token: str
    ) -> None:
        await self.business.require_role(user_id, Role.SUPER_ADMIN)
        source_text = context.bot_data.get("restore_files", {}).pop(token, None)
        if not source_text:
            raise BusinessError("restore file expired")
        source = Path(source_text)
        rescue = (
            self.db.path.parent / "backups" / f"rescue-{utc_now().strftime('%Y%m%d-%H%M%S')}.db"
        )
        try:
            await self.backup.restore(source, rescue)
            await self.business.bootstrap()
        except Exception as exc:
            logger.exception("Database restore failed; rescue rollback attempted")
            raise BusinessError("restore failed") from exc
        await query.edit_message_text(
            await self.t("backup.restored"),
            reply_markup=await self.back_markup("admin:backup"),
        )

    async def _export_backup(self, query, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = query.from_user
        await self.business.require_role(user.id, Role.SUPER_ADMIN)
        temp = (
            self.db.path.parent / "backups" / f"controbot-{utc_now().strftime('%Y%m%d-%H%M%S')}.db"
        )
        await self.backup.export(temp)
        with temp.open("rb") as stream:
            await context.bot.send_document(
                user.id, stream, filename=temp.name, caption=await self.t("backup.exported")
            )

    async def _announce_meeting(self, meeting_id: int) -> None:
        meeting = await self.db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
        members = await self.business.expected_members(meeting_id)
        local_start = from_utc_iso(meeting["starts_at_utc"]).astimezone(self.business.zone)
        text = await self.t(
            "meeting.announcement",
            meeting_title=meeting["title"],
            meeting_date=local_start.strftime("%d.%m.%Y"),
            meeting_time=local_start.strftime("%H:%M"),
            meeting_content=meeting["content"] or await self.t("label.not_set"),
        )
        for member in members:
            await self.notifications.enqueue(
                f"meeting-created:{meeting_id}:member:{member['id']}",
                int(member["telegram_id"]),
                "meeting_announcement",
                text,
            )

    async def _enqueue_member_added(self, member) -> bool:
        keyboard = await self.main_keyboard(int(member["telegram_id"]))
        keyboard_rows = [[button.text for button in row] for row in keyboard.keyboard]
        return await self.notifications.enqueue(
            f"member-added:{member['id']}",
            int(member["telegram_id"]),
            "member_added",
            await self.t("member.added", member_name=member["display_name"]),
            reply_keyboard=keyboard_rows,
        )

    async def recover_member_added_notifications(self) -> int:
        members = await self.db.fetchall(
            """SELECT m.* FROM members m
               WHERE m.status='active' AND NOT EXISTS (
                   SELECT 1 FROM notifications n
                   WHERE n.notification_type='member_added'
                     AND n.recipient_telegram_id=m.telegram_id
               ) AND NOT EXISTS (
                   SELECT 1 FROM join_link_usages jlu WHERE jlu.member_id=m.id
               )"""
        )
        queued = 0
        for member in members:
            queued += int(await self._enqueue_member_added(member))
        return queued

    async def _post_finalize_notifications(self, meeting_id: int) -> None:
        meeting = await self.db.fetchone("SELECT title FROM meetings WHERE id=?", (meeting_id,))
        attendance_rows = await self.db.fetchall(
            """SELECT a.member_id, a.status, a.attendance_mode, m.telegram_id
               FROM attendance a JOIN members m ON m.id=a.member_id
               WHERE a.meeting_id=?""",
            (meeting_id,),
        )
        for row in attendance_rows:
            await self.notifications.enqueue(
                f"attendance-finalized:{meeting_id}:{row['member_id']}",
                int(row["telegram_id"]),
                "attendance_finalized",
                await self.t(
                    "attendance.finalized_notice",
                    meeting_title=meeting["title"],
                    attendance_status=await self._recorded_attendance_label(
                        row["status"], row["attendance_mode"]
                    ),
                ),
            )
        fines = await self.db.fetchall(
            """SELECT f.id, f.amount_cents, f.reason, m.telegram_id FROM fines f
               JOIN members m ON m.id=f.member_id WHERE f.meeting_id=?""",
            (meeting_id,),
        )
        for fine in fines:
            text = await self.t(
                "fine.new",
                fine_amount=f"{fine['amount_cents'] / 100:.2f}",
                meeting_title=meeting["title"],
                fine_reason=await self.fine_reason_label(fine["reason"]),
            )
            await self.notifications.enqueue(
                f"fine-created:{fine['id']}",
                int(fine["telegram_id"]),
                "fine_created",
                text,
            )
        arrived_excused = await self.db.fetchall(
            """SELECT m.telegram_id FROM attendance a JOIN members m ON m.id=a.member_id
               WHERE a.meeting_id=? AND a.status LIKE 'excused_%' AND a.physically_arrived=1""",
            (meeting_id,),
        )
        for row in arrived_excused:
            await self.notifications.enqueue(
                f"excused-arrived:{meeting_id}:{row['telegram_id']}",
                int(row["telegram_id"]),
                "admin_action",
                await self.t("excuse.arrived_warning"),
            )
        members = await self.db.fetchall(
            """SELECT DISTINCT m.id, m.display_name FROM attendance a
               JOIN members m ON m.id=a.member_id WHERE a.meeting_id=?""",
            (meeting_id,),
        )
        for member in members:
            eligibility = await self.business.eligibility(int(member["id"]))
            for rule, value, thresholds in (
                ("A", eligibility.count_a, {2, 3}),
                ("B", eligibility.count_b, {1, 2}),
            ):
                if value not in thresholds:
                    continue
                text = await self.t(
                    "eligibility.warning",
                    member_name=member["display_name"],
                    rule_name=await self.eligibility_rule_label(rule),
                    count_value=value,
                )
                await self.notifications.enqueue(
                    f"eligibility:{member['id']}:{eligibility.fingerprint}:{rule}:{value}",
                    self.business.super_admin_id,
                    "eligibility_alert",
                    text,
                )

    async def _show_correction_members(self, query, meeting_id: int) -> None:
        rows = await self.db.fetchall(
            """SELECT a.member_id, a.status, a.attendance_mode, m.display_name FROM attendance a
               JOIN members m ON m.id=a.member_id WHERE a.meeting_id=?
               ORDER BY CASE a.status
                   WHEN 'absent_unexcused' THEN 1 WHEN 'late_reported_no_show' THEN 2
                   WHEN 'late_unreported_arrived' THEN 3 WHEN 'excused_other' THEN 4
                   WHEN 'excused_travel' THEN 5 WHEN 'excused_illness' THEN 6
                   WHEN 'admin_exception' THEN 7 WHEN 'frozen' THEN 8 ELSE 9 END,
                   m.display_name""",
            (meeting_id,),
        )
        keyboard = [
            [
                InlineKeyboardButton(
                    f"{r['display_name']} — {await self.t('label.attendance.online') if r['status'] == 'present' and r['attendance_mode'] == 'online' else await self.attendance_label(r['status'])}",
                    callback_data=f"corrmember:{meeting_id}:{r['member_id']}",
                )
            ]
            for r in rows[:30]
        ]
        keyboard.insert(
            0,
            [
                InlineKeyboardButton(
                    await self.t("admin.button.detailed_report"),
                    callback_data=f"attreport:{meeting_id}:1",
                )
            ],
        )
        keyboard.append([await self.back_button("admin:attendance")])
        await query.edit_message_text(
            await self.t("admin.choose_member_correction"),
            reply_markup=InlineKeyboardMarkup(keyboard),
        )

    async def _show_correction_statuses(self, query, meeting_id: int, member_id: int) -> None:
        statuses = [
            AttendanceStatus.PRESENT,
            AttendanceStatus.EXCUSED_ILLNESS,
            AttendanceStatus.EXCUSED_TRAVEL,
            AttendanceStatus.EXCUSED_OTHER,
            AttendanceStatus.ABSENT_UNEXCUSED,
            AttendanceStatus.LATE_REPORTED_NO_SHOW,
            AttendanceStatus.LATE_UNREPORTED_ARRIVED,
            AttendanceStatus.FROZEN,
            AttendanceStatus.ADMIN_EXCEPTION,
        ]
        keyboard = [
            [
                InlineKeyboardButton(
                    await self.attendance_label(s.value),
                    callback_data=f"corrstatus:{meeting_id}:{member_id}:{s.value}",
                )
            ]
            for s in statuses
        ]
        keyboard.append([await self.back_button(f"corrmeet:{meeting_id}")])
        await query.edit_message_text(
            await self.t("admin.choose_status"), reply_markup=InlineKeyboardMarkup(keyboard)
        )

    async def _show_reports(self, query) -> None:
        attendance = await self.db.fetchone(
            """SELECT COUNT(*) total,
               SUM(CASE WHEN status='present' THEN 1 ELSE 0 END) present,
               SUM(absence_count_a) count_a, SUM(absence_count_b) count_b FROM attendance"""
        )
        finance = await self.db.fetchone(
            """SELECT COALESCE(SUM(CASE WHEN status!='waived' THEN amount_cents ELSE 0 END),0) imposed,
               COALESCE(SUM(CASE WHEN status='paid' THEN amount_cents ELSE 0 END),0) paid,
               COALESCE(SUM(CASE WHEN status='unpaid' THEN amount_cents ELSE 0 END),0) unpaid FROM fines"""
        )
        text = await self.t(
            "admin.report.summary",
            attendance_total=attendance["total"] or 0,
            present_total=attendance["present"] or 0,
            count_a=attendance["count_a"] or 0,
            count_b=attendance["count_b"] or 0,
            imposed=f"{finance['imposed'] / 100:.2f}",
            paid=f"{finance['paid'] / 100:.2f}",
            unpaid=f"{finance['unpaid'] / 100:.2f}",
        )
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.reports_detailed"),
                            callback_data="reportdetail:1",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.eligibility_watch"),
                            callback_data="eligibilityrisk:0",
                        )
                    ],
                    [await self.back_button("adminhome:1")],
                ]
            ),
        )

    async def _permission_label(self, attendance: bool, finance: bool) -> str:
        if attendance and finance:
            return await self.t("label.permission.both")
        if attendance:
            return await self.t("label.permission.attendance")
        if finance:
            return await self.t("label.permission.finance")
        return await self.t("label.permission.none")

    async def _show_admin_member_picker(self, query, page: int = 0) -> None:
        rows = await self.db.fetchall(
            """SELECT m.id, m.display_name FROM members m
               WHERE m.status='active' AND m.telegram_id<>?
                 AND NOT EXISTS (
                     SELECT 1 FROM admins a
                     WHERE a.telegram_id=m.telegram_id AND a.active=1
                 )
               ORDER BY m.display_name COLLATE NOCASE""",
            (self.business.super_admin_id,),
        )
        page_size = 8
        max_page = max(0, (len(rows) - 1) // page_size)
        page = min(max(page, 0), max_page)
        buttons = [
            [
                InlineKeyboardButton(
                    f"👤 {member['display_name']}",
                    callback_data=f"adminmember:{member['id']}",
                )
            ]
            for member in rows[page * page_size : (page + 1) * page_size]
        ]
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("◀️", callback_data=f"adminmemberpage:{page - 1}"))
        if page < max_page:
            nav.append(InlineKeyboardButton("▶️", callback_data=f"adminmemberpage:{page + 1}"))
        if nav:
            buttons.append(nav)
        buttons.append([await self.back_button("admin:admins")])
        text = await self.t("admin.admins.choose_member")
        if not rows:
            text += "\n\n" + await self.t("admin.no_items")
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons))

    async def _show_admin_permission_picker(
        self,
        query,
        telegram_id: int,
        display_name: str,
        can_attendance: bool,
        can_finance: bool,
    ) -> None:
        attendance_label = await self.t("admin.button.permission_attendance")
        finance_label = await self.t("admin.button.permission_finance")
        await query.edit_message_text(
            await self.t("admin.choose_permissions", admin_name=display_name),
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            f"{'✅ ' if can_attendance else ''}{attendance_label}",
                            callback_data=(
                                f"permchoose:{telegram_id}:{int(not can_attendance)}:{int(can_finance)}"
                            ),
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            f"{'✅ ' if can_finance else ''}{finance_label}",
                            callback_data=(
                                f"permchoose:{telegram_id}:{int(can_attendance)}:{int(not can_finance)}"
                            ),
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.save_permissions"),
                            callback_data=(
                                f"permsave:{telegram_id}:{int(can_attendance)}:{int(can_finance)}"
                            ),
                        )
                    ],
                    [await self.back_button(f"adminprofile:{telegram_id}")],
                ]
            ),
        )

    async def _show_new_admin_permission_picker(self, query, form: dict[str, Any]) -> None:
        can_attendance = bool(form.get("can_attendance"))
        can_finance = bool(form.get("can_finance"))
        attendance_label = await self.t("admin.button.permission_attendance")
        finance_label = await self.t("admin.button.permission_finance")
        await query.edit_message_text(
            await self.t("admin.choose_permissions", admin_name=form["display_name"]),
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            f"{'✅ ' if can_attendance else ''}{attendance_label}",
                            callback_data=f"addpermchoose:{int(not can_attendance)}:{int(can_finance)}",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            f"{'✅ ' if can_finance else ''}{finance_label}",
                            callback_data=f"addpermchoose:{int(can_attendance)}:{int(not can_finance)}",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.save_permissions"),
                            callback_data="addpermsave:1",
                        )
                    ],
                    [await self.back_button("admin:addadmin")],
                ]
            ),
        )

    async def _show_detailed_report(self, query) -> None:
        counts = await self.db.fetchone(
            """SELECT
                 (SELECT COUNT(*) FROM members WHERE status='active') active_members,
                 (SELECT COUNT(*) FROM meetings WHERE status='finalized') finalized_meetings,
                 (SELECT COUNT(*) FROM attendance WHERE status='present') present_count,
                 (SELECT COUNT(*) FROM attendance WHERE status NOT IN ('frozen','admin_exception')) eligible_records,
                 (SELECT COUNT(*) FROM attendance WHERE attendance_mode='online') online_count,
                 (SELECT COUNT(*) FROM excuses) excuse_count,
                 (SELECT COUNT(*) FROM excuses WHERE emergency_status='pending') pending_count,
                 (SELECT COUNT(*) FROM fines WHERE status='unpaid') open_fines,
                 (SELECT COUNT(*) FROM fines WHERE status='paid') paid_fines,
                 (SELECT COUNT(*) FROM fines WHERE status='waived') waived_fines,
                 (SELECT COALESCE(SUM(amount_cents),0) FROM fines WHERE status='unpaid') open_amount"""
        )
        rate = (
            100 * int(counts["present_count"]) / int(counts["eligible_records"])
            if counts["eligible_records"]
            else 0
        )
        metrics = [
            ("members", counts["active_members"]),
            ("meetings", counts["finalized_meetings"]),
            ("attendance_rate", f"{rate:.1f}%"),
            ("online", counts["online_count"]),
            ("excuses", counts["excuse_count"]),
            ("pending", counts["pending_count"]),
            ("fines_open", counts["open_fines"]),
            ("fines_paid", counts["paid_fines"]),
            ("fines_waived", counts["waived_fines"]),
            ("open_amount", f"{counts['open_amount'] / 100:.2f} €"),
        ]
        lines = [f"{await self.t(f'report.metric.{key}')}: {value}" for key, value in metrics]
        await query.edit_message_text(
            await self.t("admin.report.detailed", report="\n".join(lines)),
            reply_markup=await self.back_markup("admin:reports"),
        )

    async def _show_eligibility_watchlist(self, query, page: int = 0) -> None:
        watchlist = await self.business.eligibility_watchlist()
        page_size = 6
        max_page = max(0, (len(watchlist) - 1) // page_size)
        page = min(max(page, 0), max_page)
        current = watchlist[page * page_size : (page + 1) * page_size]
        eligible_count = sum(item.eligible for item in watchlist)
        warning_count = len(watchlist) - eligible_count
        blocks = []
        buttons = []
        for item in current:
            state_key = "eligible" if item.eligible else "warning"
            blocks.append(
                await self.t(
                    "admin.eligibility_watch.row",
                    state_icon="🚨" if item.eligible else "⚠️",
                    member_name=item.display_name,
                    state=await self.t(f"label.eligibility.{state_key}"),
                    count_a=item.count_a,
                    count_b=item.count_b,
                )
            )
            buttons.append(
                [
                    InlineKeyboardButton(
                        f"{'🚨' if item.eligible else '⚠️'} {item.display_name}",
                        callback_data=f"riskmember:{item.member_id}:{page}",
                    )
                ]
            )
        rows = "\n\n".join(blocks) if blocks else await self.t(
            "admin.eligibility_watch.empty"
        )
        navigation = []
        if page > 0:
            navigation.append(
                InlineKeyboardButton("◀️", callback_data=f"eligibilityrisk:{page - 1}")
            )
        if page < max_page:
            navigation.append(
                InlineKeyboardButton("▶️", callback_data=f"eligibilityrisk:{page + 1}")
            )
        if navigation:
            buttons.append(navigation)
        buttons.append([await self.back_button("admin:reports")])
        await query.edit_message_text(
            await self.t(
                "admin.eligibility_watch",
                eligible_count=eligible_count,
                warning_count=warning_count,
                rows=rows,
                page=page + 1,
                pages=max_page + 1,
            ),
            reply_markup=InlineKeyboardMarkup(buttons),
        )

    async def _create_join_link_view(
        self, query, context: ContextTypes.DEFAULT_TYPE, actor_id: int, max_uses: int | None
    ) -> None:
        _, token = await self.business.create_join_link(actor_id, max_uses)
        bot_user = await context.bot.get_me()
        join_url = f"https://t.me/{bot_user.username}?start=join_{token}"
        limit = await self.t("label.join.unlimited") if max_uses is None else str(max_uses)
        await query.edit_message_text(
            await self.t("admin.join.generated", limit=limit, join_url=join_url),
            reply_markup=await self.back_markup("admin:members"),
        )

    async def _show_online_access(self, query, notice: str | None = None) -> None:
        rows = await self.db.fetchall(
            """SELECT m.id, m.display_name,
                      CASE WHEN o.active=1 THEN 1 ELSE 0 END AS exempt
               FROM members m LEFT JOIN online_access_exemptions o ON o.member_id=m.id
               WHERE m.status='active' ORDER BY m.display_name LIMIT 50"""
        )
        buttons = [
            [
                InlineKeyboardButton(
                    f"{'🌐' if row['exempt'] else '⚪'} {row['display_name']}",
                    callback_data=f"onlineexempt:{row['id']}:{0 if row['exempt'] else 1}",
                )
            ]
            for row in rows
        ]
        buttons.append([await self.back_button("admin:members")])
        title = await self.t("admin.online_access.title")
        await query.edit_message_text(
            f"{notice}\n\n{title}" if notice else title,
            reply_markup=InlineKeyboardMarkup(buttons),
        )

    async def _show_meeting_edit_fields(self, query, meeting_id: int) -> None:
        meeting = await self.db.fetchone("SELECT id FROM meetings WHERE id=?", (meeting_id,))
        if not meeting:
            raise BusinessError("meeting not found")
        await query.edit_message_text(
            await self.t("admin.meeting.edit_fields"),
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.edit_title"),
                            callback_data=f"editfield:{meeting_id}:title",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.edit_date"),
                            callback_data=f"editfield:{meeting_id}:date",
                        ),
                        InlineKeyboardButton(
                            await self.t("admin.button.edit_time"),
                            callback_data=f"editfield:{meeting_id}:time",
                        ),
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.edit_content"),
                            callback_data=f"editfield:{meeting_id}:content",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.set_online_link"),
                            callback_data=f"editfield:{meeting_id}:online",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            await self.t("admin.button.delete_meeting"),
                            callback_data=f"deletemeetask:{meeting_id}",
                        )
                    ],
                    [await self.back_button("admin:meetings")],
                ]
            ),
        )

    async def _finish_meeting_field_edit(
        self, message, actor_id: int, meeting_id: int, field: str
    ) -> None:
        await self.clear_state(actor_id)
        await self._notify_meeting_changed(meeting_id, field)
        meeting = await self.db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
        local_start = from_utc_iso(meeting["starts_at_utc"]).astimezone(self.business.zone)
        value = {
            "title": meeting["title"],
            "date": local_start.strftime("%d.%m.%Y"),
            "time": local_start.strftime("%H:%M"),
            "content": meeting["content"] or await self.t("label.not_set"),
        }[field]
        field_name = await self.t(f"label.meeting_field.{field}")
        await message.reply_text(
            await self.t(
                "admin.success",
                action=await self.t("admin.action.meeting_field", field_name=field_name),
                details=f"{meeting['title']} — {value}",
            ),
            reply_markup=await self.back_markup(f"editmeet:{meeting_id}"),
        )

    async def _notify_meeting_changed(self, meeting_id: int, field: str) -> None:
        meeting = await self.db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
        if not meeting:
            raise BusinessError("meeting not found")
        members = await self.business.expected_members(meeting_id)
        local_start = from_utc_iso(meeting["starts_at_utc"]).astimezone(self.business.zone)
        notice = await self.t(
            "meeting.changed",
            changed_field=await self.t(f"label.meeting_field.{field}"),
            meeting_title=meeting["title"],
            meeting_date=local_start.strftime("%d.%m.%Y"),
            meeting_time=local_start.strftime("%H:%M"),
            meeting_content=meeting["content"] or await self.t("label.not_set"),
        )
        stamp = to_utc_iso(utc_now())
        for member in members:
            await self.notifications.enqueue(
                f"meeting-changed:{meeting_id}:{field}:{stamp}:member:{member['id']}",
                int(member["telegram_id"]),
                "meeting_changed",
                notice,
            )

    async def _meeting_admin_text(self, meeting) -> str:
        roster = await self.business.meeting_roster(int(meeting["id"]))
        frozen = [row["display_name"] for row in roster if row["is_frozen"]]
        excused = [
            row["display_name"] for row in roster if not row["is_frozen"] and row["excuse_id"]
        ]
        expected = [
            row["display_name"] for row in roster if not row["is_frozen"] and not row["excuse_id"]
        ]
        local_start = from_utc_iso(meeting["starts_at_utc"]).astimezone(self.business.zone)
        return await self.t(
            "meeting.admin_view",
            meeting_title=meeting["title"],
            meeting_date=local_start.strftime("%d.%m.%Y"),
            meeting_time=local_start.strftime("%H:%M"),
            meeting_content=meeting["content"] or await self.t("label.not_set"),
            online_state=meeting["online_url"] or await self.t("label.not_set"),
            expected_count=len(expected),
            expected_names=await self._vertical_list(expected),
            excused_count=len(excused),
            excused_names=await self._vertical_list(excused),
            frozen_count=len(frozen),
            frozen_names=await self._vertical_list(frozen),
        )

    async def _vertical_list(self, values: list[str]) -> str:
        if not values:
            return await self.t("label.none")
        return "\n".join(f"• {value}" for value in values)

    def _meeting_title_with_date(self, title: str, starts_at_utc: str) -> str:
        date_text = from_utc_iso(starts_at_utc).astimezone(self.business.zone).strftime("%d.%m.%Y")
        return title if date_text in title else f"{title} — {date_text}"

    async def _attendance_report_text(self, meeting_id: int) -> str:
        meeting = await self.db.fetchone("SELECT * FROM meetings WHERE id=?", (meeting_id,))
        if not meeting:
            raise BusinessError("meeting not found")
        categories: dict[str, list[str]] = {
            key: []
            for key in (
                "present",
                "online",
                "excused_arrived",
                "excused_absent",
                "late_excuse",
                "pending_emergency",
                "unexcused",
                "late_reported_no_show",
                "late_unreported_arrived",
                "frozen",
                "admin_exception",
            )
        }
        if meeting["status"] == "finalized":
            rows = await self.db.fetchall(
                """SELECT a.*, m.display_name, e.is_late, e.emergency_status
                   FROM attendance a JOIN members m ON m.id=a.member_id
                   LEFT JOIN excuses e ON e.meeting_id=a.meeting_id AND e.member_id=a.member_id
                        AND e.withdrawn_at_utc IS NULL
                   WHERE a.meeting_id=?""",
                (meeting_id,),
            )
            for row in rows:
                status = row["status"]
                if row["emergency_status"] == "pending":
                    key = "pending_emergency"
                elif status == "frozen":
                    key = "frozen"
                elif status == "admin_exception":
                    key = "admin_exception"
                elif status == "present":
                    key = "online" if row["attendance_mode"] == "online" else "present"
                elif status.startswith("excused_"):
                    if row["is_late"] and row["emergency_status"] in {"not_required", "rejected"}:
                        key = "late_excuse"
                    else:
                        key = "excused_arrived" if row["physically_arrived"] else "excused_absent"
                elif status == "absent_unexcused":
                    key = "unexcused"
                else:
                    key = status
                categories[key].append(row["display_name"])
        else:
            roster = await self.business.meeting_roster(meeting_id)
            for row in roster:
                draft = await self.db.fetchone(
                    "SELECT draft_status FROM attendance_drafts WHERE meeting_id=? AND member_id=?",
                    (meeting_id, row["id"]),
                )
                if row["is_frozen"]:
                    key = "frozen"
                elif row["online_requested"]:
                    key = "online"
                elif row["excuse_id"]:
                    if row["emergency_status"] == "pending":
                        key = "pending_emergency"
                    elif row["is_late"] and row["emergency_status"] in {"not_required", "rejected"}:
                        key = "late_excuse"
                    else:
                        key = (
                            "excused_arrived"
                            if draft and draft["draft_status"] == "present"
                            else "excused_absent"
                        )
                elif draft and draft["draft_status"] == "late_unreported_arrived":
                    key = "late_unreported_arrived"
                elif draft and draft["draft_status"] == "absent":
                    late = await self.db.fetchone(
                        "SELECT 1 FROM lateness_reports WHERE meeting_id=? AND member_id=?",
                        (meeting_id, row["id"]),
                    )
                    key = "late_reported_no_show" if late else "unexcused"
                else:
                    key = "present"
                categories[key].append(row["display_name"])
        blocks = []
        for key, names in categories.items():
            label = await self.t(f"report.category.{key}")
            blocks.append(f"{label} ({len(names)})\n{await self._vertical_list(names)}")
        return "\n\n".join(blocks)

    async def _notify_finance_change(
        self, actor_id: int, fine_id: int, action: str, before
    ) -> None:
        after = await self.db.fetchone(
            """SELECT f.*, m.telegram_id AS member_telegram_id, mt.title AS meeting_title
               FROM fines f JOIN members m ON m.id=f.member_id
               JOIN meetings mt ON mt.id=f.meeting_id WHERE f.id=?""",
            (fine_id,),
        )
        before_state = f"{await self.fine_status_label(before['status'])} — {before['amount_cents'] / 100:.2f} €"
        after_state = (
            f"{await self.fine_status_label(after['status'])} — {after['amount_cents'] / 100:.2f} €"
        )
        now = utc_now()
        now_iso = to_utc_iso(now)
        await self.notifications.enqueue(
            f"member-finance-action:{fine_id}:{now_iso}",
            int(after["member_telegram_id"]),
            "fine_updated",
            await self.t(
                "member.finance_notice",
                meeting_title=after["meeting_title"],
                fine_id=fine_id,
                action=action,
                before_state=before_state,
                after_state=after_state,
            ),
        )
        if await self.business.role_for(actor_id) == Role.ADMIN:
            admin = await self.db.fetchone(
                "SELECT display_name FROM admins WHERE telegram_id=?", (actor_id,)
            )
            stamp = now.astimezone(self.business.zone).strftime("%d.%m.%Y %H:%M")
            await self.notifications.enqueue(
                f"finance-action:{actor_id}:{fine_id}:{now_iso}",
                self.business.super_admin_id,
                "admin_action",
                await self.t(
                    "admin.finance_notice",
                    admin_name=admin["display_name"],
                    fine_id=fine_id,
                    action=action,
                    before_state=before_state,
                    after_state=after_state,
                    timestamp=stamp,
                ),
            )

    async def _show_member_profile(
        self, query, member_id: int, back_callback: str = "admin:listmembers"
    ) -> None:
        member = await self.db.fetchone("SELECT * FROM members WHERE id=?", (member_id,))
        if not member:
            raise BusinessError("member not found")
        eligibility = await self.business.eligibility(member_id)
        fines = await self.business.member_fines(member_id)
        imposed = sum(r["amount_cents"] for r in fines if r["status"] != "waived")
        paid = sum(r["amount_cents"] for r in fines if r["status"] == "paid")
        unpaid = sum(r["amount_cents"] for r in fines if r["status"] == "unpaid")
        freezes = await self.db.fetchall(
            "SELECT starts_on, ends_on, ended_early_at_utc FROM freeze_periods WHERE member_id=? ORDER BY id DESC LIMIT 5",
            (member_id,),
        )
        freeze_parts = []
        for row in freezes:
            key = (
                "admin.freeze.period_ended_early"
                if row["ended_early_at_utc"]
                else "admin.freeze.period"
            )
            freeze_parts.append(
                await self.t(key, start_date=row["starts_on"], end_date=row["ends_on"])
            )
        freeze_text = (
            await self._vertical_list(freeze_parts)
            if freeze_parts
            else await self.t("admin.freeze.none")
        )
        attendance_rows = await self.db.fetchall(
            """SELECT a.*, mt.title, mt.starts_at_utc, e.is_late, e.emergency_status,
                      e.reason_text
               FROM attendance a JOIN meetings mt ON mt.id=a.meeting_id
               LEFT JOIN excuses e ON e.meeting_id=a.meeting_id AND e.member_id=a.member_id
                    AND e.withdrawn_at_utc IS NULL
               WHERE a.member_id=? ORDER BY mt.starts_at_utc DESC""",
            (member_id,),
        )
        free_reason_rows = await self.db.fetchall(
            """SELECT e.reason_text, mt.title, mt.starts_at_utc
               FROM excuses e JOIN meetings mt ON mt.id=e.meeting_id
               WHERE e.member_id=? AND e.reason_text IS NOT NULL AND TRIM(e.reason_text)<>''
                 AND e.withdrawn_at_utc IS NULL
               ORDER BY e.submitted_at_utc DESC""",
            (member_id,),
        )
        categories: dict[str, list[str]] = {}
        for row in attendance_rows:
            status = row["status"]
            if status == "present":
                key = "online" if row["attendance_mode"] == "online" else "present"
            elif status == "frozen":
                key = "frozen"
            elif status == "admin_exception":
                key = "admin_exception"
            elif status.startswith("excused_"):
                if row["is_late"] and row["emergency_status"] in {"not_required", "rejected"}:
                    key = "late_excuse"
                else:
                    key = "excused_arrived" if row["physically_arrived"] else "excused_absent"
            elif status == "absent_unexcused":
                key = "unexcused"
            else:
                key = status
            item = self._meeting_title_with_date(row["title"], row["starts_at_utc"])
            categories.setdefault(key, []).append(item)
        removed_period_meetings = await self.db.fetchall(
            """SELECT mt.title, mt.starts_at_utc FROM meetings mt
               WHERE mt.status='finalized' AND NOT EXISTS (
                   SELECT 1 FROM membership_periods mp WHERE mp.member_id=?
                     AND mp.starts_at_utc<=mt.starts_at_utc
                     AND (mp.ends_at_utc IS NULL OR mp.ends_at_utc>mt.starts_at_utc)
               ) ORDER BY mt.starts_at_utc DESC""",
            (member_id,),
        )
        if removed_period_meetings:
            categories["removed_period"] = [
                self._meeting_title_with_date(row["title"], row["starts_at_utc"])
                for row in removed_period_meetings
            ]
        detail_blocks = []
        for key, values in categories.items():
            detail_blocks.append(
                f"{await self.t(f'report.category.{key}')} ({len(values)})\n"
                f"{await self._vertical_list(values)}"
            )
        details = "\n\n".join(detail_blocks) if detail_blocks else await self.t("label.none")
        if free_reason_rows:
            reason_items = []
            for row in free_reason_rows:
                meeting_title = self._meeting_title_with_date(
                    row["title"], row["starts_at_utc"]
                )
                reason_items.append(f"{meeting_title} — {row['reason_text']}")
            details += "\n\n" + await self.t(
                "admin.member_free_reasons",
                reasons=await self._vertical_list(reason_items),
            )
        periods = await self.db.fetchall(
            "SELECT starts_at_utc, ends_at_utc FROM membership_periods WHERE member_id=? ORDER BY starts_at_utc",
            (member_id,),
        )
        period_parts = []
        for period in periods:
            start_text = (
                from_utc_iso(period["starts_at_utc"])
                .astimezone(self.business.zone)
                .strftime("%d.%m.%Y")
            )
            end_text = (
                from_utc_iso(period["ends_at_utc"])
                .astimezone(self.business.zone)
                .strftime("%d.%m.%Y")
                if period["ends_at_utc"]
                else "…"
            )
            period_parts.append(f"{start_text} → {end_text}")
        eligible_rows = [
            row for row in attendance_rows if row["status"] not in {"frozen", "admin_exception"}
        ]
        attendance_count = sum(row["status"] == "present" for row in eligible_rows)
        online_count = sum(
            row["status"] == "present" and row["attendance_mode"] == "online"
            for row in eligible_rows
        )
        text = await self.t(
            "admin.member_profile",
            member_name=member["display_name"],
            telegram_id=member["telegram_id"],
            member_status=await self.t(f"label.member.{member['status']}"),
            count_a=eligibility.count_a,
            count_b=eligibility.count_b,
            eligible=await self.t(
                "label.yes" if eligibility.eligible_a or eligibility.eligible_b else "label.no"
            ),
            imposed=f"{imposed / 100:.2f}",
            paid=f"{paid / 100:.2f}",
            unpaid=f"{unpaid / 100:.2f}",
            freezes=freeze_text,
            attendance_count=attendance_count,
            eligible_meetings=len(eligible_rows),
            online_count=online_count,
            details=details,
            membership_periods=await self._vertical_list(period_parts),
        )
        buttons = []
        if member["status"] == "active":
            buttons.append(
                [
                    InlineKeyboardButton(
                        await self.t("admin.button.remove_member"),
                        callback_data=f"remmemberask:{member_id}",
                    ),
                    InlineKeyboardButton(
                        await self.t("admin.button.rename_member"),
                        callback_data=f"renamemember:{member_id}",
                    ),
                ]
            )
        buttons.append([await self.back_button(back_callback)])
        await query.edit_message_text(
            text, reply_markup=InlineKeyboardMarkup(buttons) if buttons else None
        )

    async def _refresh_keyboards(self, actor_id: int) -> None:
        await self.business.require_role(actor_id, Role.SUPER_ADMIN)
        recipients = await self.db.fetchall(
            """SELECT telegram_id FROM members WHERE status='active'
               UNION SELECT telegram_id FROM admins WHERE active=1"""
        )
        text = await self.t("keyboard.updated")
        for row in recipients:
            keyboard = await self.main_keyboard(int(row["telegram_id"]))
            keyboard_text = [
                [button.text for button in keyboard_row] for keyboard_row in keyboard.keyboard
            ]
            await self.notifications.enqueue(
                f"keyboard-refresh:{to_utc_iso(utc_now())}:user:{row['telegram_id']}",
                int(row["telegram_id"]),
                "keyboard_refresh",
                text,
                reply_keyboard=keyboard_text,
            )

    async def _notify_admin_action(self, admin_id: int, action: str, target: str) -> None:
        admin = await self.db.fetchone(
            "SELECT display_name FROM admins WHERE telegram_id=?", (admin_id,)
        )
        action_key = {
            "attendance.draft": "admin.action.attendance_draft",
            "attendance.correct": "admin.action.attendance_correct",
            "meeting.finalize": "admin.action.meeting_finalize",
        }[action]
        text = await self.t(
            "admin.action_report",
            admin_name=admin["display_name"],
            action=await self.t(action_key),
            target=target,
            timestamp=utc_now().astimezone(self.business.zone).strftime("%d.%m.%Y %H:%M"),
        )
        await self.notifications.enqueue(
            f"admin-action:{admin_id}:{action}:{target}:{to_utc_iso(utc_now())}",
            self.business.super_admin_id,
            "admin_action",
            text,
        )

    async def get_state(self, telegram_id: int) -> tuple[str, dict[str, Any]] | None:
        row = await self.db.fetchone(
            "SELECT state, data_json FROM user_states WHERE telegram_id=?", (telegram_id,)
        )
        return (row["state"], json.loads(row["data_json"])) if row else None

    async def set_state(self, telegram_id: int, state: str, data: dict[str, Any]) -> None:
        await self.db.execute(
            """INSERT INTO user_states(telegram_id, state, data_json, updated_at_utc) VALUES (?, ?, ?, ?)
               ON CONFLICT(telegram_id) DO UPDATE SET state=excluded.state, data_json=excluded.data_json,
               updated_at_utc=excluded.updated_at_utc""",
            (telegram_id, state, json.dumps(data, ensure_ascii=False), to_utc_iso(utc_now())),
        )

    async def clear_state(self, telegram_id: int) -> None:
        await self.db.execute("DELETE FROM user_states WHERE telegram_id=?", (telegram_id,))
