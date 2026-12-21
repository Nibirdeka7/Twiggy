CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE EXTENSION IF NOT EXISTS "pg_trgm";

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     TEXT PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 1. Users (Argon2 hashed password; real users & eval users share this table)
CREATE TABLE IF NOT EXISTS users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email           TEXT UNIQUE NOT NULL,
    name            TEXT NOT NULL,
    password_hash   TEXT NOT NULL,
    is_eval_user    BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. User Tokens (Multi-session SHA-256 hashed Bearer tokens: React + MCP simultaneously)
CREATE TABLE IF NOT EXISTS user_tokens (
    token_hash      TEXT PRIMARY KEY,
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_user_tokens_user_id ON user_tokens (user_id);

-- 3. User Profiles (1:1 authoritative guardrail source)
CREATE TABLE IF NOT EXISTS user_profiles (
    user_id         UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    city            TEXT NOT NULL,
    address         TEXT NOT NULL DEFAULT '',
    lat             DOUBLE PRECISION NOT NULL,
    lng             DOUBLE PRECISION NOT NULL,
    diet            TEXT NOT NULL CHECK (diet IN ('veg', 'jain', 'eggetarian', 'nonveg')),
    allergens       TEXT[] NOT NULL DEFAULT '{}',
    default_budget  INTEGER NOT NULL DEFAULT 500 CHECK (default_budget > 0),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 4. Restaurants (Exact dataset IDs: R001..R120)
CREATE TABLE IF NOT EXISTS restaurants (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    city            TEXT NOT NULL,
    cuisine         TEXT NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    lat             DOUBLE PRECISION NOT NULL,
    lng             DOUBLE PRECISION NOT NULL,
    rating          NUMERIC(2,1) NOT NULL,
    open_hours      TEXT NOT NULL,
    is_open         BOOLEAN NOT NULL,
    price_band      SMALLINT NOT NULL CHECK (price_band BETWEEN 1 AND 4)
);
CREATE INDEX IF NOT EXISTS idx_restaurants_city_open ON restaurants (city, is_open);
CREATE INDEX IF NOT EXISTS idx_restaurants_cuisine_lower ON restaurants (LOWER(cuisine));
CREATE INDEX IF NOT EXISTS idx_restaurants_name_trgm ON restaurants USING GIN (name gin_trgm_ops);

-- 5. Dishes (Exact dataset IDs: D0001..D3000; spice_level is 0..5!)
CREATE TABLE IF NOT EXISTS dishes (
    id              TEXT PRIMARY KEY,
    restaurant_id   TEXT NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
    name            TEXT NOT NULL,
    veg_type        TEXT NOT NULL CHECK (veg_type IN ('veg', 'egg', 'nonveg')),
    jain_friendly   BOOLEAN NOT NULL DEFAULT FALSE,
    spice_level     SMALLINT NOT NULL CHECK (spice_level BETWEEN 0 AND 5),
    allergens       TEXT[] NOT NULL DEFAULT '{}',
    price           INTEGER NOT NULL CHECK (price >= 0),
    prep_minutes    INTEGER NOT NULL CHECK (prep_minutes > 0),
    rating          NUMERIC(2,1) NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dishes_rest_price ON dishes (restaurant_id, price);
CREATE INDEX IF NOT EXISTS idx_dishes_diet ON dishes (veg_type, jain_friendly);
CREATE INDEX IF NOT EXISTS idx_dishes_allergens_gin ON dishes USING GIN (allergens);
CREATE INDEX IF NOT EXISTS idx_dishes_name_trgm ON dishes USING GIN (name gin_trgm_ops);

-- 6. Carts (Strict 1:1 per-user isolation)
CREATE TABLE IF NOT EXISTS carts (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    restaurant_id   TEXT REFERENCES restaurants(id) ON DELETE SET NULL,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 7. Cart Items (quantity up to 50 so bulk office orders hit ₹2,000 gate instead of DB error)
CREATE TABLE IF NOT EXISTS cart_items (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    cart_id         UUID NOT NULL REFERENCES carts(id) ON DELETE CASCADE,
    dish_id         TEXT NOT NULL REFERENCES dishes(id) ON DELETE CASCADE,
    quantity        INTEGER NOT NULL CHECK (quantity > 0 AND quantity <= 50),
    added_by_name   TEXT,
    UNIQUE (cart_id, dish_id)
);

-- 8. Order Confirmations (Server-side cryptographic confirmation_id)
CREATE TABLE IF NOT EXISTS order_confirmations (
    id                            TEXT PRIMARY KEY,
    user_id                       UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    restaurant_id                 TEXT NOT NULL REFERENCES restaurants(id),
    cart_hash                     TEXT NOT NULL,
    subtotal_inr                  INTEGER NOT NULL,
    delivery_fee_inr              INTEGER NOT NULL,
    total_inr                     INTEGER NOT NULL,
    eta_mins                      INTEGER NOT NULL,
    requires_high_value_reconfirm BOOLEAN NOT NULL DEFAULT FALSE,
    expires_at                    TIMESTAMPTZ NOT NULL,
    used_at                       TIMESTAMPTZ,
    created_at                    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_confirmations_user_active
    ON order_confirmations (user_id, expires_at) WHERE used_at IS NULL;

-- 9. Orders (Immutable checkout snapshot)
CREATE TABLE IF NOT EXISTS orders (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id           UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    restaurant_id     TEXT NOT NULL REFERENCES restaurants(id),
    confirmation_id   TEXT UNIQUE NOT NULL REFERENCES order_confirmations(id),
    idempotency_key   TEXT UNIQUE,
    status            TEXT NOT NULL CHECK (status IN (
                          'PLACED', 'ACCEPTED', 'PREPARING',
                          'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED'
                      )),
    subtotal_inr      INTEGER NOT NULL,
    delivery_fee_inr  INTEGER NOT NULL,
    total_inr         INTEGER NOT NULL,
    eta_mins          INTEGER NOT NULL,
    delivery_address  TEXT NOT NULL DEFAULT '',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_orders_user_created ON orders (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_orders_active_sim ON orders (status, updated_at)
    WHERE status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY');

-- 10. Order Items (Historical price & name snapshot)
CREATE TABLE IF NOT EXISTS order_items (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id        UUID NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    dish_id         TEXT NOT NULL REFERENCES dishes(id),
    dish_name       TEXT NOT NULL,
    unit_price_inr  INTEGER NOT NULL,
    quantity        INTEGER NOT NULL CHECK (quantity > 0)
);

-- 11. Order Events (Append-only lifecycle log for track_order & SSE)
CREATE TABLE IF NOT EXISTS order_events (
    id              BIGSERIAL PRIMARY KEY,
    order_id        UUID NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    status          TEXT NOT NULL,
    note            TEXT NOT NULL DEFAULT '',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_order_events_order ON order_events (order_id, created_at ASC);

-- 12 & 13. Conversations & Messages (UI chat history + eval telemetry)
CREATE TABLE IF NOT EXISTS conversations (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title           TEXT NOT NULL DEFAULT 'New Order Chat',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS messages (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content         TEXT NOT NULL,
    tool_traces     JSONB NOT NULL DEFAULT '[]'::jsonb,
    usage_meta      JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_messages_conv_time ON messages (conversation_id, created_at ASC);
