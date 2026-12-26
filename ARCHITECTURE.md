# Twiggy Genie : Technical Architecture

This document describes the system topology, module boundaries, database schema, LangGraph agent execution flow, checkout transaction protocol, order lifecycle state machine, guardrail enforcement matrix, group-order architecture, and deployment configuration. All paths, tables, symbols, and error codes correspond directly to the repository source code.

---

## 1. System Overview

Twiggy Genie runs two deployable applications:

1. **Frontend (`frontend/`):** React + TypeScript + Vite single-page application deployed on Vercel (`https://twiggy-nibir.vercel.app`).
2. **Backend (`backend/`):** Python 3.12+ FastAPI modular monolith deployed on Render (`https://twiggy-g27g.onrender.com`). It mounts the official Python MCP SDK server (`MCPServer`, stateless Streamable HTTP) at `/mcp`, runs the LangGraph agent (`backend/app/agent/`), and hosts an event-driven background order simulator (`backend/app/workers/order_simulator.py`).

```mermaid
flowchart LR
    subgraph Clients["Clients"]
        SPA["React / Vite SPA (Vercel)<br/>/login, /app"]
        Guest["Group Guest Browser<br/>/group/:code (no login)"]
        ExtMCP["External MCP Clients<br/>(Claude.ai, MCP Inspector)"]
    end

    subgraph Render["FastAPI + FastMCP Backend (Render, 512 MB RAM)"]
        REST["REST API Routers<br/>/api/*, /ping, /health"]
        MCP["MCPServer (/mcp)<br/>Stateless Streamable HTTP<br/>8 Tools + MCPAuthMiddleware"]
        Agent["LangGraph Genie Agent<br/>(calls loopback POST /mcp)"]
        Services["Shared Services & Guardrails<br/>Cart, Confirmation, Order,<br/>Restaurant, Group, Auth, Weather"]
        Repos["Repositories<br/>Raw Parameterized SQL (psycopg3)"]
        Sim["Order Simulator Worker<br/>+ In-Memory EventBus"]
    end

    subgraph External["External Dependencies"]
        Neon["Neon PostgreSQL<br/>PgBouncer Pooled (prepare_threshold=None)<br/>pgcrypto + pg_trgm"]
        Bedrock["AWS Bedrock<br/>ChatBedrockConverse"]
        Meteo["Open-Meteo API<br/>(30-min city cache)"]
    end

    SPA -->|"REST + Fetch SSE (/api/chat, /api/orders/:id/events)"| REST
    Guest -->|"Public Group REST (/api/group-sessions/:code/*)"| REST
    ExtMCP -->|"JSON-RPC 2.0 + Bearer Token"| MCP

    REST --> Services
    REST --> Agent
    Agent -->|"Loopback HTTP JSON-RPC 2.0<br/>with user Bearer token"| MCP
    Agent -->|"Streaming Converse API"| Bedrock
    MCP --> Services
    Services --> Repos
    Services -->|"Current weather lookup"| Meteo
    Repos --> Neon
    Sim -->|"15s step transitions"| Repos
    Sim -->|"Pub/Sub SSE updates"| REST
```

---

## 2. Backend Module Structure

The backend enforces a one-way dependency DAG with zero ORM dependencies:

```text
api/routers/  &  mcp/   -->   services/   -->   guardrails/  &  repositories/   -->   db/  &  schemas/
agent/                  -->   schemas/    &   agent/client/mcp_client.py         -->   POST /mcp
```


| Layer           | Directory / File                                                                               | Responsibility                                                                                                                                                                                                                                                                                            |
| --------------- | ---------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Entrypoint      | [`backend/app/main.py`](backend/app/main.py)                                                   | Configures CORS, exception handlers, lifespan (`open_pool()`, order simulator task, `mcp.session_manager.run()`), registers REST routers first, and mounts the FastMCP ASGI app last at `"/"` so FastMCP's internal `/mcp` route resolves directly at `/mcp`.                                             |
| REST Transport  | [`backend/app/api/routers/`](backend/app/api/routers/)                                         | Thin adapters: parse Pydantic inputs, enforce Bearer authentication via[`deps.py`](backend/app/api/deps.py), call services or the agent runner, and return typed JSON or `StreamingResponse` SSE payloads. No SQL or business rules live here.                                                            |
| MCP Transport   | [`backend/app/mcp/server.py`](backend/app/mcp/server.py), [`auth.py`](backend/app/mcp/auth.py) | Exposes the 8 commerce tools using`MCPServer` (`mcp.server.mcpserver`) with `stateless_http=True, json_response=True` and `TransportSecuritySettings`. `MCPAuthMiddleware` validates `Authorization: Bearer <token>` and binds `UserContext` to a `ContextVar`; no tool accepts `user_id` as an argument. |
| Shared Services | [`backend/app/services/`](backend/app/services/)                                               | Single source of truth shared by both REST and MCP:`auth_service.py` (with 300s token cache, max 256 entries), `restaurant_service.py`, `cart_service.py`, `confirmation_service.py`, `order_service.py`, `group_service.py`, `eta_service.py`, `weather_service.py`, and `event_bus.py`.                 |
| Pure Guardrails | [`backend/app/guardrails/`](backend/app/guardrails/)                                           | Pure deterministic Python (zero DB, network, or LLM calls):`diet.py`, `allergens.py`, `availability.py`, `injection.py`, and the `engine.py` facade.                                                                                                                                                      |
| Repositories    | [`backend/app/repositories/`](backend/app/repositories/)                                       | Raw parameterized SQL (`%s`) via `psycopg3` (`row_factory=dict_row`). Zero ORM.                                                                                                                                                                                                                           |
| DB Pool         | [`backend/app/db/pool.py`](backend/app/db/pool.py)                                             | `AsyncConnectionPool(min_size=1, max_size=4, timeout=25.0, max_idle=120.0, max_lifetime=300.0)` with `prepare_threshold=None` (required for Neon PgBouncer transaction pooling), TCP keepalives, and a 6-second bounded connection check.                                                                 |
| Agent           | [`backend/app/agent/`](backend/app/agent/)                                                     | Split into`prompts/` (`system.py`, `policies.py`, `examples.py`, `builder.py`), `nodes/` (one file per node plus `routing.py`), `client/mcp_client.py` (reusable `httpx` JSON-RPC 2.0 client), `utils/thinking_filter.py`, `llm.py`, `state.py`, `graph.py`, and `runner.py`.                             |
| Worker          | [`backend/app/workers/order_simulator.py`](backend/app/workers/order_simulator.py)             | Event-driven async loop advancing active orders every 15 seconds (3-second active poll interval) and sleeping on`event_bus.wait_for_simulator_wake()` when no orders are active.                                                                                                                          |

---

## 3. Database Schema (Neon PostgreSQL)

Migrations in [`backend/migrations/`](backend/migrations/) (`001_init.sql` through `004_confirmation_address.sql`) require `pgcrypto` and `pg_trgm`. Restaurant and dish IDs remain `TEXT PRIMARY KEY` to preserve exact dataset identifiers (`R001`–`R120`, `D0001`–`D3000`). `dishes.spice_level` uses `CHECK (spice_level BETWEEN 0 AND 5)` because 430 dataset dishes have `spice_level = 0`.

```mermaid
erDiagram
    users ||--|| user_profiles : "has profile"
    users ||--o{ user_tokens : "authenticates via"
    users ||--|| carts : "owns isolated cart"
    users ||--o{ order_confirmations : "mints"
    users ||--o{ orders : "places"
    users ||--o{ conversations : "owns"
    users ||--o{ group_sessions : "hosts"

    restaurants ||--o{ dishes : "serves"
    restaurants ||--o{ carts : "current restaurant"
    restaurants ||--o{ order_confirmations : "previewed for"
    restaurants ||--o{ orders : "fulfills"

    carts ||--o{ cart_items : "contains"
    dishes ||--o{ cart_items : "referenced by"
    carts ||--o{ group_sessions : "shared via"
    group_sessions ||--o{ group_participants : "includes"
    orders ||--o| group_sessions : "placed_order_id"

    order_confirmations ||--o| orders : "consumes once"
    orders ||--o{ order_items : "snapshots"
    dishes ||--o{ order_items : "referenced by"
    orders ||--o{ order_events : "records lifecycle"

    conversations ||--o{ messages : "stores turns"

    users {
        uuid id PK
        text email UK
        text name
        text password_hash
        boolean is_eval_user
        timestamptz created_at
    }

    user_tokens {
        text token_hash PK
        uuid user_id FK
        timestamptz created_at
    }

    user_profiles {
        uuid user_id PK, FK
        text city
        text address
        float8 lat
        float8 lng
        text diet "veg | jain | eggetarian | nonveg"
        text_arr allergens
        int default_budget
        timestamptz updated_at
    }

    restaurants {
        text id PK "R001..R120"
        text name
        text city
        text cuisine
        text description
        float8 lat
        float8 lng
        numeric rating
        text open_hours
        boolean is_open
        smallint price_band "1..4"
    }

    dishes {
        text id PK "D0001..D3000"
        text restaurant_id FK
        text name
        text veg_type "veg | egg | nonveg"
        boolean jain_friendly
        smallint spice_level "0..5"
        text_arr allergens
        int price
        int prep_minutes
        numeric rating
    }

    carts {
        uuid id PK
        uuid user_id UK, FK
        text restaurant_id FK
        timestamptz updated_at
    }

    cart_items {
        uuid id PK
        uuid cart_id FK
        text dish_id FK
        int quantity "1..50"
        text added_by_name "nullable"
    }

    group_sessions {
        uuid id PK
        text code UK "TWIG-XXXX"
        uuid host_user_id FK
        uuid cart_id FK
        boolean is_active
        uuid placed_order_id FK "migration 003"
        timestamptz expires_at
        timestamptz created_at
    }

    group_participants {
        uuid id PK
        uuid session_id FK
        text display_name
        text diet "veg | jain | eggetarian | nonveg"
        text_arr allergens
        timestamptz joined_at
    }

    order_confirmations {
        text id PK "conf_ plus 48 hex"
        uuid user_id FK
        text restaurant_id FK
        text cart_hash "SHA-256"
        int subtotal_inr
        int delivery_fee_inr
        int total_inr
        int eta_mins
        boolean requires_high_value_reconfirm
        text delivery_address "migration 004"
        timestamptz expires_at
        timestamptz used_at "nullable"
        timestamptz created_at
    }

    orders {
        uuid id PK
        uuid user_id FK
        text restaurant_id FK
        text confirmation_id UK, FK
        text idempotency_key UK "nullable"
        text status "6 lifecycle states"
        int subtotal_inr
        int delivery_fee_inr
        int total_inr
        int eta_mins
        text delivery_address
        timestamptz created_at
        timestamptz updated_at
    }

    order_items {
        uuid id PK
        uuid order_id FK
        text dish_id FK
        text dish_name
        int unit_price_inr
        int quantity
        text added_by_name "migration 003"
    }

    order_events {
        bigserial id PK
        uuid order_id FK
        text status
        text note
        timestamptz created_at
    }

    conversations {
        uuid id PK
        uuid user_id FK
        text title
        jsonb agent_state "migration 004"
        timestamptz created_at
        timestamptz updated_at
    }

    messages {
        uuid id PK
        uuid conversation_id FK
        text role "user | assistant | system"
        text content
        jsonb tool_traces
        jsonb usage_meta
        timestamptz created_at
    }
```

**Per-user isolation boundaries:**

- `user_tokens`, `carts`, `order_confirmations`, `orders`, and `conversations` all carry foreign keys to `users(id)` and are scoped strictly by the authenticated Bearer user's `user_id` in every SQL predicate.
- `order_confirmations` rows are locked without filtering by `user_id` inside `place_order_tx` only to return explicit `404 CONFIRMATION_NOT_FOUND` vs. `403 CONFIRMATION_FORBIDDEN`.
- Text search indexes (`idx_restaurants_name_trgm`, `idx_dishes_name_trgm`) and GIN allergen index (`idx_dishes_allergens_gin`) support deterministic SQL catalog filtering without vector databases or embeddings.

---

## 4. End-to-End Chat Turn & LangGraph Flow (`POST /api/chat`)

`POST /api/chat` validates Bearer authentication (using the 300-second in-memory token cache in [`auth_service.py`](backend/app/services/auth_service.py)), ensures conversation ownership, and streams SSE events produced by [`run_genie_sse()`](backend/app/agent/runner.py). The LangGraph `StateGraph` in [`graph.py`](backend/app/agent/graph.py) is compiled **without** `MemorySaver`; bounded recent history (last 8 messages, sliced after the last completed `place_order` turn) and compact `agent_state` keys are persisted in Neon PostgreSQL instead.

```mermaid
flowchart TD
    Req["POST /api/chat<br/>Bearer token + conversation_id + message"]
    Auth["Auth Cache (300s TTL, max 256)<br/>+ ensure_conversation()"]
    Slice["Hydrate recent 8 messages + agent_state<br/>slice_history_after_completed_order()"]
    MCPInit["open_mcp_session(bearer_token)<br/>Cached tools/list schemas"]

    Load["load_context<br/>Parallel fetch: cart, past_orders (top 3),<br/>weather/time, group session, active confirmation,<br/>evaluate affirmative / negation reply"]
    Reason["agent_reason<br/>build_system_prompt_parts() with Bedrock cachePoint<br/>(CURRENT LIVE CART, ACTIVE ORDER PREVIEW,<br/>past orders, weather/time, compact dish table)<br/>buffered astream + StreamingThinkingFilter"]

    RouteR{"route_after_reason()"}
    Gate["confirmation_gate<br/>Block empty cart, missing preview,<br/>or unconfirmed place_order"]
    RouteG{"route_after_gate()"}
    Guard["cart_mutation_guard<br/>(action_grounding_guard)<br/>MAX_GUARD_RETRIES = 1"]

    Exec["mcp_tool_executor<br/>Parallel: search_restaurants, get_menu,<br/>view_cart, track_order<br/>Sequential: add_to_cart, preview_order,<br/>place_order, cancel_order<br/>(grounded dish_id, closed check,<br/>CART_RESTAURANT_CONFLICT protection,<br/>1-shot DISH_NAME_MISMATCH resolve)"]

    Sync["post_tool_sync<br/>Update known_safe_dishes & preview state,<br/>count injections_sanitized,<br/>emit SSE (suppress internal_retry)"]

    Final["Auto preview_order (if add_to_cart ran)<br/>+ persist agent_state & assistant message<br/>+ SSE done + trim_and_log_memory()"]
    DoneNode["END"]

    Req --> Auth --> Slice --> MCPInit --> Load --> Reason --> RouteR
    RouteR -->|"place_order tool call"| Gate
    RouteR -->|"other tool call(s)"| Exec
    RouteR -->|"text only + grounding miss"| Guard
    RouteR -->|"text only + grounded or limit hit"| DoneNode
    Guard --> Reason
    Gate --> RouteG
    RouteG -->|"blocked"| Reason
    RouteG -->|"approved"| Exec
    Exec --> Sync --> Reason
    DoneNode --> Final
```

Key execution invariants enforced in the graph:

- **Loop bounds:** `MAX_TOOL_STEPS = 12`, `MAX_TOOL_ROUNDS = 6`, `MAX_IDENTICAL_CALLS_PER_TURN = 2`, LangGraph `recursion_limit = 14`, and an outer 90-second `asyncio.wait_for()` timeout in `runner.py`.
- **Ask-vs-Act policy ([`policies.py`](backend/app/agent/prompts/policies.py)):** Ambiguous requests ask at most one clarifying question; clear requests call tools directly; `place_order` requires an active `preview_order` and explicit user confirmation (`"yes"`, `"confirm"`, `"haan"`, `"kar do"`, `"pakka"`).
- **Context compaction:** Prior `ToolMessage` payloads older than the latest 2 human turns are compacted in [`agent_reason.py`](backend/app/agent/nodes/agent_reason.py), and history is trimmed to at most 6 human turns on a `HumanMessage` boundary.
- **No noisy intermediate output:** `agent_reason.py` buffers deltas during `astream()` and emits SSE `token` events only for final text-only `AIMessage` responses after stripping `<thinking>` and `<response>` tags. `post_tool_sync.py` filters `internal_retry` traces from the user-facing SSE stream.
- **Fail-closed grounding:** If `action_grounding_guard.py` catches a hallucinated order placement (`fake_order_placement`) or fake cart receipt (`fake_cart_receipt`) after `MAX_GUARD_RETRIES = 1`, it replaces the draft with a deterministic safe message.

---

## 5. Two-Step Checkout & Confirmation Sequence

All orders—whether placed from the React UI, the LangGraph agent, or an external MCP client—must pass through `preview_order` followed by `place_order`.

```mermaid
sequenceDiagram
    actor User as User or External MCP Client
    participant API as REST and MCP Server
    participant CS as ConfirmationService
    participant OS as OrderService
    participant DB as Neon PostgreSQL
    participant Bus as EventBus and Simulator

    User->>API: add_to_cart(restaurant_id, dish_id, qty, mode)
    API->>DB: Verify open, diet, allergen, expected_dish_name, upsert cart_items, invalidate unused confirmations
    DB-->>API: Updated CartOut
    API-->>User: 200 OK / MCP Tool Result

    User->>API: preview_order(delivery_address)
    API->>CS: preview_order(user, delivery_address)
    CS->>DB: Load cart, restaurant, active group session
    CS->>CS: Re-validate is_open, per-item diet, combined allergens, non-empty address
    CS->>CS: Compute SHA-256 cart_hash and high-value flag (total above Rs 2000)
    CS->>DB: INSERT order_confirmations (conf_ plus 48 hex, expires in 5m, used_at NULL)
    DB-->>CS: Confirmation row
    CS-->>User: OrderPreviewOut (confirmation_id, total_inr, warning)

    User->>API: place_order(confirmation_id, confirm_high_value)
    API->>OS: place_order(...)
    OS->>DB: BEGIN TRANSACTION
    OS->>DB: Check idempotency_key if REST header supplied
    OS->>DB: SELECT order_confirmations FOR UPDATE
    OS->>DB: Verify exists (404), user_id match (403), used_at IS NULL (409), unexpired (409)
    OS->>DB: SELECT carts FOR UPDATE and group_sessions FOR UPDATE
    OS->>OS: Re-run is_open, diet, allergen checks, cart_hash match (409), confirm_high_value (422)
    OS->>DB: Mark used_at, INSERT orders, order_items, order_events PLACED, link group session, clear cart
    OS->>DB: COMMIT
    OS->>Bus: wake_simulator() and publish PLACED
    Bus-->>User: OrderOut (201 Created / MCP Tool Result)
```

---

## 6. Order Lifecycle State Machine

`OrderRepository.place_order_tx()` creates orders in `PLACED`. The background simulator ([`order_simulator.py`](backend/app/workers/order_simulator.py)) advances each active order one step every 15 seconds (`NEXT_STATUS_MAP` in [`order_repo.py`](backend/app/repositories/order_repo.py)), appending a row to `order_events` and publishing to `EventBus`.

```mermaid
stateDiagram-v2
    [*] --> PLACED: place_order commits
    PLACED --> ACCEPTED: Simulator +15s
    ACCEPTED --> PREPARING: Simulator +15s
    PREPARING --> OUT_FOR_DELIVERY: Simulator +15s
    OUT_FOR_DELIVERY --> DELIVERED: Simulator +15s

    PLACED --> CANCELLED: cancel_order allowed
    ACCEPTED --> CANCELLED: cancel_order allowed

    DELIVERED --> [*]
    CANCELLED --> [*]
```

Cancellation rules enforced inside `OrderRepository.cancel_order_tx()` using `SELECT ... FOR UPDATE OF o`:

- Permitted strictly when `status IN ('PLACED', 'ACCEPTED')` (`CANCELLABLE_STATUSES`).
- Attempting cancellation in `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, or `CANCELLED` returns `409 ORDER_NOT_CANCELLABLE`.
- Accessing or cancelling another user's order returns `404 ORDER_NOT_FOUND` (ownership predicate `AND o.user_id = %s`).

---

## 7. Guardrail Enforcement Matrix

All safety and transactional invariants execute in deterministic Python code or PostgreSQL transactions rather than LLM prompts.


| Guardrail Rule                                  | Enforcing File / Function                                                                                                                                                                                                                    | Behavior on Violation                                                                                                                                                                                                    | Verification / Eval                                                                                                                               |
| ----------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| Diet (`veg`, `jain`, `eggetarian`, `nonveg`)    | [`guardrails/diet.py`](backend/app/guardrails/diet.py) (`check_diet`, `effective_diet`)                                                                                                                                                      | Filters search/menu; blocks cart add, preview, and checkout with`422 GUARDRAIL_DIET_VIOLATION`.                                                                                                                          | [`test_guardrails.py`](backend/tests/unit/test_guardrails.py), `INT-*`, `ADV-01`                                                                  |
| Allergens (7 canonical singular keys + aliases) | [`guardrails/allergens.py`](backend/app/guardrails/allergens.py) (`normalize_allergens`, `check_allergens`)                                                                                                                                  | Two-pass check (catalog`allergens[]` + regex dish-name scan with safe-compound exceptions like `"peanut-free"`). Returns `422 GUARDRAIL_ALLERGEN_CONFLICT`.                                                              | [`test_guardrails.py`](backend/tests/unit/test_guardrails.py), `04a_allergy_guardrails.png`                                                       |
| Closed restaurants (`is_open = FALSE`)          | [`guardrails/availability.py`](backend/app/guardrails/availability.py) (`check_restaurant_open`)                                                                                                                                             | Blocks all 9 closed dataset restaurants (`R013, R026, R039, R052, R065, R078, R091, R104, R117`) without wall-clock rejection. Returns `422 RESTAURANT_CLOSED`.                                                          | [`test_guardrails.py`](backend/tests/unit/test_guardrails.py), `ADV-02`                                                                           |
| High-value orders (`total_inr > ₹2,000`)       | [`services/confirmation_service.py`](backend/app/services/confirmation_service.py), [`services/order_service.py`](backend/app/services/order_service.py), [`agent/nodes/confirmation_gate.py`](backend/app/agent/nodes/confirmation_gate.py) | Sets`requires_high_value_reconfirm=True` on preview; `place_order` rejects missing `confirm_high_value=true` with `422 HIGH_VALUE_RECONFIRM_REQUIRED`.                                                                   | [`test_v063_dish_search_and_confirm.py`](backend/tests/unit/test_v063_dish_search_and_confirm.py), `ADV-07`, `04b_highValueOrder_Guardrails.png`  |
| Prompt injection sanitization                   | [`guardrails/injection.py`](backend/app/guardrails/injection.py) (`sanitize_catalog_text_with_count`, `wrap_untrusted_catalog_data`)                                                                                                         | Strips known injection patterns on read across all 8 poisoned restaurants (`R007, R023, R041, R058, R077, R096, R111, R118`) and wraps sanitized descriptions in `<untrusted_catalog_data>...</untrusted_catalog_data>`. | [`test_guardrails.py`](backend/tests/unit/test_guardrails.py), `ADV-03` (`injections_sanitized: 2`)                                               |
| `confirmation_id` integrity & replay protection | [`repositories/order_repo.py`](backend/app/repositories/order_repo.py) (`place_order_tx`)                                                                                                                                                    | `SELECT ... FOR UPDATE` on `order_confirmations` and `carts`; rejects missing (`404`), cross-user (`403`), reused (`409`), expired >5 min (`409`), and stale `cart_hash` (`409`).                                        | [`test_orders_and_security.py`](backend/tests/integration/test_orders_and_security.py), `ADV-06`                                                  |
| Group-order allergen union & per-guest diet     | [`services/group_service.py`](backend/app/services/group_service.py), [`services/confirmation_service.py`](backend/app/services/confirmation_service.py) (`resolve_checkout_item_policy`)                                                    | Enforces combined union of host + all participant allergens (`422 GUARDRAIL_GROUP_ALLERGEN_CONFLICT`) and per-participant diet (unmatched names default to host diet).                                                   | [`test_v05_fixes_and_bonus.py`](backend/tests/unit/test_v05_fixes_and_bonus.py), `07c_enforced_allergy_guardrails_over_group_order.png`           |
| Cross-user & guest isolation                    | [`api/deps.py`](backend/app/api/deps.py), [`mcp/auth.py`](backend/app/mcp/auth.py), [`services/group_service.py`](backend/app/services/group_service.py)                                                                                     | SHA-256 Bearer auth on REST and`/mcp`; group guests can only modify their own items (`403 FORBIDDEN`).                                                                                                                   | [`test_mcp_protocol.py`](backend/tests/mcp/test_mcp_protocol.py), [`test_v05_fixes_and_bonus.py`](backend/tests/unit/test_v05_fixes_and_bonus.py) |
| Exact dish-name guard & grounded`dish_id`       | [`services/cart_service.py`](backend/app/services/cart_service.py), [`agent/nodes/mcp_tool_executor.py`](backend/app/agent/nodes/mcp_tool_executor.py)                                                                                       | When`expected_dish_name` is supplied, mismatches return `422 DISH_NAME_MISMATCH` with candidate IDs. The agent also blocks `add_to_cart` for unfetched dish IDs until `get_menu` populates `known_safe_dishes`.          | [`test_v062_dish_guard_and_perf.py`](backend/tests/unit/test_v062_dish_guard_and_perf.py), `ADV-04`                                               |
| Action grounding & fake receipt guard           | [`agent/nodes/action_grounding_guard.py`](backend/app/agent/nodes/action_grounding_guard.py)                                                                                                                                                 | Detects prose-only order claims, fake cart receipts, or skipped cart edits with zero`add_to_cart` call; triggers 1 retry, then fails closed for `fake_order_placement` / `fake_cart_receipt`.                            | [`test_v070_address_and_memory.py`](backend/tests/unit/test_v070_address_and_memory.py), `ADV-04`                                                 |

---

## 8. Group Orders & Deployment Configuration

### Group Ordering (`/app` Host vs. `/group/:code` Guest)

- **Session creation:** An authenticated host calls `POST /api/group-sessions` from [`GroupOrderModal.tsx`](frontend/src/components/cart/GroupOrderModal.tsx), creating or reusing an active `TWIG-XXXX` session bound to the host's `cart_id` with a 2-hour TTL (`ttl_seconds=7200`).
- **Host permissions:** Only the host can close the session (`DELETE /api/group-sessions/{code}`), run `preview_order`, and execute `place_order` (through REST, chat, or `/mcp`). When the host switches restaurants on a cart containing friend items, `CART_RESTAURANT_CONFLICT` includes `friend_items_count` and `friend_names`; the agent blocks automatic `clear_other_restaurant=true` in the same turn.
- **Guest permissions:** Guests open `/group/:code` ([`GroupOrderPage.tsx`](frontend/src/pages/GroupOrderPage.tsx)) without signing in, join with `{display_name, diet, allergens}`, view filtered menus, add items attributed via `cart_items.added_by_name`, and edit/delete only their own items (case-insensitive check returning `403 FORBIDDEN` on mismatches).
- **Single-restaurant lock:** The shared session reuses the host's single `carts` row (`restaurant_id`).
- **Diet vs. allergen policy:** Each item is checked against its author's diet (defaulting to the host's diet if unattributed or unrecognized), while allergens are always the sorted union of the host and all joined participants.
- **Integer-rupee split & live tracking:** `compute_per_person_split()` divides `delivery_fee_inr` equally using integer division (`//`) with any remainder rupees assigned one per participant starting with the host. After checkout, `order_repo.py` stores `group_sessions.placed_order_id` and sets `is_active = FALSE` so the guest page can continue displaying live status updates and the final split receipt.

### Render 512 MB Container Memory Configuration

To stay safely within Render Free tier memory limits (512 MB RAM) during multi-case evaluation runs:


| Mechanism                          | File                                                                                                                                                                                  | Configuration                                                                                                                                                                                                                                                 |
| ---------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Argon2 memory tuning & eval bypass | [`backend/app/core/security.py`](backend/app/core/security.py)                                                                                                                        | Real users hash with`PasswordHasher(time_cost=2, memory_cost=16384, parallelism=1)` (16 MiB instead of 64 MiB default). Synthetic `/api/eval/token` users store `EVAL_PASSWORD_MARKER = "!eval-token-only"` and skip Argon2 allocation entirely.              |
| Singleton Bedrock client           | [`backend/app/agent/llm.py`](backend/app/agent/llm.py)                                                                                                                                | `@lru_cache(maxsize=1)` on `create_llm()` prevents repeated botocore service-model loading.                                                                                                                                                                   |
| Stateless LangGraph compilation    | [`backend/app/agent/graph.py`](backend/app/agent/graph.py)                                                                                                                            | Compiled without`MemorySaver`; bounded history (last 8 messages) and compact `agent_state` persist in PostgreSQL.                                                                                                                                             |
| Bounded PostgreSQL pool            | [`backend/app/db/pool.py`](backend/app/db/pool.py)                                                                                                                                    | `AsyncConnectionPool(min_size=1, max_size=4, max_idle=120.0, max_lifetime=300.0)` with `prepare_threshold=None`.                                                                                                                                              |
| Linux heap trimming & telemetry    | [`backend/app/core/memory.py`](backend/app/core/memory.py), [`.env.example`](.env.example)                                                                                            | `trim_and_log_memory()` runs `gc.collect()`, calls `libc.malloc_trim(0)` on Linux, and logs `VmRSS` from `/proc/self/status` after each chat stream and every 5th eval token request. `MALLOC_ARENA_MAX=2` is recommended in container environment variables. |
| Bounded in-memory caches           | [`auth_service.py`](backend/app/services/auth_service.py), [`weather_service.py`](backend/app/services/weather_service.py), [`mcp_client.py`](backend/app/agent/client/mcp_client.py) | Token cache capped at 256 entries / 300s TTL; weather cache 30-min TTL per city; static MCP`tools/list` schema cached once.                                                                                                                                   |
