PRAGMA foreign_keys = OFF;

CREATE TABLE excuses_allowing_repeats (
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
    reason_text TEXT
);

INSERT INTO excuses_allowing_repeats
    (id, meeting_id, member_id, excuse_type, submitted_at_utc, is_late,
     emergency_claimed, emergency_status, decided_at_utc,
     decided_by_telegram_id, withdrawn_at_utc, reason_text)
SELECT id, meeting_id, member_id, excuse_type, submitted_at_utc, is_late,
       emergency_claimed, emergency_status, decided_at_utc,
       decided_by_telegram_id, withdrawn_at_utc, reason_text
FROM excuses;

DROP TABLE excuses;
ALTER TABLE excuses_allowing_repeats RENAME TO excuses;

CREATE INDEX idx_excuses_pending
ON excuses(emergency_status) WHERE emergency_status = 'pending';

CREATE UNIQUE INDEX idx_one_active_excuse
ON excuses(meeting_id, member_id) WHERE withdrawn_at_utc IS NULL;

PRAGMA foreign_keys = ON;
