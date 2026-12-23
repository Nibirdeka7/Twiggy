ALTER TABLE group_sessions
    ADD COLUMN IF NOT EXISTS placed_order_id UUID REFERENCES orders(id) ON DELETE SET NULL;

ALTER TABLE order_items
    ADD COLUMN IF NOT EXISTS added_by_name TEXT;
