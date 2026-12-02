from __future__ import annotations

import json
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DefaultTemplate:
    category: str
    value: str
    variables: tuple[str, ...] = ()

    @property
    def variables_json(self) -> str:
        return json.dumps(self.variables, ensure_ascii=False)


DEFAULT_SETTINGS: dict[str, str] = {
    "emergency_approval_required": "true",
    "lateness_enabled": "false",
    "lateness_grace_minutes": "10",
    "late_excuse_fine_cents": "500",
    "unexcused_absence_fine_cents": "1000",
    "excuse_late_threshold_hours": "12",
    "online_monthly_limit": "1",
}


DEFAULT_TEMPLATES: dict[str, DefaultTemplate] = {
    "button.next_meeting": DefaultTemplate("buttons", "📅 المجلس القادم"),
    "button.attendance": DefaultTemplate("buttons", "📊 سجل حضوري"),
    "button.fines": DefaultTemplate("buttons", "💶 غراماتي"),
    "button.rules": DefaultTemplate("buttons", "📜 قوانين المجلس"),
    "button.admin": DefaultTemplate("buttons", "⚙️ الإدارة"),
    "button.back": DefaultTemplate("buttons", "↩️ رجوع"),
    "button.cancel": DefaultTemplate("buttons", "❌ إلغاء"),
    "button.excuse": DefaultTemplate("buttons", "تقديم اعتذار"),
    "button.withdraw": DefaultTemplate("buttons", "طلب سحب الاعتذار"),
    "button.late": DefaultTemplate("buttons", "سأتأخر"),
    "welcome.member": DefaultTemplate(
        "welcome", "أهلاً {member_name}، اختر ما تريد من الأزرار أدناه.", ("member_name",)
    ),
    "member.added": DefaultTemplate(
        "notifications",
        "🎉 تمت إضافتك عضواً في المجلس باسم {member_name}. يمكنك الآن استخدام أزرار البوت أدناه.",
        ("member_name",),
    ),
    "welcome.unknown": DefaultTemplate(
        "welcome",
        "أهلاً بك. رقم Telegram الخاص بك هو: {telegram_id}\nتواصل مع الأدمن الرئيسي ليضيفك إلى المجلس.",
        ("telegram_id",),
    ),
    "help": DefaultTemplate(
        "general", "استخدم الأزرار الثابتة للتنقل. يمكنك استعمال /cancel لإلغاء العملية الحالية."
    ),
    "cancelled": DefaultTemplate("general", "تم إلغاء العملية الحالية."),
    "unauthorized": DefaultTemplate("errors", "ليس لديك صلاحية لتنفيذ هذا الإجراء."),
    "error.generic": DefaultTemplate("errors", "حدث خطأ غير متوقع. تم تسجيل المشكلة ليتم فحصها."),
    "meeting.none": DefaultTemplate("meetings", "لم تتم إضافة المجلس القادم بعد."),
    "meeting.member_view": DefaultTemplate(
        "meetings",
        "📅 {meeting_title}\n\nحالتك: {member_status}\nالمتوقع حضورهم: {expected_count}\nالمعتذرون: {excused_count}",
        ("meeting_title", "member_status", "expected_count", "excused_count"),
    ),
    "meeting.announcement": DefaultTemplate(
        "notifications",
        "📅 تمت إضافة مجلس جديد\n{meeting_title}\n🗓️ {meeting_date}\n🕒 {meeting_time}\n\n📝 محتوى المجلس:\n{meeting_content}",
        ("meeting_title", "meeting_date", "meeting_time", "meeting_content"),
    ),
    "meeting.changed": DefaultTemplate(
        "notifications", "تم تعديل المجلس:\n{meeting_title}", ("meeting_title",)
    ),
    "meeting.reminder": DefaultTemplate(
        "notifications",
        "⏰ تذكير بالمجلس القادم:\n{meeting_title}\nإذا كنت لن تستطيع الحضور، قدّم اعتذارك من صفحة المجلس.",
        ("meeting_title",),
    ),
    "meeting.created": DefaultTemplate("admin", "تم إنشاء المجلس وإرسال الإعلان للأعضاء النشطين."),
    "meeting.finalized": DefaultTemplate("admin", "تم تثبيت الحضور والغرامات بنجاح."),
    "meeting.finalize_preview": DefaultTemplate(
        "admin",
        "مراجعة الإنهاء:\nالحاضرون: {present_count}\nالغائبون: {absent_count}\nالمعتذرون: {excused_count}\nالغرامات المتوقعة: {fine_count}\n\nلا يتم اعتماد شيء قبل التأكيد.",
        ("present_count", "absent_count", "excused_count", "fine_count"),
    ),
    "excuse.choose_type": DefaultTemplate("excuses", "اختر نوع الاعتذار:"),
    "excuse.ask_emergency": DefaultTemplate("excuses", "هذا اعتذار متأخر. هل السبب ظرف طارئ؟"),
    "excuse.confirm": DefaultTemplate(
        "excuses",
        "تأكيد الاعتذار عن {meeting_title}\nالنوع: {excuse_type}\nطارئ: {emergency}",
        ("meeting_title", "excuse_type", "emergency"),
    ),
    "excuse.saved": DefaultTemplate("excuses", "تم حفظ اعتذارك."),
    "excuse.pending": DefaultTemplate(
        "excuses", "تم حفظ اعتذارك، وطلب إعفاء غرامة التأخر بانتظار قرار الأدمن."
    ),
    "excuse.too_late": DefaultTemplate(
        "excuses", "بدأ المجلس بالفعل. تواصل مع الأدمن الرئيسي إذا كان لديك ظرف استثنائي."
    ),
    "excuse.withdraw_requested": DefaultTemplate(
        "excuses", "تم إرسال طلب سحب الاعتذار للأدمن. يبقى اعتذارك سارياً حتى الموافقة."
    ),
    "excuse.withdraw_approved": DefaultTemplate(
        "notifications", "✅ وافق الأدمن على سحب اعتذارك، وسُجّلت حاضراً في المجلس."
    ),
    "excuse.withdraw_rejected": DefaultTemplate(
        "notifications", "⚠️ لم تتم الموافقة على سحب الاعتذار، وبقي اعتذارك سارياً."
    ),
    "emergency.approved": DefaultTemplate(
        "notifications", "✅ تم قبول صفة الطارئ، ولن تفرض غرامة الاعتذار المتأخر."
    ),
    "emergency.rejected": DefaultTemplate(
        "notifications", "⚠️ لم تُقبل صفة الطارئ، وفُرضت غرامة اعتذار متأخر بقيمة 5 يورو."
    ),
    "late.saved": DefaultTemplate("lateness", "تم تسجيل إبلاغك بالتأخر ضمن المهلة."),
    "late.admin_notice": DefaultTemplate(
        "notifications",
        "⏳ إبلاغ بالتأخر\nالعضو: {member_name}\nالمجلس: {meeting_title}",
        ("member_name", "meeting_title"),
    ),
    "late.closed": DefaultTemplate("lateness", "انتهت مهلة الإبلاغ عن التأخر."),
    "attendance.empty": DefaultTemplate("attendance", "لا يوجد سجل حضور حتى الآن."),
    "attendance.summary": DefaultTemplate(
        "attendance",
        "آخر المجالس:\n{rows}\n\nرصيد الغياب المحتسب (آخر 4 مجالس): {count_a}\nرصيد الغياب دون اعتذار (آخر 4 مجالس): {count_b}",
        ("rows", "count_a", "count_b"),
    ),
    "fines.empty": DefaultTemplate("fines", "لا توجد عليك غرامات."),
    "fines.summary": DefaultTemplate(
        "fines",
        "غراماتك:\n{rows}\n\nالمفروض: {total} €\nالمدفوع: {paid} €\nالمتبقي: {remaining} €",
        ("rows", "total", "paid", "remaining"),
    ),
    "fine.new": DefaultTemplate(
        "notifications",
        "🔴 فُرضت غرامة بقيمة {fine_amount} € عن مجلس {meeting_title}.\nالسبب: {fine_reason}",
        ("fine_amount", "meeting_title", "fine_reason"),
    ),
    "rules": DefaultTemplate(
        "general",
        "قوانين المجلس:\n• الأصل حضور كل عضو نشط ما لم يعتذر.\n• الاعتذار قبل 12 ساعة أو أكثر بلا غرامة تأخر.\n• الاعتذار المتأخر غير الطارئ: 5 يورو.\n• الغياب دون اعتذار: 10 يورو.\n• المرض والسفر لا يدخلان في رصيد الغياب المحتسب، بينما «غير ذلك» يدخل فيه.\n• الاستحقاق للمراجعة يكون عند 3 غيابات محتسبة أو غيابين دون اعتذار ضمن آخر 4 مجالس.",
    ),
    "freeze.active": DefaultTemplate("freeze", "عضويتك مجمّدة حتى نهاية {end_date}.", ("end_date",)),
    "freeze.ended": DefaultTemplate(
        "notifications", "▶️ انتهى تجميد عضويتك، وأصبحت عضويتك نشطة من جديد."
    ),
    "delivery.failed_admin": DefaultTemplate(
        "notifications",
        "⚠️ تعذّر إرسال {notification_type} إلى {member_name} ({telegram_id}).\nالسبب: {error}",
        ("notification_type", "member_name", "telegram_id", "error"),
    ),
    "eligibility.warning": DefaultTemplate(
        "notifications",
        "⚠️ تنبيه متابعة للعضو {member_name}: {rule_name} وصل إلى {count_value} ضمن آخر أربعة مجالس.",
        ("member_name", "rule_name", "count_value"),
    ),
    "eligibility.rule.counted_absence": DefaultTemplate("labels", "رصيد الغياب المحتسب"),
    "eligibility.rule.unexcused_absence": DefaultTemplate("labels", "رصيد الغياب دون اعتذار"),
    "admin.menu": DefaultTemplate("admin", "لوحة الإدارة — اختر الإجراء المطلوب:"),
    "admin.reply_keyboard_ready": DefaultTemplate(
        "admin",
        "تم فتح لوحة التحكم. يمكنك التنقل مباشرةً بين الأقسام من الأزرار الثابتة أسفل المحادثة.",
    ),
    "admin.inline_back_hint": DefaultTemplate(
        "admin", "عدت إلى لوحة التحكم. استخدم أزرار الأقسام الثابتة أسفل المحادثة."
    ),
    "admin.button.meetings": DefaultTemplate("buttons", "📅 إدارة المجالس"),
    "admin.button.attendance": DefaultTemplate("buttons", "✅ تثبيت الحضور"),
    "admin.button.members": DefaultTemplate("buttons", "👥 إدارة الأعضاء"),
    "admin.button.admins": DefaultTemplate("buttons", "🛡️ إدارة المشرفين"),
    "admin.button.approvals": DefaultTemplate("buttons", "📝 طلبات الموافقة"),
    "admin.button.fines": DefaultTemplate("buttons", "💶 إدارة الغرامات"),
    "admin.button.freezes": DefaultTemplate("buttons", "⏸️ التجميد"),
    "admin.button.settings": DefaultTemplate("buttons", "🔧 الإعدادات"),
    "admin.button.texts": DefaultTemplate("buttons", "✏️ إدارة النصوص"),
    "admin.button.refresh": DefaultTemplate("buttons", "🔄 تحديث واجهات المستخدمين"),
    "admin.button.backup": DefaultTemplate("buttons", "💾 النسخ الاحتياطي"),
    "admin.button.reports": DefaultTemplate("buttons", "📈 التقارير"),
    "admin.prompt.title": DefaultTemplate("admin", "أرسل عنوان المجلس كما تريد أن يظهر للأعضاء."),
    "admin.prompt.date": DefaultTemplate(
        "admin", "أرسل تاريخ المجلس بصيغة يوم.شهر.سنة، مثال: 29.11.2026"
    ),
    "admin.prompt.time": DefaultTemplate("admin", "أرسل وقت البداية بنظام 24 ساعة، مثال: 16:15"),
    "admin.prompt.member_id": DefaultTemplate("admin", "أرسل Telegram User ID للعضو."),
    "admin.prompt.member_name": DefaultTemplate("admin", "أرسل اسم العرض للعضو."),
    "admin.saved": DefaultTemplate("admin", "تم الحفظ بنجاح."),
    "admin.no_items": DefaultTemplate("admin", "لا توجد عناصر لعرضها."),
    "admin.refresh_confirm": DefaultTemplate(
        "admin",
        "سيتم إرسال رسالة جديدة ولوحة أزرار محدّثة لجميع الأعضاء والمشرفين. هل تريد المتابعة؟",
    ),
    "admin.refresh_queued": DefaultTemplate("admin", "تمت إضافة تحديث الواجهات إلى طابور الإرسال."),
    "backup.warning": DefaultTemplate(
        "admin",
        "الاستعادة سترجع جميع البيانات إلى وقت إنشاء النسخة، وستفقد التغييرات الأحدث. أرسل ملف SQLite فقط إذا كنت تريد المتابعة.",
    ),
    "backup.exported": DefaultTemplate(
        "admin", "هذه نسخة SQLite متسقة. احفظها في مكان آمن لأنها تحتوي بيانات شخصية."
    ),
    "backup.invalid": DefaultTemplate("errors", "الملف ليس نسخة ControBot سليمة أو متوافقة."),
    "backup.confirm_restore": DefaultTemplate(
        "admin",
        "تم التحقق من النسخة. تأكيد الاستعادة سيستبدل البيانات الحالية بعد إنشاء نسخة إنقاذ مؤقتة.",
    ),
    "backup.restored": DefaultTemplate(
        "admin", "تمت استعادة النسخة وإعادة تحميل قاعدة البيانات والمهام."
    ),
    "label.excuse.illness": DefaultTemplate("labels", "مرض"),
    "label.excuse.travel": DefaultTemplate("labels", "سفر"),
    "label.excuse.other": DefaultTemplate("labels", "غير ذلك"),
    "label.attendance.present": DefaultTemplate("labels", "حاضر"),
    "label.attendance.excused_illness": DefaultTemplate("labels", "معتذر — مرض"),
    "label.attendance.excused_travel": DefaultTemplate("labels", "معتذر — سفر"),
    "label.attendance.excused_other": DefaultTemplate("labels", "معتذر — غير ذلك"),
    "label.attendance.absent_unexcused": DefaultTemplate("labels", "غائب دون اعتذار"),
    "label.attendance.late_reported_no_show": DefaultTemplate("labels", "أبلغ بالتأخر ولم يحضر"),
    "label.attendance.late_unreported_arrived": DefaultTemplate(
        "labels", "وصل بعد المهلة دون إبلاغ — لا يحتسب حضوراً"
    ),
    "label.attendance.frozen": DefaultTemplate("labels", "مجمّد"),
    "label.fine.late_excuse": DefaultTemplate("labels", "اعتذار متأخر"),
    "label.fine.unexcused_absence": DefaultTemplate("labels", "غياب دون اعتذار"),
    "label.fine.paid": DefaultTemplate("labels", "مدفوعة"),
    "label.fine.waived": DefaultTemplate("labels", "معفاة"),
    "label.fine.unpaid": DefaultTemplate("labels", "غير مدفوعة"),
    "label.member.expected": DefaultTemplate("labels", "متوقع حضوره"),
    "label.member.excused": DefaultTemplate("labels", "معتذر"),
    "label.member.active": DefaultTemplate("labels", "نشط"),
    "label.member.removed": DefaultTemplate("labels", "مزال"),
    "label.enabled": DefaultTemplate("labels", "مفعّلة"),
    "label.disabled": DefaultTemplate("labels", "مطفأة"),
    "label.list_separator": DefaultTemplate("labels", "، "),
    "label.unknown_user": DefaultTemplate("labels", "مستخدم غير معروف"),
    "label.super_admin_name": DefaultTemplate("labels", "الأدمن الرئيسي"),
    "label.notification.meeting_reminder": DefaultTemplate("labels", "تذكير المجلس"),
    "label.notification.meeting_announcement": DefaultTemplate("labels", "إعلان المجلس"),
    "label.notification.delivery_failure": DefaultTemplate("labels", "تنبيه فشل إرسال"),
    "label.notification.freeze_ended": DefaultTemplate("labels", "انتهاء التجميد"),
    "label.notification.withdrawal_request": DefaultTemplate("labels", "طلب سحب اعتذار"),
    "label.notification.emergency_request": DefaultTemplate("labels", "طلب طارئ"),
    "label.notification.withdrawal_decision": DefaultTemplate("labels", "قرار سحب الاعتذار"),
    "label.notification.emergency_decision": DefaultTemplate("labels", "قرار الطارئ"),
    "label.notification.fine_created": DefaultTemplate("labels", "إشعار غرامة"),
    "label.notification.fine_updated": DefaultTemplate("labels", "تحديث غرامة"),
    "label.notification.eligibility_alert": DefaultTemplate("labels", "تنبيه الغياب"),
    "label.notification.member_added": DefaultTemplate("labels", "إشعار إضافة العضو"),
    "label.notification.keyboard_refresh": DefaultTemplate("labels", "تحديث الواجهة"),
    "label.notification.admin_action": DefaultTemplate("labels", "إجراء مشرف"),
    "label.yes": DefaultTemplate("buttons", "نعم"),
    "label.no": DefaultTemplate("buttons", "لا"),
    "label.approve": DefaultTemplate("buttons", "موافقة"),
    "label.reject": DefaultTemplate("buttons", "رفض"),
    "label.confirm": DefaultTemplate("buttons", "تأكيد"),
    "label.cancel": DefaultTemplate("buttons", "إلغاء"),
    "label.previous": DefaultTemplate("buttons", "⬅️ السابق"),
    "label.next": DefaultTemplate("buttons", "التالي ➡️"),
    "admin.error.invalid_action": DefaultTemplate(
        "errors", "تعذر تنفيذ الإجراء. حدّث الصفحة وحاول مجدداً."
    ),
    "admin.error.invalid_input": DefaultTemplate(
        "errors", "تعذر حفظ الإدخال. صححه أو استخدم /cancel للإلغاء."
    ),
    "admin.error.meeting_missing": DefaultTemplate("errors", "المجلس غير موجود."),
    "admin.error.member_missing": DefaultTemplate("errors", "العضو غير موجود."),
    "admin.withdrawal_request_notice": DefaultTemplate(
        "notifications", "🔔 طلب سحب اعتذار جديد رقم {request_id}.", ("request_id",)
    ),
    "admin.emergency_request_notice": DefaultTemplate(
        "notifications",
        "🚨 طلب اعتماد طارئ متأخر من {member_name} عن {meeting_title} — النوع: {excuse_type}",
        ("member_name", "meeting_title", "excuse_type"),
    ),
    "admin.prompt.waiver_reason": DefaultTemplate(
        "admin", "أرسل سبب الإعفاء لتسجيله في سجل التدقيق."
    ),
    "admin.prompt.fine_amount": DefaultTemplate(
        "admin", "أرسل القيمة الجديدة باليورو، مثال: 5 أو 7.50"
    ),
    "admin.prompt.settlement_reason": DefaultTemplate(
        "admin", "أرسل سبب قرار التسوية. هذا يسجل القرار فقط ولا ينفذ تحويلاً مالياً تلقائياً."
    ),
    "admin.prompt.correction_reason": DefaultTemplate(
        "admin", "أرسل سبب التصحيح الإداري. لن تُحذف أي دفعة مالية تلقائياً."
    ),
    "admin.prompt.admin_id": DefaultTemplate("admin", "أرسل Telegram User ID للمشرف."),
    "admin.prompt.admin_name": DefaultTemplate("admin", "أرسل اسم عرض المشرف."),
    "admin.prompt.freeze_member_id": DefaultTemplate(
        "admin", "أرسل Telegram User ID للعضو الذي تريد تجميده."
    ),
    "admin.prompt.freeze_start": DefaultTemplate(
        "admin", "أرسل تاريخ بداية التجميد بصيغة يوم.شهر.سنة."
    ),
    "admin.prompt.freeze_end": DefaultTemplate(
        "admin", "أرسل تاريخ نهاية التجميد (اليوم الأخير مشمول) بصيغة يوم.شهر.سنة."
    ),
    "admin.prompt.grace": DefaultTemplate("admin", "أرسل عدد دقائق السماح من 1 إلى 180."),
    "admin.prompt.fine_reason": DefaultTemplate("admin", "أرسل سبب تعديل الغرامة."),
    "admin.prompt.text_value": DefaultTemplate(
        "admin",
        "النص الحالي:\n{current_value}\n\nأرسل النص الجديد، أو /cancel للإلغاء.",
        ("current_value",),
    ),
    "admin.prompt.edit_title": DefaultTemplate(
        "admin", "العنوان الحالي: {meeting_title}\nأرسل العنوان الجديد.", ("meeting_title",)
    ),
    "admin.meetings.title": DefaultTemplate("admin", "إدارة المجالس"),
    "admin.members.title": DefaultTemplate("admin", "إدارة الأعضاء"),
    "admin.members.summary": DefaultTemplate(
        "admin", "👥 إدارة الأعضاء\n\n✅ عدد الأعضاء النشطين: {active_count}", ("active_count",)
    ),
    "admin.admins.title": DefaultTemplate("admin", "إدارة المشرفين"),
    "admin.freezes.title": DefaultTemplate("admin", "إدارة التجميد"),
    "admin.backup.title": DefaultTemplate("admin", "النسخ الاحتياطي والاستعادة"),
    "admin.approvals.title": DefaultTemplate("admin", "طلبات الموافقة:"),
    "admin.choose_meeting": DefaultTemplate("admin", "اختر المجلس:"),
    "admin.choose_member_correction": DefaultTemplate("admin", "اختر العضو المراد تصحيح سجله:"),
    "admin.choose_status": DefaultTemplate("admin", "اختر الحالة الصحيحة:"),
    "admin.members.choose": DefaultTemplate("admin", "الأعضاء — اختر عضواً لفتح ملفه:"),
    "admin.removed_members.choose": DefaultTemplate(
        "admin", "⛔ الأعضاء المزالون ({removed_count}) — اختر عضواً لفتح ملفه:",
        ("removed_count",),
    ),
    "admin.texts.choose": DefaultTemplate(
        "admin", "اختر النص لتعديله، أو ابحث بكلمة/مفتاح. يتم التحقق من متغيرات القالب قبل الحفظ."
    ),
    "admin.attendance.instructions": DefaultTemplate(
        "admin",
        "علّم الغائبين فقط؛ البقية يُحسبون حاضرين عند التثبيت.\nالصفحة {page} من {pages}",
        ("page", "pages"),
    ),
    "admin.settings.summary": DefaultTemplate(
        "admin",
        "الإعدادات:\nموافقة الطوارئ: {emergency_state}\nميزة التأخر: {lateness_state}\nمهلة التأخر الافتراضية: {grace} دقائق",
        ("emergency_state", "lateness_state", "grace"),
    ),
    "admin.fines.title": DefaultTemplate(
        "admin", "الغرامات غير المدفوعة، ثم المدفوعة التي لا تملك سجل تسوية:"
    ),
    "admin.remove_member.confirm": DefaultTemplate(
        "admin", "تأكيد إزالة العضو {member_name}؟ لن تحذف سجلاته التاريخية.", ("member_name",)
    ),
    "admin.remove_admin.confirm": DefaultTemplate("admin", "تأكيد إزالة صلاحية هذا المشرف؟"),
    "admin.unfreeze.confirm": DefaultTemplate("admin", "تأكيد فك التجميد مبكراً؟"),
    "admin.correction.payment_conflict": DefaultTemplate(
        "admin", " توجد دفعة مدفوعة ويجب تسويتها صراحةً دون حذفها."
    ),
    "admin.settlement.recorded": DefaultTemplate(
        "admin", " تم تسجيل القرار محاسبياً فقط؛ لا يوجد رد مالي تلقائي."
    ),
    "admin.button.create_meeting": DefaultTemplate("buttons", "➕ إنشاء مجلس"),
    "admin.button.add_member": DefaultTemplate("buttons", "➕ إضافة عضو"),
    "admin.button.member_list": DefaultTemplate("buttons", "📋 القائمة"),
    "admin.button.removed_members": DefaultTemplate("buttons", "⛔ عرض الأعضاء المزالين"),
    "admin.button.add_admin": DefaultTemplate("buttons", "➕ إضافة مشرف"),
    "admin.button.new_freeze": DefaultTemplate("buttons", "➕ تجميد عضو"),
    "admin.button.export_backup": DefaultTemplate("buttons", "📤 تصدير نسخة"),
    "admin.button.restore_backup": DefaultTemplate("buttons", "📥 استعادة نسخة"),
    "admin.button.finalize": DefaultTemplate("buttons", "تأكيد الإنهاء"),
    "button.finalize_meeting": DefaultTemplate("buttons", "إنهاء المجلس وتثبيت الحضور"),
    "admin.button.return_edit": DefaultTemplate("buttons", "العودة للتعديل"),
    "admin.button.arrived_late": DefaultTemplate("buttons", "وصل بعد المهلة"),
    "admin.button.pay": DefaultTemplate("buttons", "تسجيل السداد"),
    "admin.button.waive": DefaultTemplate("buttons", "إعفاء"),
    "admin.button.adjust": DefaultTemplate("buttons", "تعديل"),
    "admin.button.refund": DefaultTemplate("buttons", "تسجيل رد"),
    "admin.button.credit": DefaultTemplate("buttons", "تسجيل رصيد"),
    "admin.button.restore_default": DefaultTemplate("buttons", "استعادة الافتراضي"),
    "admin.button.remove_member": DefaultTemplate("buttons", "إزالة العضو"),
    "admin.button.confirm_remove": DefaultTemplate("buttons", "تأكيد الإزالة"),
    "admin.button.toggle_emergency": DefaultTemplate("buttons", "تبديل موافقة الطوارئ"),
    "admin.button.toggle_lateness": DefaultTemplate("buttons", "تبديل ميزة التأخر"),
    "admin.button.edit_grace": DefaultTemplate("buttons", "تعديل الدقائق"),
    "admin.button.search_texts": DefaultTemplate("buttons", "🔎 بحث"),
    "admin.button.edit_meeting_named": DefaultTemplate(
        "buttons", "✏️ {meeting_title}", ("meeting_title",)
    ),
    "admin.button.remove_admin_named": DefaultTemplate(
        "buttons", "إزالة {admin_name}", ("admin_name",)
    ),
    "admin.button.correct_meeting_named": DefaultTemplate(
        "buttons", "تصحيح: {meeting_title}", ("meeting_title",)
    ),
    "admin.button.unfreeze_named": DefaultTemplate(
        "buttons", "فك {member_name} (حتى {end_date})", ("member_name", "end_date")
    ),
    "admin.approval.emergency_row": DefaultTemplate(
        "admin", "طارئ: {member_name} — {meeting_title}", ("member_name", "meeting_title")
    ),
    "admin.approval.withdrawal_row": DefaultTemplate(
        "admin", "سحب: {member_name} — {meeting_title}", ("member_name", "meeting_title")
    ),
    "admin.fine.paid_row": DefaultTemplate(
        "admin",
        "مدفوعة #{fine_id} — {member_name} — {amount} €",
        ("fine_id", "member_name", "amount"),
    ),
    "admin.freeze.period": DefaultTemplate(
        "reports", "{start_date} → {end_date}", ("start_date", "end_date")
    ),
    "admin.freeze.period_ended_early": DefaultTemplate(
        "reports", "{start_date} → {end_date} (فُك مبكراً)", ("start_date", "end_date")
    ),
    "admin.freeze.none": DefaultTemplate("reports", "لا يوجد"),
    "admin.action.attendance_draft": DefaultTemplate("labels", "تعديل مراجعة الحضور"),
    "admin.action.attendance_correct": DefaultTemplate("labels", "تصحيح حضور مجلس سابق"),
    "admin.action.meeting_finalize": DefaultTemplate("labels", "تثبيت المجلس"),
    "admin.texts.page": DefaultTemplate(
        "admin", "إدارة النصوص — الصفحة {page} من {pages}", ("page", "pages")
    ),
    "admin.prompt.text_search": DefaultTemplate(
        "admin", "أرسل كلمة من النص أو المفتاح أو التصنيف للبحث."
    ),
    "admin.report.summary": DefaultTemplate(
        "reports",
        "تقرير مختصر:\nسجلات الحضور: {attendance_total}\nالحضور: {present_total}\nإجمالي الغيابات المحتسبة تاريخياً: {count_a}\nإجمالي الغياب دون اعتذار تاريخياً: {count_b}\n\nالغرامات المفروضة: {imposed} €\nالمدفوع: {paid} €\nالمتبقي: {unpaid} €",
        ("attendance_total", "present_total", "count_a", "count_b", "imposed", "paid", "unpaid"),
    ),
    "admin.member_profile": DefaultTemplate(
        "reports",
        "ملف العضو: {member_name}\nTelegram ID: {telegram_id}\nالحالة: {member_status}\nرصيد الغياب المحتسب (آخر 4 مجالس): {count_a}\nرصيد الغياب دون اعتذار (آخر 4 مجالس): {count_b}\nمستحق للاستبعاد: {eligible}\nالغرامات: مفروض {imposed} €، مدفوع {paid} €، متبقٍ {unpaid} €\nآخر فترات التجميد: {freezes}",
        (
            "member_name",
            "telegram_id",
            "member_status",
            "count_a",
            "count_b",
            "eligible",
            "imposed",
            "paid",
            "unpaid",
            "freezes",
        ),
    ),
    "admin.restore.expired": DefaultTemplate(
        "errors", "انتهت صلاحية ملف الاستعادة؛ أرسله من جديد."
    ),
    "admin.restore.failed": DefaultTemplate(
        "errors", "فشلت الاستعادة وتمت محاولة الرجوع للحالة السابقة."
    ),
    "command.start": DefaultTemplate("commands", "بدء البوت وعرض الواجهة"),
    "command.help": DefaultTemplate("commands", "عرض المساعدة"),
    "command.cancel": DefaultTemplate("commands", "إلغاء العملية الحالية"),
    "command.admin": DefaultTemplate("commands", "فتح لوحة التحكم"),
    "admin.action_report": DefaultTemplate(
        "notifications",
        "🔔 إجراء مشرف:\nالمشرف: {admin_name}\nالإجراء: {action}\nالعنصر: {target}\nالوقت: {timestamp}",
        ("admin_name", "action", "target", "timestamp"),
    ),
    "keyboard.updated": DefaultTemplate(
        "notifications", "🔄 تم تحديث واجهة البوت. استخدم الأزرار الجديدة أدناه."
    ),
}

# Extended workflows. Keeping these in one block makes the large Telegram UI
# additions easy to audit while preserving customized values during migrations.
DEFAULT_TEMPLATES.update(
    {
        "meeting.changed": DefaultTemplate(
            "notifications",
            "⚠️ تم تعديل {changed_field}\n📅 {meeting_title}\n🗓️ {meeting_date}\n🕒 {meeting_time}\n\n📝 محتوى المجلس:\n{meeting_content}",
            (
                "changed_field",
                "meeting_title",
                "meeting_date",
                "meeting_time",
                "meeting_content",
            ),
        ),
        "button.online": DefaultTemplate("buttons", "🌐 طلب رابط الأونلاين"),
        "button.withdraw": DefaultTemplate("buttons", "↩️ سحب الاعتذار"),
        "meeting.member_view": DefaultTemplate(
            "meetings",
            "📅 {meeting_title}\n🗓️ {meeting_date}\n🕒 {meeting_time}\n\n📝 محتوى المجلس:\n{meeting_content}\n\n👤 حالتك: {member_status}",
            (
                "meeting_title",
                "meeting_date",
                "meeting_time",
                "meeting_content",
                "member_status",
            ),
        ),
        "meeting.admin_view": DefaultTemplate(
            "admin",
            "📅 {meeting_title}\n🗓️ {meeting_date}\n🕒 {meeting_time}\n\n📝 محتوى المجلس:\n{meeting_content}\n\n🌐 رابط الأونلاين: {online_state}\n\n✅ المتوقع حضورهم ({expected_count})\n{expected_names}\n\n📝 المعتذرون ({excused_count})\n{excused_names}\n\n⏸️ المجمّدون ({frozen_count})\n{frozen_names}",
            (
                "meeting_title",
                "meeting_date",
                "meeting_time",
                "meeting_content",
                "online_state",
                "expected_count",
                "expected_names",
                "excused_count",
                "excused_names",
                "frozen_count",
                "frozen_names",
            ),
        ),
        "label.not_set": DefaultTemplate("labels", "غير مضاف"),
        "label.none": DefaultTemplate("labels", "لا أحد"),
        "label.attendance.admin_exception": DefaultTemplate("labels", "🛡️ استثناء إداري"),
        "label.attendance.online": DefaultTemplate("labels", "🌐 حاضر أونلاين"),
        "label.permission.attendance": DefaultTemplate("labels", "✅ الحضور"),
        "label.permission.finance": DefaultTemplate("labels", "💶 المالية"),
        "label.permission.both": DefaultTemplate("labels", "✅ الحضور + 💶 المالية"),
        "label.permission.none": DefaultTemplate("labels", "بلا صلاحيات"),
        "label.join.unlimited": DefaultTemplate("labels", "غير محدود"),
        "label.meeting.open": DefaultTemplate("labels", "🟢"),
        "label.meeting.finalized": DefaultTemplate("labels", "🏁"),
        "excuse.ask_reason": DefaultTemplate(
            "excuses", "✍️ اكتب سبب الاعتذار باختصار. ستظهر هذه المعلومة في ملفك الإداري فقط."
        ),
        "excuse.withdrawn": DefaultTemplate(
            "excuses", "✅ تم سحب الاعتذار فوراً، وأُبلغ الأدمن الرئيسي بالتغيير."
        ),
        "excuse.member_notice": DefaultTemplate(
            "notifications",
            "🔔 تغيير اعتذار\nالعضو: {member_name}\nالمجلس: {meeting_title}\nالإجراء: {action}",
            ("member_name", "meeting_title", "action"),
        ),
        "excuse.notice_reason": DefaultTemplate(
            "notifications", "📝 السبب: {reason_text}", ("reason_text",)
        ),
        "excuse.action.submitted": DefaultTemplate("labels", "قدّم اعتذاراً"),
        "excuse.action.withdrawn": DefaultTemplate("labels", "سحب اعتذاره"),
        "admin.member_free_reasons": DefaultTemplate(
            "reports", "✍️ أسباب «غير ذلك» المكتوبة\n{reasons}", ("reasons",)
        ),
        "excuse.arrived_warning": DefaultTemplate(
            "notifications",
            "⚠️ كنت معتذراً وسُجل أنك حضرت. إذا نسيت سحب الاعتذار فتواصل مع الأدمن الرئيسي لتصحيح السجل.",
        ),
        "online.confirm": DefaultTemplate(
            "online",
            "⚠️ تأكيد الحضور أونلاين\nسيُحسب حضورك في هذا المجلس ويُستهلك طلب من حد هذا الشهر. هل تريد المتابعة؟",
        ),
        "online.delivered": DefaultTemplate(
            "online", "✅ تم تسجيلك حاضراً أونلاين.\n\n🔗 الرابط:\n{online_url}", ("online_url",)
        ),
        "online.used": DefaultTemplate(
            "online", "⚠️ استهلكت الحد المتاح لهذا الشهر. تواصل مع المشرف ليعطيك الرابط عند الحاجة."
        ),
        "online.frozen": DefaultTemplate(
            "online", "⏸️ عضويتك مجمّدة لهذا المجلس. تواصل مع المشرفين ليعطوك الرابط بشكل مباشر."
        ),
        "online.excused": DefaultTemplate(
            "online", "📝 لديك اعتذار فعّال. اسحب الاعتذار أولاً ثم اطلب رابط الأونلاين."
        ),
        "online.unavailable": DefaultTemplate("online", "🌐 لم يُضف رابط أونلاين لهذا المجلس بعد."),
        "online.admin_notice": DefaultTemplate(
            "notifications",
            "🌐 طلب حضور أونلاين\nالعضو: {member_name}\nالمجلس: {meeting_title}",
            ("member_name", "meeting_title"),
        ),
        "online.link_changed": DefaultTemplate(
            "notifications",
            "⚠️ تحديث رابط الأونلاين\nالمجلس: {meeting_title}\nالرابط الحالي: {online_state}",
            ("meeting_title", "online_state"),
        ),
        "join.prompt.name": DefaultTemplate(
            "join", "👋 أهلاً بك. أرسل اسمك الكامل ليتم تسجيل عضويتك."
        ),
        "join.invalid": DefaultTemplate(
            "join", "⛔ رابط الدخول غير صالح أو متوقف أو انتهى عدد استخداماته."
        ),
        "join.completed": DefaultTemplate(
            "join",
            "✅ تم تفعيل عضويتك باسم {member_name}. يمكنك استخدام البوت الآن.",
            ("member_name",),
        ),
        "join.already_active": DefaultTemplate(
            "join", "ℹ️ عضويتك فعّالة أصلاً؛ لم يُستهلك استخدام من الرابط."
        ),
        "join.admin_notice": DefaultTemplate(
            "notifications",
            "🔔 انضمام عضو عبر رابط\nالعضو: {member_name}\nTelegram ID: {telegram_id}\nالحالة: {join_state}",
            ("member_name", "telegram_id", "join_state"),
        ),
        "join.state.new": DefaultTemplate("labels", "عضو جديد"),
        "join.state.reactivated": DefaultTemplate("labels", "عضو عاد بعد الإزالة"),
        "admin.button.generate_link": DefaultTemplate("buttons", "🔗 توليد رابط دخول"),
        "admin.button.disable_link": DefaultTemplate("buttons", "⛔ إيقاف رابط دخول"),
        "admin.button.limited_link": DefaultTemplate("buttons", "🔢 استخدام محدد"),
        "admin.button.unlimited_link": DefaultTemplate("buttons", "♾️ استخدام غير محدود"),
        "admin.prompt.join_uses": DefaultTemplate(
            "admin", "أرسل عدد مرات الاستخدام المسموح بها للرابط."
        ),
        "admin.join.generated": DefaultTemplate(
            "admin",
            "✅ تم توليد الرابط.\nالنوع: {limit}\n\n{join_url}\n\nملاحظة: قد يطلب Telegram من المستخدم الضغط على Start أول مرة.",
            ("limit", "join_url"),
        ),
        "admin.join.active_title": DefaultTemplate("admin", "اختر رابطاً فعّالاً لإيقافه:"),
        "admin.join.row": DefaultTemplate("admin", "🔗 #{link_id} — {usage}", ("link_id", "usage")),
        "admin.button.online_access": DefaultTemplate("buttons", "🌐 إدارة طلب الروابط"),
        "admin.online_access.title": DefaultTemplate(
            "admin", "🌐 اختر عضواً لتفعيل أو إلغاء الطلب غير المحدود:"
        ),
        "admin.button.set_online_link": DefaultTemplate("buttons", "🌐 إضافة/تعديل رابط الأونلاين"),
        "admin.meeting.edit_fields": DefaultTemplate(
            "admin", "✏️ اختر الحقل الذي تريد تعديله فقط:"
        ),
        "admin.button.edit_title": DefaultTemplate("buttons", "✏️ تعديل العنوان"),
        "admin.button.edit_date": DefaultTemplate("buttons", "🗓️ تعديل التاريخ"),
        "admin.button.edit_time": DefaultTemplate("buttons", "🕒 تعديل الوقت"),
        "admin.button.edit_content": DefaultTemplate("buttons", "📝 تعديل محتوى المجلس"),
        "admin.button.delete_meeting": DefaultTemplate("buttons", "🗑️ حذف المجلس نهائياً"),
        "admin.button.confirm_delete_meeting": DefaultTemplate(
            "buttons", "🗑️ نعم، حذف المجلس"
        ),
        "admin.meeting.delete_confirm": DefaultTemplate(
            "admin",
            "⚠️ هل تريد حذف هذا المجلس نهائياً؟\n\n📅 {meeting_title}\n🗓️ {meeting_date}\n🕒 {meeting_time}\n\nسيُلغى التذكير وتُحذف الاعتذارات وطلبات الأونلاين المرتبطة به. لا يمكن التراجع عن هذا الإجراء.",
            ("meeting_title", "meeting_date", "meeting_time"),
        ),
        "admin.meeting.deleted": DefaultTemplate(
            "admin", "✅ تم حذف المجلس القادم نهائياً وإرسال إشعار الإلغاء للأعضاء."
        ),
        "meeting.deleted_notice": DefaultTemplate(
            "notifications",
            "🚫 تم إلغاء المجلس القادم وحذفه:\n📅 {meeting_title}\n🗓️ {meeting_date}\n🕒 {meeting_time}",
            ("meeting_title", "meeting_date", "meeting_time"),
        ),
        "admin.prompt.content": DefaultTemplate(
            "admin", "📝 أرسل نصاً بسيطاً يصف محتوى المجلس."
        ),
        "admin.prompt.edit_date": DefaultTemplate(
            "admin", "🗓️ التاريخ الحالي: {meeting_date}\nأرسل التاريخ الجديد بصيغة يوم.شهر.سنة.",
            ("meeting_date",),
        ),
        "admin.prompt.edit_time": DefaultTemplate(
            "admin", "🕒 الوقت الحالي: {meeting_time}\nأرسل الوقت الجديد بصيغة ساعة:دقيقة.",
            ("meeting_time",),
        ),
        "admin.prompt.edit_content": DefaultTemplate(
            "admin", "📝 المحتوى الحالي:\n{meeting_content}\n\nأرسل محتوى المجلس الجديد.",
            ("meeting_content",),
        ),
        "label.meeting_field.title": DefaultTemplate("labels", "عنوان المجلس"),
        "label.meeting_field.date": DefaultTemplate("labels", "تاريخ المجلس"),
        "label.meeting_field.time": DefaultTemplate("labels", "وقت المجلس"),
        "label.meeting_field.content": DefaultTemplate("labels", "محتوى المجلس"),
        "admin.prompt.online_link": DefaultTemplate(
            "admin", "أرسل رابط حضور الأونلاين للمجلس. أرسل - لإزالته."
        ),
        "admin.button.admin_permissions": DefaultTemplate("buttons", "🛡️ تعديل الصلاحيات"),
        "admin.admin_row": DefaultTemplate(
            "admin", "{admin_name} — {permissions}", ("admin_name", "permissions")
        ),
        "admin.choose_permissions": DefaultTemplate(
            "admin", "اختر صلاحيات المشرف {admin_name}:", ("admin_name",)
        ),
        "admin.admins.choose_member": DefaultTemplate(
            "admin", "👥 اختر عضواً نشطاً لمنحه صلاحيات الإشراف:"
        ),
        "admin.promoted_notice": DefaultTemplate(
            "notifications",
            "🛡️ تم تعيينك مشرفاً في البوت.\nصلاحياتك: {permissions}\nتبقى عضويتك وإشعاراتك العادية فعّالة كما هي.",
            ("permissions",),
        ),
        "admin.permissions_changed_notice": DefaultTemplate(
            "notifications",
            "🛡️ تم تعديل صلاحيات الإشراف الخاصة بك.\nصلاحياتك الحالية: {permissions}",
            ("permissions",),
        ),
        "admin.supervision_removed_notice": DefaultTemplate(
            "notifications",
            "🛡️ تم إلغاء صلاحيات الإشراف الخاصة بك، وتبقى عضويتك العادية فعّالة.",
        ),
        "label.notification.admin_role_changed": DefaultTemplate(
            "labels", "تغيير صلاحيات الإشراف"
        ),
        "admin.permission.saved": DefaultTemplate("admin", "✅ حُفظت صلاحيات المشرف."),
        "admin.button.permission_attendance": DefaultTemplate("buttons", "الحضور"),
        "admin.button.permission_finance": DefaultTemplate("buttons", "المالية"),
        "admin.button.permission_both": DefaultTemplate("buttons", "✅💶 الاثنتان"),
        "admin.button.save_permissions": DefaultTemplate("buttons", "💾 حفظ الصلاحيات"),
        "admin.attendance.instructions": DefaultTemplate(
            "admin",
            "✅ اضغط على الاسم للتبديل بين الحضور والغياب. المعتذر يظهر ❌، والطارئ المعلّق يظهر ✅، والمجمّد لا يمكن تعديله.\nالصفحة {page} من {pages}",
            ("page", "pages"),
        ),
        "admin.attendance.report": DefaultTemplate(
            "admin", "📋 تقرير المجلس التفصيلي\n{report}", ("report",)
        ),
        "report.category.present": DefaultTemplate("reports", "✅ حاضرون"),
        "report.category.online": DefaultTemplate("reports", "🌐 حاضرون أونلاين"),
        "report.category.excused_arrived": DefaultTemplate("reports", "⚠️ معتذرون وحضروا"),
        "report.category.excused_absent": DefaultTemplate("reports", "📝 معتذرون وغابوا"),
        "report.category.late_excuse": DefaultTemplate("reports", "💶 اعتذار متأخر"),
        "report.category.pending_emergency": DefaultTemplate("reports", "🚨 طارئ بانتظار الموافقة"),
        "report.category.unexcused": DefaultTemplate("reports", "❌ غياب دون اعتذار"),
        "report.category.late_reported_no_show": DefaultTemplate(
            "reports", "⏳ أبلغ بالتأخر ولم يحضر"
        ),
        "report.category.late_unreported_arrived": DefaultTemplate(
            "reports", "⌛ وصل متأخراً دون إبلاغ"
        ),
        "report.category.frozen": DefaultTemplate("reports", "⏸️ مجمّدون"),
        "report.category.admin_exception": DefaultTemplate("reports", "🛡️ استثناءات إدارية"),
        "report.category.removed_period": DefaultTemplate("reports", "🚪 مجالس خارج فترة العضوية"),
        "admin.button.detailed_report": DefaultTemplate("buttons", "📋 التقرير التفصيلي"),
        "admin.fines.title": DefaultTemplate("admin", "💶 إدارة الغرامات — اختر طريقة العرض:"),
        "admin.button.fines_by_member": DefaultTemplate("buttons", "👤 حسب العضو"),
        "admin.button.fines_by_meeting": DefaultTemplate("buttons", "📅 حسب المجلس"),
        "admin.button.fines_by_status": DefaultTemplate("buttons", "📊 حسب الحالة والتاريخ"),
        "admin.fines.choose_member": DefaultTemplate("admin", "اختر العضو لعرض غراماته:"),
        "admin.fines.choose_meeting": DefaultTemplate("admin", "اختر المجلس لعرض غراماته:"),
        "label.fine.group.open": DefaultTemplate("labels", "🔴 غرامات مفتوحة"),
        "label.fine.group.settled": DefaultTemplate("labels", "✅ كلها مسددة أو معفاة"),
        "label.fine.group.none": DefaultTemplate("labels", "⚪ لا غرامات"),
        "admin.fine.item": DefaultTemplate(
            "admin",
            "💶 غرامة #{fine_id}\nالحالة: {fine_status}\nالعضو: {member_name}\nالمجلس: {meeting_title}\nالقيمة: {amount} €",
            ("fine_id", "fine_status", "member_name", "meeting_title", "amount"),
        ),
        "admin.fine.list_row": DefaultTemplate(
            "admin",
            "{status_icon} #{fine_id} — {member_name}",
            ("status_icon", "fine_id", "member_name"),
        ),
        "admin.button.reopen": DefaultTemplate("buttons", "إلغاء الإعفاء"),
        "admin.finance_notice": DefaultTemplate(
            "notifications",
            "⚠️ إجراء مالي من مشرف\nالمشرف: {admin_name}\nالغرامة: #{fine_id}\nالإجراء: {action}\nقبل: {before_state}\nبعد: {after_state}\nالوقت: {timestamp}",
            ("admin_name", "fine_id", "action", "before_state", "after_state", "timestamp"),
        ),
        "admin.settings.summary": DefaultTemplate(
            "admin",
            "🔧 الإعدادات\nموافقة الطوارئ: {emergency_state}\nميزة التأخر: {lateness_state}\nمهلة التأخر: {grace} دقيقة\nغرامة الاعتذار المتأخر: {late_fine} €\nغرامة الغياب دون اعتذار: {absence_fine} €\nحد الاعتذار المتأخر: {threshold} ساعة\nحد الأونلاين الشهري: {online_limit}",
            (
                "emergency_state",
                "lateness_state",
                "grace",
                "late_fine",
                "absence_fine",
                "threshold",
                "online_limit",
            ),
        ),
        "member.finance_notice": DefaultTemplate(
            "notifications",
            "💶 تحديث على غرامتك\n📅 المجلس: {meeting_title}\n🔢 رقم الغرامة: #{fine_id}\n🛠️ الإجراء: {action}\nقبل: {before_state}\nبعد: {after_state}",
            ("meeting_title", "fine_id", "action", "before_state", "after_state"),
        ),
        "admin.button.edit_late_fine": DefaultTemplate("buttons", "💶 غرامة الاعتذار المتأخر"),
        "admin.button.edit_absence_fine": DefaultTemplate("buttons", "💶 غرامة الغياب"),
        "admin.button.edit_threshold": DefaultTemplate("buttons", "⏱️ مهلة الاعتذار"),
        "admin.button.edit_online_limit": DefaultTemplate("buttons", "🌐 الحد الشهري"),
        "admin.prompt.setting_integer": DefaultTemplate(
            "admin", "أرسل القيمة الرقمية الجديدة لـ {setting_name}.", ("setting_name",)
        ),
        "admin.button.reports_detailed": DefaultTemplate("buttons", "📊 التقرير التفصيلي"),
        "admin.button.eligibility_watch": DefaultTemplate(
            "buttons", "⚠️ متابعة خطر الاستبعاد"
        ),
        "admin.report.detailed": DefaultTemplate(
            "reports", "📊 تقرير تفصيلي\n{report}", ("report",)
        ),
        "admin.eligibility_watch": DefaultTemplate(
            "reports",
            "⚠️ متابعة خطر الاستبعاد\n\nالحساب من آخر أربعة مجالس عامة، ولا يتم استبعاد أي عضو تلقائياً. رصيد الغياب المحتسب يشمل «غير ذلك» حتى لو كان طارئاً مقبولاً؛ قبول الطارئ يعفي من الغرامة فقط. المرض والسفر لا يدخلان في هذا الرصيد.\n\n🚨 مستحقون للمراجعة: {eligible_count}\n⚠️ قريبون من الحد: {warning_count}\n\n{rows}\n\nالصفحة {page} من {pages}",
            ("eligible_count", "warning_count", "rows", "page", "pages"),
        ),
        "admin.eligibility_watch.row": DefaultTemplate(
            "reports",
            "{state_icon} {member_name} — {state}\n• رصيد الغياب المحتسب: {count_a}/3\n• الغياب دون اعتذار: {count_b}/2",
            ("state_icon", "member_name", "state", "count_a", "count_b"),
        ),
        "admin.eligibility_watch.empty": DefaultTemplate(
            "reports", "✅ لا يوجد حالياً أعضاء مستحقون للمراجعة أو قريبون من الحد."
        ),
        "label.eligibility.eligible": DefaultTemplate("labels", "مستحق للمراجعة"),
        "label.eligibility.warning": DefaultTemplate("labels", "قريب من الحد"),
        "report.metric.members": DefaultTemplate("reports", "👥 الأعضاء النشطون"),
        "report.metric.meetings": DefaultTemplate("reports", "📅 المجالس المنتهية"),
        "report.metric.attendance_rate": DefaultTemplate(
            "reports", "✅ نسبة الحضور من السجلات المحتسبة"
        ),
        "report.metric.online": DefaultTemplate("reports", "🌐 مرات الحضور أونلاين"),
        "report.metric.excuses": DefaultTemplate("reports", "📝 الاعتذارات الفعالة تاريخياً"),
        "report.metric.pending": DefaultTemplate("reports", "🚨 طلبات الطوارئ المعلقة"),
        "report.metric.fines_open": DefaultTemplate("reports", "🔴 الغرامات المفتوحة"),
        "report.metric.fines_paid": DefaultTemplate("reports", "✅ الغرامات المدفوعة"),
        "report.metric.fines_waived": DefaultTemplate("reports", "⚪ الغرامات المعفاة"),
        "report.metric.open_amount": DefaultTemplate("reports", "💶 المبلغ المفتوح"),
        "admin.member_profile": DefaultTemplate(
            "reports",
            "👤 ملف العضو: {member_name}\nTelegram ID: {telegram_id}\nالحالة: {member_status}\nالحضور: {attendance_count} من {eligible_meetings}\nالحضور أونلاين: {online_count}\nرصيد الغياب المحتسب (آخر 4): {count_a}\nرصيد الغياب دون اعتذار (آخر 4): {count_b}\nمستحق للمراجعة: {eligible}\nالغرامات: مفروض {imposed} €، مدفوع {paid} €، متبقٍ {unpaid} €\n\n📝 التفاصيل\n\n{details}\n\n⏸️ التجميدات\n{freezes}\n\n🚪 فترات العضوية\n{membership_periods}",
            (
                "member_name",
                "telegram_id",
                "member_status",
                "attendance_count",
                "eligible_meetings",
                "online_count",
                "count_a",
                "count_b",
                "eligible",
                "imposed",
                "paid",
                "unpaid",
                "details",
                "freezes",
                "membership_periods",
            ),
        ),
        "admin.button.meetings": DefaultTemplate("buttons", "📅 إدارة المجلس القادم"),
        "attendance.summary": DefaultTemplate(
            "attendance",
            "📊 آخر المجالس:\n{rows}\n\nرصيد الغياب المحتسب (آخر 4 مجالس): {count_a}\nرصيد الغياب دون اعتذار (آخر 4 مجالس): {count_b}",
            ("rows", "count_a", "count_b"),
        ),
        "attendance.row": DefaultTemplate(
            "attendance",
            "{status_icon} {meeting_text} | {attendance_label}\nمحتوى المجلس: {meeting_content}",
            ("status_icon", "meeting_text", "attendance_label", "meeting_content"),
        ),
        "fines.summary": DefaultTemplate(
            "fines",
            "💶 غراماتك:\n{rows}\n\nإجمالي الغرامات الواجب دفعها: {remaining} €",
            ("rows", "remaining"),
        ),
        "label.fine.paid": DefaultTemplate("labels", "✅ مدفوعة"),
        "label.fine.waived": DefaultTemplate("labels", "🟡 معفاة"),
        "label.fine.unpaid": DefaultTemplate("labels", "🔴 مفتوحة"),
        "admin.success": DefaultTemplate(
            "admin",
            "✅ تم تنفيذ الإجراء بنجاح.\n\n🛠️ الإجراء: {action}\n📌 التفاصيل: {details}",
            ("action", "details"),
        ),
        "admin.attendance.draft_saved": DefaultTemplate(
            "admin", "✅ {member_name}: {attendance_status}",
            ("member_name", "attendance_status"),
        ),
        "label.draft.present": DefaultTemplate("labels", "✅ حاضر"),
        "label.draft.absent": DefaultTemplate("labels", "❌ غائب"),
        "label.draft.late_unreported_arrived": DefaultTemplate(
            "labels", "🕐 وصل بعد المهلة"
        ),
        "admin.action.unfreeze": DefaultTemplate("admin", "▶️ فك التجميد مبكراً"),
        "admin.action.emergency_decision": DefaultTemplate("admin", "🚨 قرار طلب الطارئ"),
        "admin.action.withdrawal_decision": DefaultTemplate("admin", "↩️ قرار سحب الاعتذار"),
        "admin.action.meeting_field": DefaultTemplate(
            "admin", "✏️ تعديل {field_name}", ("field_name",)
        ),
        "admin.button.rename_member": DefaultTemplate("buttons", "✏️ تعديل الاسم"),
        "admin.prompt.rename_member": DefaultTemplate(
            "admin", "✏️ تعديل اسم العضو\n\nالاسم الحالي: {old_name}\nأرسل الاسم الجديد.",
            ("old_name",),
        ),
        "member.name_changed": DefaultTemplate(
            "notifications",
            "✏️ تم تعديل اسمك في البوت بواسطة الإدارة.\nالاسم السابق: {old_name}\nالاسم الجديد: {new_name}",
            ("old_name", "new_name"),
        ),
        "member.removed_notice": DefaultTemplate(
            "notifications", "🚪 تم إيقاف عضويتك في المجلس بواسطة الإدارة."
        ),
        "admin.freeze.member_picker": DefaultTemplate(
            "admin", "⏸️ اختر العضو الذي تريد تجميد عضويته:"
        ),
        "member.freeze_started": DefaultTemplate(
            "notifications",
            "⏸️ تم تجميد عضويتك بواسطة الإدارة.\nمن: {start_date}\nحتى نهاية: {end_date}\nلن تُطالب بحضور المجالس الواقعة ضمن هذه المدة، ولا تحتاج لتقديم اعتذار عنها.",
            ("start_date", "end_date"),
        ),
        "member.freeze_ended_by_admin": DefaultTemplate(
            "notifications", "▶️ تم إنهاء تجميد عضويتك مبكراً بواسطة الإدارة، وأصبحت عضويتك نشطة من جديد."
        ),
        "member.online_exemption_changed": DefaultTemplate(
            "notifications", "🌐 تم تعديل صلاحية رابط الحضور أونلاين الخاصة بك.\nالحالة الجديدة: {state}",
            ("state",),
        ),
        "label.notification.member_updated": DefaultTemplate("labels", "تحديث بيانات العضو"),
        "label.notification.attendance_finalized": DefaultTemplate(
            "labels", "تثبيت الحضور"
        ),
        "label.notification.attendance_updated": DefaultTemplate(
            "labels", "تصحيح الحضور"
        ),
        "attendance.finalized_notice": DefaultTemplate(
            "notifications",
            "🧾 تم إنهاء المجلس وتثبيت الحضور.\n📅 المجلس: {meeting_title}\n📌 حالتك المسجلة: {attendance_status}",
            ("meeting_title", "attendance_status"),
        ),
        "meeting.finalized_summary": DefaultTemplate(
            "admin",
            "✅ تم إنهاء المجلس وتثبيت الحضور بنجاح.\n\nالحاضرون: {present_count}\nالغائبون: {absent_count}\nالمعتذرون: {excused_count}\nالغرامات الجديدة: {fine_count}",
            ("present_count", "absent_count", "excused_count", "fine_count"),
        ),
        "attendance.corrected_notice": DefaultTemplate(
            "notifications",
            "🔄 تم تصحيح حالة حضورك بواسطة الإدارة.\n📅 المجلس: {meeting_title}\nالحالة السابقة: {old_status}\nالحالة الجديدة: {new_status}",
            ("meeting_title", "old_status", "new_status"),
        ),
        "membership_repair.preview": DefaultTemplate(
            "admin",
            "🛠️ تصحيح تاريخ العضوية\n\nالأعضاء الذين سيُصحح سجلهم: {member_count}\nفترات العضوية الزائدة التي ستُدمج: {extra_periods}\n\nسيتم إنشاء نسخة احتياطية تلقائياً قبل التنفيذ. هل تريد المتابعة؟",
            ("member_count", "extra_periods"),
        ),
        "membership_repair.none": DefaultTemplate(
            "admin", "✅ لا توجد فترات عضوية مكررة تحتاج إلى تصحيح."
        ),
        "membership_repair.done": DefaultTemplate(
            "admin",
            "✅ تم تصحيح تاريخ العضوية بنجاح.\nالأعضاء المصححون: {member_count}\nالنسخة الاحتياطية: {backup_name}",
            ("member_count", "backup_name"),
        ),
        "membership_repair.member_notice": DefaultTemplate(
            "notifications",
            "🛠️ تم تصحيح تاريخ عضويتك الإداري ليبدأ من تاريخ انضمامك الأول. لا يلزمك اتخاذ أي إجراء.",
        ),
    }
)
