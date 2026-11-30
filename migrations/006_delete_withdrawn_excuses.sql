-- A withdrawn excuse has no reporting value: retain only the resulting attendance state.
-- Remove legacy withdrawal workflow data and every persisted withdrawn excuse.

DELETE FROM notifications
WHERE idempotency_key IN (
    SELECT 'excuse-submitted:' || id FROM excuses WHERE withdrawn_at_utc IS NOT NULL
    UNION ALL
    SELECT 'emergency-request:' || id FROM excuses WHERE withdrawn_at_utc IS NOT NULL
);

DELETE FROM audit_log
WHERE action IN ('excuse.withdraw', 'withdrawal.decide')
   OR (
       entity_type = 'excuse'
       AND entity_id IN (
           SELECT CAST(id AS TEXT) FROM excuses WHERE withdrawn_at_utc IS NOT NULL
       )
   );

DELETE FROM withdrawal_requests;
DELETE FROM excuses WHERE withdrawn_at_utc IS NOT NULL;
