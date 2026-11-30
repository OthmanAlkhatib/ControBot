CREATE TABLE IF NOT EXISTS financial_settlements (
    id INTEGER PRIMARY KEY,
    fine_id INTEGER NOT NULL UNIQUE REFERENCES fines(id) ON DELETE RESTRICT,
    settlement_type TEXT NOT NULL CHECK(settlement_type IN ('refund_recorded', 'credit_recorded')),
    amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
    reason TEXT NOT NULL CHECK(length(trim(reason)) > 0),
    created_at_utc TEXT NOT NULL,
    created_by_telegram_id INTEGER NOT NULL
);

