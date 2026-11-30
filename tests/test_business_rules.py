from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from conftest import SUPER_ADMIN_ID, insert_attendance, insert_meeting

from controbot.business import BusinessError, ConflictError, PermissionDenied
from controbot.enums import AttendanceStatus, DecisionStatus, ExcuseType
from controbot.time_utils import berlin_datetime, to_utc_iso, utc_now


async def add_member(service, telegram_id: int = 200, name: str = "أحمد") -> int:
    member_id = await service.add_member(SUPER_ADMIN_ID, telegram_id, name)
    # Most scenarios model an established member attending historical meetings.
    await service.db.execute(
        "UPDATE members SET added_at_utc=? WHERE id=?",
        (to_utc_iso(utc_now() - timedelta(days=365)), member_id),
    )
    await service.db.execute(
        "UPDATE membership_periods SET starts_at_utc=? WHERE member_id=?",
        (to_utc_iso(utc_now() - timedelta(days=365)), member_id),
    )
    return member_id


@pytest.mark.asyncio
async def test_required_defaults_match_owner_decisions(service):
    assert await service.get_bool_setting("emergency_approval_required") is True
    assert await service.get_bool_setting("lateness_enabled") is False
    assert await service.get_setting("lateness_grace_minutes") == "10"


@pytest.mark.asyncio
async def test_rule_a_three_of_last_four_and_no_auto_delete(service, db):
    member_id = await add_member(service)
    statuses = [
        ("absent_unexcused", 1, 1),
        ("present", 0, 0),
        ("absent_unexcused", 1, 1),
        ("absent_unexcused", 1, 1),
    ]
    for i, (status, a, b) in enumerate(statuses):
        mid = await insert_meeting(
            db, title=str(i), start=utc_now() - timedelta(days=8 - i), finalized=True
        )
        await insert_attendance(db, mid, member_id, status, a, b)
    result = await service.eligibility(member_id)
    assert (result.count_a, result.count_b, result.eligible_a, result.eligible_b) == (
        3,
        3,
        True,
        True,
    )
    member = await db.fetchone("SELECT status FROM members WHERE id=?", (member_id,))
    assert member["status"] == "active"


@pytest.mark.asyncio
async def test_frozen_meetings_stay_inside_window_without_looking_further_back(service, db):
    member_id = await add_member(service)
    values = [
        ("absent_unexcused", 1, 1),
        ("frozen", 0, 0),
        ("frozen", 0, 0),
        ("absent_unexcused", 1, 1),
    ]
    for i, value in enumerate(values):
        mid = await insert_meeting(
            db, title=str(i), start=utc_now() - timedelta(days=4 - i), finalized=True
        )
        await insert_attendance(db, mid, member_id, *value)
    result = await service.eligibility(member_id)
    assert (result.count_a, result.count_b) == (2, 2)
    assert len(result.meeting_ids) == 4


@pytest.mark.asyncio
async def test_illness_travel_other_and_unexcused_counters(service, db):
    member_id = await add_member(service)
    values = [
        ("excused_illness", 0, 0),
        ("excused_travel", 0, 0),
        ("excused_other", 1, 0),
        ("absent_unexcused", 1, 1),
    ]
    for i, value in enumerate(values):
        mid = await insert_meeting(
            db, title=str(i), start=utc_now() - timedelta(days=4 - i), finalized=True
        )
        await insert_attendance(db, mid, member_id, *value)
    result = await service.eligibility(member_id)
    assert (result.count_a, result.count_b) == (2, 1)


@pytest.mark.asyncio
async def test_fifth_meeting_moves_window_but_old_fine_survives(service, db):
    member_id = await add_member(service)
    ids = []
    for i in range(5):
        mid = await insert_meeting(
            db, title=str(i), start=utc_now() - timedelta(days=5 - i), finalized=True
        )
        ids.append(mid)
        await insert_attendance(
            db,
            mid,
            member_id,
            "absent_unexcused" if i == 0 else "present",
            int(i == 0),
            int(i == 0),
        )
    now = to_utc_iso(utc_now())
    await db.execute(
        "INSERT INTO fines(meeting_id, member_id, reason, amount_cents, status, created_at_utc, updated_at_utc) VALUES (?, ?, 'unexcused_absence', 1000, 'unpaid', ?, ?)",
        (ids[0], member_id, now, now),
    )
    result = await service.eligibility(member_id)
    assert result.count_a == 0
    assert await db.fetchone("SELECT id FROM fines WHERE meeting_id=?", (ids[0],))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "hours_before", "emergency", "expected_fine", "expected_a"),
    [
        (ExcuseType.ILLNESS, 13, False, 0, 0),
        (ExcuseType.ILLNESS, 2, False, 500, 0),
        (ExcuseType.OTHER, 2, True, 0, 1),
    ],
)
async def test_excuse_timing_fines_and_counter(
    service, db, future_start, kind, hours_before, emergency, expected_fine, expected_a
):
    member_id = await add_member(service)
    mid = await insert_meeting(db, title="المجلس", start=future_start)
    status = await service.submit_excuse(
        200, mid, kind, emergency, future_start - timedelta(hours=hours_before)
    )
    if status == DecisionStatus.PENDING:
        excuse = await db.fetchone(
            "SELECT id FROM excuses WHERE meeting_id=? AND member_id=?", (mid, member_id)
        )
        await service.decide_emergency(SUPER_ADMIN_ID, int(excuse["id"]), True)
        status = DecisionStatus.APPROVED
    assert status in {DecisionStatus.NOT_REQUIRED, DecisionStatus.APPROVED}
    await db.execute(
        "UPDATE meetings SET starts_at_utc=? WHERE id=?",
        (to_utc_iso(utc_now() - timedelta(hours=1)), mid),
    )
    await service.finalize_meeting(SUPER_ADMIN_ID, mid)
    fine = await db.fetchone("SELECT amount_cents FROM fines WHERE meeting_id=?", (mid,))
    assert (fine["amount_cents"] if fine else 0) == expected_fine
    attendance = await db.fetchone(
        """SELECT status, absence_count_a, absence_count_b FROM attendance
           WHERE meeting_id=? AND member_id=?""",
        (mid, member_id),
    )
    assert attendance["absence_count_a"] == expected_a
    assert attendance["absence_count_b"] == 0
    if kind == ExcuseType.OTHER and emergency:
        assert attendance["status"] == "excused_other"
        assert fine is None


@pytest.mark.asyncio
async def test_emergency_approval_pending_rejection_only_creates_five_euro_fine(
    service, db, future_start
):
    await add_member(service)
    await service.set_setting(SUPER_ADMIN_ID, "emergency_approval_required", "true")
    mid = await insert_meeting(db, title="طارئ", start=future_start)
    status = await service.submit_excuse(
        200, mid, ExcuseType.OTHER, True, future_start - timedelta(hours=1)
    )
    assert status == DecisionStatus.PENDING
    excuse = await db.fetchone("SELECT * FROM excuses WHERE meeting_id=?", (mid,))
    assert not await db.fetchone("SELECT id FROM fines WHERE meeting_id=?", (mid,))
    await service.decide_emergency(SUPER_ADMIN_ID, excuse["id"], False)
    fine = await db.fetchone("SELECT amount_cents, reason FROM fines WHERE meeting_id=?", (mid,))
    assert (fine["amount_cents"], fine["reason"]) == (500, "late_excuse")


@pytest.mark.asyncio
async def test_unexcused_absence_is_ten_euros_a_and_b(service, db):
    member_id = await add_member(service)
    mid = await insert_meeting(db, title="غياب", start=utc_now() - timedelta(hours=1))
    await service.set_attendance_draft(SUPER_ADMIN_ID, mid, member_id, "absent")
    await service.finalize_meeting(SUPER_ADMIN_ID, mid)
    attendance = await db.fetchone("SELECT * FROM attendance WHERE meeting_id=?", (mid,))
    fine = await db.fetchone("SELECT * FROM fines WHERE meeting_id=?", (mid,))
    assert (attendance["absence_count_a"], attendance["absence_count_b"]) == (1, 1)
    assert fine["amount_cents"] == 1000


@pytest.mark.asyncio
async def test_lateness_report_then_present_is_plain_present(service, db):
    member_id = await add_member(service)
    start = utc_now() - timedelta(minutes=5)
    mid = await insert_meeting(db, title="تأخر", start=start, lateness=True, grace=10)
    await service.report_lateness(200, mid, start + timedelta(minutes=5))
    await service.finalize_meeting(SUPER_ADMIN_ID, mid)
    row = await db.fetchone(
        "SELECT * FROM attendance WHERE meeting_id=? AND member_id=?", (mid, member_id)
    )
    assert (row["status"], row["absence_count_a"], row["absence_count_b"]) == ("present", 0, 0)


@pytest.mark.asyncio
async def test_lateness_report_no_show_counts_a_only_without_fine(service, db):
    member_id = await add_member(service)
    start = utc_now() - timedelta(minutes=20)
    mid = await insert_meeting(db, title="تأخر", start=start, lateness=True, grace=10)
    await service.report_lateness(200, mid, start + timedelta(minutes=5))
    await service.set_attendance_draft(SUPER_ADMIN_ID, mid, member_id, "absent")
    await service.finalize_meeting(SUPER_ADMIN_ID, mid)
    row = await db.fetchone("SELECT * FROM attendance WHERE meeting_id=?", (mid,))
    assert (row["status"], row["absence_count_a"], row["absence_count_b"]) == (
        "late_reported_no_show",
        1,
        0,
    )
    assert not await db.fetchone("SELECT id FROM fines WHERE meeting_id=?", (mid,))


@pytest.mark.asyncio
async def test_unreported_late_arrival_counts_a_only_without_fine(service, db):
    member_id = await add_member(service)
    mid = await insert_meeting(
        db, title="وصل متأخراً", start=utc_now() - timedelta(hours=1), lateness=True
    )
    await service.set_attendance_draft(SUPER_ADMIN_ID, mid, member_id, "late_unreported_arrived")
    await service.finalize_meeting(SUPER_ADMIN_ID, mid)
    row = await db.fetchone("SELECT * FROM attendance WHERE meeting_id=?", (mid,))
    assert (
        row["status"],
        row["physically_arrived"],
        row["absence_count_a"],
        row["absence_count_b"],
    ) == ("late_unreported_arrived", 1, 1, 0)
    assert not await db.fetchone("SELECT id FROM fines WHERE meeting_id=?", (mid,))


@pytest.mark.asyncio
async def test_active_excuse_has_priority_over_lateness_and_attendance_draft(
    service, db, future_start
):
    member_id = await add_member(service)
    mid = await insert_meeting(db, title="معتذر ثم حضر", start=future_start, lateness=True)
    await service.submit_excuse(
        200, mid, ExcuseType.TRAVEL, False, future_start - timedelta(days=1)
    )
    with pytest.raises(ConflictError):
        await service.report_lateness(200, mid, future_start - timedelta(minutes=5))
    await db.execute(
        "UPDATE meetings SET starts_at_utc=? WHERE id=?",
        (to_utc_iso(utc_now() - timedelta(hours=1)), mid),
    )
    await service.set_attendance_draft(SUPER_ADMIN_ID, mid, member_id, "late_unreported_arrived")
    await service.finalize_meeting(SUPER_ADMIN_ID, mid)
    row = await db.fetchone("SELECT status FROM attendance WHERE meeting_id=?", (mid,))
    assert row["status"] == "excused_travel"


@pytest.mark.asyncio
async def test_legacy_withdrawal_approval_deletes_excuse_then_marks_present(
    service, db, future_start
):
    member_id = await add_member(service)
    mid = await insert_meeting(db, title="قديم", start=future_start)
    await service.submit_excuse(
        200, mid, ExcuseType.ILLNESS, False, future_start - timedelta(days=1)
    )
    excuse = await db.fetchone("SELECT id FROM excuses WHERE meeting_id=?", (mid,))
    request_id = await service.request_withdrawal(200, excuse["id"])
    assert not (
        await db.fetchone("SELECT withdrawn_at_utc FROM excuses WHERE id=?", (excuse["id"],))
    )["withdrawn_at_utc"]
    conflict = await service.decide_withdrawal(SUPER_ADMIN_ID, request_id, True)
    assert conflict is False
    assert not await db.fetchone("SELECT id FROM excuses WHERE id=?", (excuse["id"],))
    assert not await db.fetchone("SELECT id FROM withdrawal_requests WHERE id=?", (request_id,))
    attendance = await db.fetchone(
        "SELECT status FROM attendance WHERE meeting_id=? AND member_id=?", (mid, member_id)
    )
    assert attendance["status"] == "present"


@pytest.mark.asyncio
async def test_inclusive_freeze_ends_at_next_berlin_midnight(service, db, berlin):
    member_id = await add_member(service)
    await service.freeze_member(SUPER_ADMIN_ID, member_id, date(2026, 12, 1), date(2026, 12, 20))
    sunday = datetime(2026, 12, 20, 23, 59, tzinfo=berlin)
    monday = datetime(2026, 12, 21, 0, 0, tzinfo=berlin)
    assert await service.is_frozen_at(member_id, sunday)
    assert not await service.is_frozen_at(member_id, monday)


@pytest.mark.asyncio
async def test_member_added_after_meeting_creation_is_expected(service, db, future_start):
    mid = await service.create_meeting(SUPER_ADMIN_ID, "قادم", future_start)
    member_id = await add_member(service)
    expected = await service.expected_members(mid)
    assert [row["id"] for row in expected] == [member_id]


@pytest.mark.asyncio
async def test_title_is_free_text_and_not_parsed_for_time(service, future_start):
    mid = await service.create_meeting(SUPER_ADMIN_ID, "مجلس الأحد 29.11.2026", future_start)
    meeting = await service.next_meeting()
    assert meeting["id"] == mid
    assert meeting["title"] == "مجلس الأحد 29.11.2026"


@pytest.mark.asyncio
async def test_past_unfinalized_meeting_is_not_next_meeting(service, db):
    await insert_meeting(db, title="مضى", start=utc_now() - timedelta(minutes=1))
    assert await service.next_meeting() is None


@pytest.mark.asyncio
async def test_meeting_update_keeps_excuse_and_reschedules(service, db, future_start):
    await add_member(service)
    mid = await service.create_meeting(SUPER_ADMIN_ID, "قادم", future_start)
    await service.submit_excuse(
        200, mid, ExcuseType.ILLNESS, False, future_start - timedelta(days=2)
    )
    new_start = future_start + timedelta(days=1)
    await service.update_meeting(SUPER_ADMIN_ID, mid, starts_at=new_start)
    assert await db.fetchone("SELECT id FROM excuses WHERE meeting_id=?", (mid,))
    jobs = await db.fetchall(
        "SELECT * FROM scheduled_jobs WHERE job_key LIKE ? AND status='pending'",
        (f"meeting:{mid}:%",),
    )
    assert len(jobs) == 1


@pytest.mark.asyncio
async def test_delete_upcoming_meeting_removes_dependents_and_cancels_jobs(
    service, db, future_start
):
    member_id = await add_member(service)
    online_member_id = await service.add_member(SUPER_ADMIN_ID, 201, "online member")
    meeting_id = await service.create_meeting(
        SUPER_ADMIN_ID, "قادم للحذف", future_start, "محتوى"
    )
    await service.update_meeting(
        SUPER_ADMIN_ID, meeting_id, online_url="https://example.com/meeting"
    )
    await service.submit_excuse(
        200, meeting_id, ExcuseType.ILLNESS, False, future_start - timedelta(days=2)
    )
    await service.request_online_link(201, meeting_id)
    now = to_utc_iso(utc_now())
    await db.execute(
        """INSERT INTO notifications
           (idempotency_key, recipient_telegram_id, notification_type, payload_json,
            status, available_at_utc, created_at_utc)
           VALUES (?, 200, 'meeting_announcement', '{}', 'pending', ?, ?)""",
        (f"meeting-created:{meeting_id}:member:{member_id}", now, now),
    )

    deleted = await service.delete_upcoming_meeting(SUPER_ADMIN_ID, meeting_id)

    assert deleted["title"] == "قادم للحذف"
    assert not await db.fetchone("SELECT id FROM meetings WHERE id=?", (meeting_id,))
    assert not await db.fetchone("SELECT id FROM excuses WHERE meeting_id=?", (meeting_id,))
    assert not await db.fetchone(
        "SELECT id FROM online_attendance_requests WHERE meeting_id=?", (meeting_id,)
    )
    assert not await db.fetchone(
        "SELECT id FROM notifications WHERE idempotency_key LIKE ?",
        (f"meeting-created:{meeting_id}:%",),
    )
    assert not await db.fetchone(
        "SELECT id FROM scheduled_jobs WHERE job_key LIKE ? AND status='pending'",
        (f"meeting:{meeting_id}:%",),
    )
    assert await db.fetchone(
        """SELECT id FROM audit_log WHERE action='meeting.delete'
           AND entity_id=?""",
        (str(meeting_id),),
    )
    assert online_member_id != member_id

    finalized_id = await insert_meeting(
        db, title="منتهٍ", start=utc_now() - timedelta(days=1), finalized=True
    )
    with pytest.raises(BusinessError):
        await service.delete_upcoming_meeting(SUPER_ADMIN_ID, finalized_id)


@pytest.mark.asyncio
async def test_finalize_requires_preview_semantics_and_is_idempotent(service, db):
    member_id = await add_member(service)
    mid = await insert_meeting(db, title="تثبيت", start=utc_now() - timedelta(hours=1))
    await service.set_attendance_draft(SUPER_ADMIN_ID, mid, member_id, "absent")
    preview = await service.preview_finalize(SUPER_ADMIN_ID, mid)
    assert preview.fines == 1
    assert not await db.fetchone("SELECT id FROM fines WHERE meeting_id=?", (mid,))
    first = await service.finalize_meeting(SUPER_ADMIN_ID, mid)
    second = await service.finalize_meeting(SUPER_ADMIN_ID, mid)
    assert first.fines == 1
    assert second.already_finalized
    count = await db.fetchone("SELECT COUNT(*) c FROM fines WHERE meeting_id=?", (mid,))
    assert count["c"] == 1


@pytest.mark.asyncio
async def test_paid_fine_is_not_silently_removed_by_withdrawal_correction(
    service, db, future_start
):
    await add_member(service)
    mid = await insert_meeting(db, title="مالي", start=future_start)
    await service.submit_excuse(
        200,
        mid,
        ExcuseType.OTHER,
        False,
        future_start - timedelta(hours=1),
        reason_text="ظرف خاص",
    )
    await db.execute(
        "UPDATE meetings SET starts_at_utc=? WHERE id=?",
        (to_utc_iso(utc_now() - timedelta(hours=1)), mid),
    )
    await service.finalize_meeting(SUPER_ADMIN_ID, mid)
    fine = await db.fetchone("SELECT id FROM fines WHERE meeting_id=?", (mid,))
    await service.record_payment(SUPER_ADMIN_ID, fine["id"])
    excuse = await db.fetchone("SELECT id FROM excuses WHERE meeting_id=?", (mid,))
    request_id = await service.request_withdrawal(200, excuse["id"])
    conflict = await service.decide_withdrawal(SUPER_ADMIN_ID, request_id, True)
    assert conflict is True
    assert not await db.fetchone("SELECT id FROM excuses WHERE id=?", (excuse["id"],))
    preserved = await db.fetchone("SELECT status FROM fines WHERE id=?", (fine["id"],))
    assert preserved["status"] == "paid"


@pytest.mark.asyncio
async def test_attendance_correction_keeps_paid_fine_and_reports_conflict(service, db):
    member_id = await add_member(service)
    mid = await insert_meeting(db, title="تصحيح", start=utc_now() - timedelta(hours=1))
    await service.set_attendance_draft(SUPER_ADMIN_ID, mid, member_id, "absent")
    await service.finalize_meeting(SUPER_ADMIN_ID, mid)
    fine = await db.fetchone("SELECT id FROM fines WHERE meeting_id=?", (mid,))
    await service.record_payment(SUPER_ADMIN_ID, fine["id"])
    conflict = await service.correct_attendance(
        SUPER_ADMIN_ID,
        mid,
        member_id,
        AttendanceStatus.PRESENT,
        "ثبت أنه حضر",
        physically_arrived=True,
    )
    assert conflict is True
    assert (await db.fetchone("SELECT status FROM fines WHERE id=?", (fine["id"],)))[
        "status"
    ] == "paid"
    assert (await db.fetchone("SELECT status FROM attendance WHERE meeting_id=?", (mid,)))[
        "status"
    ] == "present"


@pytest.mark.asyncio
async def test_attendance_correction_updates_excuse_fact_without_automatic_fine(service, db):
    member_id = await add_member(service)
    mid = await insert_meeting(db, title="سبب مصحح", start=utc_now() - timedelta(hours=1))
    await service.set_attendance_draft(SUPER_ADMIN_ID, mid, member_id, "absent")
    await service.finalize_meeting(SUPER_ADMIN_ID, mid)
    await service.correct_attendance(
        SUPER_ADMIN_ID,
        mid,
        member_id,
        AttendanceStatus.EXCUSED_TRAVEL,
        "ثبت أن السبب سفر",
    )
    excuse = await db.fetchone(
        "SELECT excuse_type, withdrawn_at_utc FROM excuses WHERE meeting_id=? AND member_id=?",
        (mid, member_id),
    )
    assert excuse["excuse_type"] == "travel"
    assert excuse["withdrawn_at_utc"] is None
    # Historical financial changes remain explicit and are never silently rewritten.
    assert await db.fetchone(
        "SELECT id FROM fines WHERE meeting_id=? AND member_id=?", (mid, member_id)
    )


@pytest.mark.asyncio
async def test_waiver_requires_reason_and_only_applies_to_unpaid(service, db):
    member_id = await add_member(service)
    mid = await insert_meeting(db, title="إعفاء", start=utc_now() - timedelta(hours=1))
    await service.set_attendance_draft(SUPER_ADMIN_ID, mid, member_id, "absent")
    await service.finalize_meeting(SUPER_ADMIN_ID, mid)
    fine = await db.fetchone("SELECT id FROM fines WHERE meeting_id=?", (mid,))
    with pytest.raises(BusinessError):
        await service.waive_fine(SUPER_ADMIN_ID, fine["id"], "")
    await service.waive_fine(SUPER_ADMIN_ID, fine["id"], "قرار استثنائي")
    row = await db.fetchone("SELECT status, waived_reason FROM fines WHERE id=?", (fine["id"],))
    assert (row["status"], row["waived_reason"]) == ("waived", "قرار استثنائي")


@pytest.mark.asyncio
async def test_paid_fine_settlement_is_explicit_full_record_not_silent_deletion(service, db):
    member_id = await add_member(service)
    mid = await insert_meeting(db, title="تسوية", start=utc_now() - timedelta(hours=1))
    await service.set_attendance_draft(SUPER_ADMIN_ID, mid, member_id, "absent")
    await service.finalize_meeting(SUPER_ADMIN_ID, mid)
    fine = await db.fetchone("SELECT id, amount_cents FROM fines WHERE meeting_id=?", (mid,))
    await service.record_payment(SUPER_ADMIN_ID, fine["id"])
    await service.record_paid_fine_settlement(
        SUPER_ADMIN_ID, fine["id"], "credit_recorded", "رصيد بقرار الأدمن"
    )
    settlement = await db.fetchone(
        "SELECT * FROM financial_settlements WHERE fine_id=?", (fine["id"],)
    )
    assert settlement["amount_cents"] == fine["amount_cents"]
    assert settlement["settlement_type"] == "credit_recorded"
    assert (await db.fetchone("SELECT status FROM fines WHERE id=?", (fine["id"],)))[
        "status"
    ] == "paid"
    with pytest.raises(ConflictError):
        await service.record_paid_fine_settlement(
            SUPER_ADMIN_ID, fine["id"], "refund_recorded", "قرار ثانٍ ممنوع"
        )


@pytest.mark.asyncio
async def test_ordinary_member_cannot_call_admin_service(service, future_start):
    await add_member(service)
    with pytest.raises(PermissionDenied):
        await service.create_meeting(200, "ممنوع", future_start)


def test_dst_nonexistent_berlin_time_is_rejected(berlin):
    with pytest.raises(ValueError):
        berlin_datetime("29.03.2026", "02:30", berlin)


def test_dst_winter_and_summer_offsets(berlin):
    winter = berlin_datetime("15.01.2026", "18:00", berlin)
    summer = berlin_datetime("15.07.2026", "18:00", berlin)
    assert winter.utcoffset() == timedelta(hours=1)
    assert summer.utcoffset() == timedelta(hours=2)
