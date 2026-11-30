PRAGMA foreign_keys = OFF;

ALTER TABLE admins ADD COLUMN can_attendance INTEGER NOT NULL DEFAULT 1 CHECK(can_attendance IN (0, 1));
ALTER TABLE admins ADD COLUMN can_finance INTEGER NOT NULL DEFAULT 0 CHECK(can_finance IN (0, 1));
UPDATE admins SET can_attendance=1, can_finance=1 WHERE role='super_admin';

ALTER TABLE meetings ADD COLUMN online_url TEXT;
ALTER TABLE excuses ADD COLUMN reason_text TEXT;

ALTER TABLE attendance RENAME TO attendance_before_extended_workflows;
CREATE TABLE attendance (
    meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE RESTRICT,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE RESTRICT,
    status TEXT NOT NULL CHECK(status IN (
        'present', 'excused_illness', 'excused_travel', 'excused_other',
        'absent_unexcused', 'late_reported_no_show', 'late_unreported_arrived',
        'frozen', 'admin_exception'
    )),
    physically_arrived INTEGER NOT NULL DEFAULT 0 CHECK(physically_arrived IN (0, 1)),
    attendance_mode TEXT NOT NULL DEFAULT 'in_person' CHECK(attendance_mode IN ('in_person', 'online')),
    absence_count_a INTEGER NOT NULL CHECK(absence_count_a IN (0, 1)),
    absence_count_b INTEGER NOT NULL CHECK(absence_count_b IN (0, 1)),
    finalized_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    PRIMARY KEY(meeting_id, member_id)
);
INSERT INTO attendance
    (meeting_id, member_id, status, physically_arrived, attendance_mode,
     absence_count_a, absence_count_b, finalized_at_utc, updated_at_utc)
SELECT meeting_id, member_id, status, physically_arrived, 'in_person',
       absence_count_a, absence_count_b, finalized_at_utc, updated_at_utc
FROM attendance_before_extended_workflows;
DROP TABLE attendance_before_extended_workflows;
CREATE INDEX idx_attendance_member ON attendance(member_id, meeting_id);

CREATE TABLE membership_periods (
    id INTEGER PRIMARY KEY,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE RESTRICT,
    starts_at_utc TEXT NOT NULL,
    ends_at_utc TEXT,
    source TEXT NOT NULL DEFAULT 'admin' CHECK(source IN ('admin', 'join_link', 'migration')),
    created_by_telegram_id INTEGER,
    join_link_id INTEGER
);
CREATE UNIQUE INDEX idx_membership_one_open
ON membership_periods(member_id) WHERE ends_at_utc IS NULL;
CREATE INDEX idx_membership_periods_member ON membership_periods(member_id, starts_at_utc);
INSERT INTO membership_periods(member_id, starts_at_utc, ends_at_utc, source, created_by_telegram_id)
SELECT id, added_at_utc, removed_at_utc, 'migration', created_by_telegram_id FROM members;

CREATE TABLE join_links (
    id INTEGER PRIMARY KEY,
    token TEXT NOT NULL UNIQUE,
    max_uses INTEGER CHECK(max_uses IS NULL OR max_uses > 0),
    use_count INTEGER NOT NULL DEFAULT 0 CHECK(use_count >= 0),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
    created_at_utc TEXT NOT NULL,
    created_by_telegram_id INTEGER NOT NULL,
    disabled_at_utc TEXT,
    disabled_by_telegram_id INTEGER
);
CREATE INDEX idx_join_links_active ON join_links(active, created_at_utc DESC);

CREATE TABLE join_link_usages (
    id INTEGER PRIMARY KEY,
    join_link_id INTEGER NOT NULL REFERENCES join_links(id) ON DELETE RESTRICT,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE RESTRICT,
    telegram_id INTEGER NOT NULL,
    used_at_utc TEXT NOT NULL
);

CREATE TABLE online_access_exemptions (
    member_id INTEGER PRIMARY KEY REFERENCES members(id) ON DELETE RESTRICT,
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
    created_at_utc TEXT NOT NULL,
    created_by_telegram_id INTEGER NOT NULL,
    removed_at_utc TEXT,
    removed_by_telegram_id INTEGER
);

CREATE TABLE online_attendance_requests (
    id INTEGER PRIMARY KEY,
    meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE RESTRICT,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE RESTRICT,
    month_key TEXT NOT NULL,
    requested_at_utc TEXT NOT NULL,
    delivered_url TEXT NOT NULL,
    exempt_from_limit INTEGER NOT NULL DEFAULT 0 CHECK(exempt_from_limit IN (0, 1)),
    UNIQUE(meeting_id, member_id)
);
CREATE INDEX idx_online_month_member ON online_attendance_requests(member_id, month_key);

INSERT OR IGNORE INTO settings(key, value, updated_at_utc)
VALUES
    ('late_excuse_fine_cents', '500', datetime('now')),
    ('unexcused_absence_fine_cents', '1000', datetime('now')),
    ('excuse_late_threshold_hours', '12', datetime('now')),
    ('online_monthly_limit', '1', datetime('now'));
UPDATE settings SET value='true' WHERE key='emergency_approval_required';

PRAGMA foreign_keys = ON;
