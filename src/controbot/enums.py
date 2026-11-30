from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    SUPER_ADMIN = "super_admin"
    ADMIN = "admin"
    MEMBER = "member"


class MemberStatus(StrEnum):
    ACTIVE = "active"
    REMOVED = "removed"


class MeetingStatus(StrEnum):
    OPEN = "open"
    FINALIZED = "finalized"


class AttendanceStatus(StrEnum):
    PRESENT = "present"
    EXCUSED_ILLNESS = "excused_illness"
    EXCUSED_TRAVEL = "excused_travel"
    EXCUSED_OTHER = "excused_other"
    ABSENT_UNEXCUSED = "absent_unexcused"
    LATE_REPORTED_NO_SHOW = "late_reported_no_show"
    LATE_UNREPORTED_ARRIVED = "late_unreported_arrived"
    FROZEN = "frozen"
    ADMIN_EXCEPTION = "admin_exception"


class ExcuseType(StrEnum):
    ILLNESS = "illness"
    TRAVEL = "travel"
    OTHER = "other"


class DecisionStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class FineReason(StrEnum):
    LATE_EXCUSE = "late_excuse"
    UNEXCUSED_ABSENCE = "unexcused_absence"


class FineStatus(StrEnum):
    UNPAID = "unpaid"
    PAID = "paid"
    WAIVED = "waived"
