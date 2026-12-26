-- Persist resolved delivery address on order confirmations and compact LangGraph state on conversations.
ALTER TABLE order_confirmations
    ADD COLUMN IF NOT EXISTS delivery_address TEXT NOT NULL DEFAULT '';

ALTER TABLE conversations
    ADD COLUMN IF NOT EXISTS agent_state JSONB NOT NULL DEFAULT '{}'::jsonb;
