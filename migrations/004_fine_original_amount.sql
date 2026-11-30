ALTER TABLE fines ADD COLUMN original_amount_cents INTEGER;
UPDATE fines SET original_amount_cents=amount_cents WHERE original_amount_cents IS NULL;
