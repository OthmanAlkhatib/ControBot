PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS members (
    id INTEGER PRIMARY KEY,
    telegram_id INTEGER NOT NULL UNIQUE,
    display_name TEXT NOT NULL CHECK(length(trim(display_name)) > 0),
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'removed')),
    added_at_utc TEXT NOT NULL,
    removed_at_utc TEXT,
    delivery_blocked INTEGER NOT NULL DEFAULT 0 CHECK(delivery_blocked IN (0, 1)),
    last_delivery_error TEXT,
    created_by_telegram_id INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_members_status ON members(status);

CREATE TABLE IF NOT EXISTS admins (
    telegram_id INTEGER PRIMARY KEY,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('super_admin', 'admin')),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
    added_at_utc TEXT NOT NULL,
    removed_at_utc TEXT
);

CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL CHECK(length(trim(title)) > 0),
    starts_at_utc TEXT NOT NULL,
    timezone_name TEXT NOT NULL DEFAULT 'Europe/Berlin',
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'finalized')),
    lateness_enabled INTEGER NOT NULL CHECK(lateness_enabled IN (0, 1)),
    lateness_grace_minutes INTEGER NOT NULL CHECK(lateness_grace_minutes >= 0),
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    finalized_at_utc TEXT,
    finalized_by_telegram_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_meetings_start ON meetings(starts_at_utc DESC);

CREATE TABLE IF NOT EXISTS excuses (
    id INTEGER PRIMARY KEY,
    meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE RESTRICT,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE RESTRICT,
    excuse_type TEXT NOT NULL CHECK(excuse_type IN ('illness', 'travel', 'other')),
    submitted_at_utc TEXT NOT NULL,
    is_late INTEGER NOT NULL CHECK(is_late IN (0, 1)),
    emergency_claimed INTEGER NOT NULL DEFAULT 0 CHECK(emergency_claimed IN (0, 1)),
    emergency_status TEXT NOT NULL CHECK(emergency_status IN ('not_required', 'pending', 'approved', 'rejected')),
    decided_at_utc TEXT,
    decided_by_telegram_id INTEGER,
    withdrawn_at_utc TEXT,
    UNIQUE(meeting_id, member_id)
);
CREATE INDEX IF NOT EXISTS idx_excuses_pending ON excuses(emergency_status) WHERE emergency_status = 'pending';

CREATE TABLE IF NOT EXISTS withdrawal_requests (
    id INTEGER PRIMARY KEY,
    excuse_id INTEGER NOT NULL REFERENCES excuses(id) ON DELETE RESTRICT,
    requested_at_utc TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'approved', 'rejected')),
    decided_at_utc TEXT,
    decided_by_telegram_id INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_pending_withdrawal
ON withdrawal_requests(excuse_id) WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS lateness_reports (
    id INTEGER PRIMARY KEY,
    meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE RESTRICT,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE RESTRICT,
    reported_at_utc TEXT NOT NULL,
    deadline_at_utc TEXT NOT NULL,
    UNIQUE(meeting_id, member_id)
);

CREATE TABLE IF NOT EXISTS attendance_drafts (
    meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE RESTRICT,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE RESTRICT,
    draft_status TEXT NOT NULL CHECK(draft_status IN ('absent', 'late_unreported_arrived', 'present')),
    marked_by_telegram_id INTEGER NOT NULL,
    updated_at_utc TEXT NOT NULL,
    PRIMARY KEY(meeting_id, member_id)
);

CREATE TABLE IF NOT EXISTS attendance (
    meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE RESTRICT,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE RESTRICT,
    status TEXT NOT NULL CHECK(status IN (
        'present', 'excused_illness', 'excused_travel', 'excused_other',
        'absent_unexcused', 'late_reported_no_show', 'late_unreported_arrived', 'frozen'
    )),
    physically_arrived INTEGER NOT NULL DEFAULT 0 CHECK(physically_arrived IN (0, 1)),
    absence_count_a INTEGER NOT NULL CHECK(absence_count_a IN (0, 1)),
    absence_count_b INTEGER NOT NULL CHECK(absence_count_b IN (0, 1)),
    finalized_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    PRIMARY KEY(meeting_id, member_id)
);
CREATE INDEX IF NOT EXISTS idx_attendance_member ON attendance(member_id, meeting_id);

CREATE TABLE IF NOT EXISTS freeze_periods (
    id INTEGER PRIMARY KEY,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE RESTRICT,
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    ended_early_at_utc TEXT,
    created_at_utc TEXT NOT NULL,
    created_by_telegram_id INTEGER NOT NULL,
    CHECK(starts_on <= ends_on)
);
CREATE INDEX IF NOT EXISTS idx_freeze_member_dates ON freeze_periods(member_id, starts_on, ends_on);

CREATE TABLE IF NOT EXISTS fines (
    id INTEGER PRIMARY KEY,
    meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE RESTRICT,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE RESTRICT,
    reason TEXT NOT NULL CHECK(reason IN ('late_excuse', 'unexcused_absence')),
    amount_cents INTEGER NOT NULL CHECK(amount_cents >= 0),
    status TEXT NOT NULL DEFAULT 'unpaid' CHECK(status IN ('unpaid', 'paid', 'waived')),
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    waived_reason TEXT,
    UNIQUE(meeting_id, member_id, reason)
);
CREATE INDEX IF NOT EXISTS idx_fines_member_status ON fines(member_id, status);

CREATE TABLE IF NOT EXISTS fine_payments (
    id INTEGER PRIMARY KEY,
    fine_id INTEGER NOT NULL UNIQUE REFERENCES fines(id) ON DELETE RESTRICT,
    amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
    paid_at_utc TEXT NOT NULL,
    recorded_by_telegram_id INTEGER NOT NULL,
    note TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    updated_by_telegram_id INTEGER
);

CREATE TABLE IF NOT EXISTS text_templates (
    key TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    value TEXT NOT NULL,
    default_value TEXT NOT NULL,
    allowed_variables_json TEXT NOT NULL DEFAULT '[]',
    updated_at_utc TEXT NOT NULL,
    updated_by_telegram_id INTEGER
);

CREATE TABLE IF NOT EXISTS text_template_history (
    id INTEGER PRIMARY KEY,
    template_key TEXT NOT NULL REFERENCES text_templates(key) ON DELETE RESTRICT,
    old_value TEXT NOT NULL,
    new_value TEXT NOT NULL,
    changed_at_utc TEXT NOT NULL,
    changed_by_telegram_id INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    recipient_telegram_id INTEGER NOT NULL,
    notification_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'sending', 'sent', 'failed_permanent')),
    attempts INTEGER NOT NULL DEFAULT 0,
    available_at_utc TEXT NOT NULL,
    sent_at_utc TEXT,
    last_error TEXT,
    created_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notifications_due ON notifications(status, available_at_utc);

CREATE TABLE IF NOT EXISTS delivery_attempts (
    id INTEGER PRIMARY KEY,
    notification_id INTEGER NOT NULL REFERENCES notifications(id) ON DELETE CASCADE,
    attempted_at_utc TEXT NOT NULL,
    success INTEGER NOT NULL CHECK(success IN (0, 1)),
    permanent_failure INTEGER NOT NULL DEFAULT 0 CHECK(permanent_failure IN (0, 1)),
    error_text TEXT
);

CREATE TABLE IF NOT EXISTS scheduled_jobs (
    id INTEGER PRIMARY KEY,
    job_key TEXT NOT NULL UNIQUE,
    job_type TEXT NOT NULL,
    run_at_utc TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'running', 'completed', 'cancelled', 'failed')),
    completed_at_utc TEXT,
    last_error TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_due ON scheduled_jobs(status, run_at_utc);

CREATE TABLE IF NOT EXISTS eligibility_alerts (
    id INTEGER PRIMARY KEY,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE RESTRICT,
    window_fingerprint TEXT NOT NULL,
    rule_name TEXT NOT NULL CHECK(rule_name IN ('A', 'B')),
    count_value INTEGER NOT NULL,
    sent_at_utc TEXT NOT NULL,
    UNIQUE(member_id, window_fingerprint, rule_name, count_value)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY,
    actor_telegram_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT,
    before_json TEXT,
    after_json TEXT,
    reason TEXT,
    created_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at_utc DESC);

CREATE TABLE IF NOT EXISTS user_states (
    telegram_id INTEGER PRIMARY KEY,
    state TEXT NOT NULL,
    data_json TEXT NOT NULL DEFAULT '{}',
    updated_at_utc TEXT NOT NULL
);

