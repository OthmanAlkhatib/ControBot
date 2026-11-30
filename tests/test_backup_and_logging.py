from __future__ import annotations

import logging
import shutil
from pathlib import Path

import pytest

from controbot.backup import BackupService
from controbot.database import Database
from controbot.logging_config import configure_logging
from controbot.time_utils import to_utc_iso, utc_now


@pytest.mark.asyncio
async def test_consistent_sqlite_backup_roundtrip(db, service, tmp_path: Path):
    await service.add_member(100, 777, "نسخة")
    backup = BackupService(db)
    exported = await backup.export(tmp_path / "export.db")
    assert await backup.validate_restore(exported) == 8
    await service.add_member(100, 778, "سيختفي")
    await backup.restore(exported, tmp_path / "rescue.db")
    assert await db.fetchone("SELECT id FROM members WHERE telegram_id=777")
    assert not await db.fetchone("SELECT id FROM members WHERE telegram_id=778")


@pytest.mark.asyncio
async def test_latest_migrations_clean_withdrawals_and_make_supervisors_members(tmp_path: Path):
    migration_source = Path(__file__).resolve().parents[1] / "migrations"
    legacy_migrations = tmp_path / "legacy-migrations"
    legacy_migrations.mkdir()
    for source in migration_source.glob("*.sql"):
        if int(source.stem.split("_", 1)[0]) <= 5:
            shutil.copy2(source, legacy_migrations / source.name)

    path = tmp_path / "legacy.db"
    legacy = Database(path, legacy_migrations)
    await legacy.connect()
    await legacy.migrate()
    now = to_utc_iso(utc_now())
    await legacy.execute(
        """INSERT INTO members
           (id, telegram_id, display_name, status, added_at_utc, created_by_telegram_id)
           VALUES (1, 200, 'عضو', 'active', ?, 100)""",
        (now,),
    )
    await legacy.execute(
        """INSERT INTO meetings
           (id, title, starts_at_utc, timezone_name, status, lateness_enabled,
            lateness_grace_minutes, created_at_utc, updated_at_utc)
           VALUES (1, 'مجلس', ?, 'Europe/Berlin', 'open', 0, 10, ?, ?)""",
        (now, now, now),
    )
    await legacy.execute(
        """INSERT INTO excuses
           (id, meeting_id, member_id, excuse_type, submitted_at_utc, is_late,
            emergency_claimed, emergency_status, withdrawn_at_utc, reason_text)
           VALUES (1, 1, 1, 'other', ?, 0, 0, 'not_required', ?, 'سبب محذوف')""",
        (now, now),
    )
    await legacy.execute(
        "INSERT INTO withdrawal_requests(excuse_id, requested_at_utc, status) VALUES (1, ?, 'approved')",
        (now,),
    )
    await legacy.execute(
        """INSERT INTO audit_log
           (actor_telegram_id, action, entity_type, entity_id, before_json, created_at_utc)
           VALUES (200, 'excuse.withdraw', 'excuse', '1', '{"reason_text":"سبب محذوف"}', ?)""",
        (now,),
    )
    await legacy.execute(
        """INSERT INTO notifications
           (idempotency_key, recipient_telegram_id, notification_type, payload_json,
            status, attempts, available_at_utc, created_at_utc)
           VALUES ('excuse-submitted:1', 100, 'admin_action',
                   '{"text":"سبب محذوف"}', 'sent', 1, ?, ?)""",
        (now, now),
    )
    await legacy.execute(
        """INSERT INTO admins
           (telegram_id, display_name, role, active, added_at_utc, can_attendance, can_finance)
           VALUES (300, 'مشرف قديم', 'admin', 1, ?, 1, 0)""",
        (now,),
    )
    await legacy.close()

    upgraded = Database(path)
    await upgraded.connect()
    await upgraded.migrate()
    assert not await upgraded.fetchone("SELECT id FROM excuses WHERE id=1")
    assert not await upgraded.fetchone("SELECT id FROM withdrawal_requests")
    assert not await upgraded.fetchone("SELECT id FROM audit_log")
    assert not await upgraded.fetchone("SELECT id FROM notifications")
    version = await upgraded.fetchone("SELECT MAX(version) AS version FROM schema_migrations")
    supervisor = await upgraded.fetchone(
        "SELECT id, status FROM members WHERE telegram_id=300"
    )
    assert supervisor["status"] == "active"
    assert await upgraded.fetchone(
        "SELECT id FROM membership_periods WHERE member_id=? AND ends_at_utc IS NULL",
        (supervisor["id"],),
    )
    assert version["version"] == 8
    assert await upgraded.integrity_check()
    await upgraded.close()


def test_output_log_contains_warning_location_but_not_info(tmp_path: Path):
    path = tmp_path / "output.log"
    configure_logging(path, 100_000, 1)
    logger = logging.getLogger("test-output")
    logger.info("discard-me")
    logger.warning("keep-me")
    for handler in logging.getLogger().handlers:
        handler.flush()
    content = path.read_text(encoding="utf-8")
    assert "discard-me" not in content
    assert "keep-me" in content
    assert "test_backup_and_logging.py:" in content
