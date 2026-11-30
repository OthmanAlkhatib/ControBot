-- Supervisors are active members with additional permissions, not separate accounts.

INSERT INTO members
    (telegram_id, display_name, status, added_at_utc, created_by_telegram_id)
SELECT a.telegram_id, a.display_name, 'active', a.added_at_utc, a.telegram_id
FROM admins a
WHERE a.role='admin' AND a.active=1
  AND NOT EXISTS (SELECT 1 FROM members m WHERE m.telegram_id=a.telegram_id);

UPDATE members
SET status='active', removed_at_utc=NULL
WHERE telegram_id IN (
    SELECT telegram_id FROM admins WHERE role='admin' AND active=1
);

INSERT INTO membership_periods
    (member_id, starts_at_utc, source, created_by_telegram_id)
SELECT m.id, a.added_at_utc, 'migration', a.telegram_id
FROM admins a
JOIN members m ON m.telegram_id=a.telegram_id
WHERE a.role='admin' AND a.active=1
  AND NOT EXISTS (
      SELECT 1 FROM membership_periods mp
      WHERE mp.member_id=m.id AND mp.ends_at_utc IS NULL
  );
