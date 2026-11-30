from __future__ import annotations

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

UTC = UTC


def utc_now() -> datetime:
    return datetime.now(UTC)


def to_utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(UTC).isoformat()


def from_utc_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("stored datetime must include an offset")
    return parsed.astimezone(UTC)


def berlin_datetime(date_text: str, time_text: str, zone: ZoneInfo) -> datetime:
    parsed_date = datetime.strptime(date_text, "%d.%m.%Y").date()
    parsed_time = datetime.strptime(time_text, "%H:%M").time()
    result = datetime.combine(parsed_date, parsed_time, tzinfo=zone)
    # ZoneInfo silently accepts non-existent wall times. Round-trip validation rejects them.
    round_trip = result.astimezone(UTC).astimezone(zone)
    if (round_trip.date(), round_trip.time().replace(tzinfo=None)) != (
        parsed_date,
        parsed_time,
    ):
        raise ValueError("non-existent local time during the daylight-saving transition")
    return result


def berlin_end_exclusive(end_date: date, zone: ZoneInfo) -> datetime:
    """Return 00:00 after the inclusive freeze end date."""
    return datetime.combine(end_date.fromordinal(end_date.toordinal() + 1), time(), zone)
