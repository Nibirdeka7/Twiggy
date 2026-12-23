CREATE TABLE IF NOT EXISTS group_sessions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code            TEXT UNIQUE NOT NULL,
    host_user_id    UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    cart_id         UUID NOT NULL REFERENCES carts(id) ON DELETE CASCADE,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    expires_at      TIMESTAMPTZ NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_group_sessions_host_active
    ON group_sessions (host_user_id, is_active, expires_at);

CREATE TABLE IF NOT EXISTS group_participants (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id      UUID NOT NULL REFERENCES group_sessions(id) ON DELETE CASCADE,
    display_name    TEXT NOT NULL,
    diet            TEXT NOT NULL CHECK (diet IN ('veg', 'jain', 'eggetarian', 'nonveg')),
    allergens       TEXT[] NOT NULL DEFAULT '{}',
    joined_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_group_participants_unique_name
    ON group_participants (session_id, LOWER(display_name));

ALTER TABLE cart_items ADD COLUMN IF NOT EXISTS added_by_name TEXT;
