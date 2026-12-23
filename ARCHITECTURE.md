# Twiggy Genie — Architecture & Runtime Flows

This guide traces how Twiggy Genie actually executes at runtime: request paths, state transitions, database locking, MCP transport, guardrails, group orders, and deployment topology. For endpoint schemas and error codes, see [`engineering/API_AND_MCP.md`](engineering/API_AND_MCP.md).

---

## 1. Actors & System Overview

![Twiggy Genie UML Use Case Diagram](engineering/diagrams/01_use_case_diagram.png)

Four actors interact with the platform:
- **Customer (`/login`, `/app`):** Authenticates via email/password or 1-click Demo User, manages dietary guardrails, chats or speaks with Genie over SSE, places orders with confirmation gates, tracks live status, and hosts group links.
- **Group Friend (`/group/:code`):** Joins a host's active group session in an incognito browser with zero login. Identity (`display_name`, `diet`, `allergens`) is saved locally in `localStorage` under `twiggy_group_${code}`.
- **External MCP Client (Cursor, Claude Desktop, MCP Inspector):** Connects directly to `POST /mcp` using `Authorization: Bearer <token>` and invokes the exact same 8 tools as Genie.
- **Automated Eval Harness (`evals/run_evals.py`):** Provisions fresh isolated accounts via `POST /api/eval/token`, streams `POST /api/chat` SSE responses, and asserts ground-truth state against `GET /api/cart`, `GET /api/orders`, and `data/dishes.json`.

![Twiggy Genie High-Level System Architecture](engineering/diagrams/02_system_architecture.png)

The system runs as **two deployable applications**:
1. **`frontend/` (React + TypeScript + Vite + Tailwind):** Static SPA served from Vercel CDN. Uses `fetch()` + `ReadableStream` (`frontend/src/api/sse.ts`) rather than `EventSource` so custom `Authorization: Bearer` headers work on SSE streams.
2. **`backend/` (FastAPI modular monolith):** Hosts REST routers (`/api/*`), the stateless FastMCP ASGI app (`/mcp`), the LangGraph Genie agent (`app/agent/`), an in-memory `EventBus` (`app/services/event_bus.py`), and the background `order_simulator` (`app/workers/order_simulator.py`) inside a single Python 3.12 process. It talks to **AWS Bedrock** (`ChatBedrockConverse`), **Neon PostgreSQL** (`psycopg3` async pool), and **Open-Meteo** (free weather API, 30-min city cache).

---

## 2. Backend Layering & Shared Commerce Core

![Backend SRP Class & Module Dependency Diagram](engineering/diagrams/03_backend_class_module_diagram.png)

Dependencies flow strictly downward with zero circular imports:

```text
api/routers/ & mcp/   ──▶   services/   ──▶   guardrails/ & repositories/   ──▶   db/pool.py & schemas/
app/agent/            ──▶   schemas/ & agent/client/mcp_client.py           ──▶   POST /mcp
```

- **Thin Transport Adapters (`api/routers/*.py`, `mcp/server.py`):** Authenticate the Bearer token, validate typed Pydantic input, invoke a service method, and serialize output. Neither layer contains SQL or business logic.
- **Shared Services (`app/services/`):** Single source of truth for commerce rules. `CartService`, `ConfirmationService`, `OrderService`, and `RestaurantService` serve both REST and MCP identically. `eta_service.py` computes Haversine distance, travel minutes, and delivery fees; `WeatherService` maps WMO codes + `Asia/Kolkata` meal windows; `GroupService` handles shareable sessions and split calculations.
- **Pure-Python Guardrails (`app/guardrails/`):** Zero DB, zero network, zero LLM calls (`diet.py`, `allergens.py`, `availability.py`, `injection.py`, `engine.py`).
- **Raw Parameterized SQL (`app/repositories/`):** Seven repositories executing `%s` parameterized `psycopg3` queries (`dict_row` factory) with zero ORM.
- **Agent Parity (`app/agent/`):** Never imports `CartService`, `OrderService`, or `RestaurantService` to mutate carts or place orders; all commerce mutations pass through `MCPSessionClient` calling `POST /mcp` with the user's Bearer token. (Direct repository reads are limited to `ChatRepository` transcripts, `RestaurantRepository` cuisines for weather context, and `GroupRepository` context injection.)

---

## 3. Database Schema & Lifecycles

![Neon PostgreSQL Entity-Relationship Diagram (16 Tables)](engineering/diagrams/04_database_er_diagram.png)

Schema evolution is tracked in `schema_migrations` across three idempotent SQL migrations applied via `backend/scripts/migrate.py` using `DATABASE_DIRECT_URL`:

1. **`001_init.sql` (Core platform — 14 tables incl. `schema_migrations`):**
   - **Identity & Auth:** `users` (Argon2 password hash, `is_eval_user`), `user_tokens` (PK `token_hash` SHA-256, enabling concurrent browser + MCP sessions), and `user_profiles` (1:1 authoritative guardrail source: `city`, `lat`, `lng`, `diet CHECK(veg|jain|eggetarian|nonveg)`, `allergens TEXT[]`, `default_budget`).
   - **Catalog (Exact Dataset IDs):** `restaurants` (`TEXT PRIMARY KEY` `R001`–`R120`, GIN `pg_trgm` on `name`) and `dishes` (`TEXT PRIMARY KEY` `D0001`–`D3000`, `CHECK (spice_level BETWEEN 0 AND 5)` because 430 dishes have `spice_level = 0`, GIN indexes on `name` and `allergens`).
   - **Cart:** `carts` (1:1 per user, optional `restaurant_id` lock) and `cart_items` (`UNIQUE(cart_id, dish_id)`, `CHECK (quantity > 0 AND quantity <= 50)` so bulk office orders hit the ₹2,000 gate instead of failing a DB check).
   - **Checkout & Audit:** `order_confirmations` (`conf_<48 hex>`, `cart_hash`, `requires_high_value_reconfirm`, `expires_at`, nullable `used_at`, partial index `WHERE used_at IS NULL`), `orders` (`UNIQUE confirmation_id`, `UNIQUE idempotency_key`, partial active-simulator index), `order_items` (price/name snapshot), and append-only `order_events`.
   - **Chat Persistence:** `conversations` and `messages` (`tool_traces JSONB`, `usage_meta JSONB`).
2. **`002_group_orders.sql` (Group sessions):**
   - Adds `group_sessions` (`code UNIQUE` like `TWIG-4821`, `host_user_id`, `cart_id`, `is_active`, `expires_at`), `group_participants` (`UNIQUE(session_id, LOWER(display_name))`), and `cart_items.added_by_name TEXT` (`NULL` for host/solo items).
3. **`003_group_placed_order.sql` (Post-checkout split receipt):**
   - Adds `group_sessions.placed_order_id UUID REFERENCES orders(id) ON DELETE SET NULL` and `order_items.added_by_name TEXT` so guests keep viewing live order tracking and per-person splits after `place_order` deactivates the session.

---

## 4. End-to-End Chat Turn & LangGraph Flow

![LangGraph Genie Agent State Machine Workflow](engineering/diagrams/05_langgraph_agent_workflow.png)

A single `POST /api/chat` request follows this exact runtime sequence (`backend/app/api/routers/chat.py` → `backend/app/agent/runner.py` → `backend/app/agent/graph.py`):

1. **Auth & Pre-Run Setup:** `get_current_user` resolves the Bearer token (300s cache or `user_tokens`). `ensure_conversation()` validates ownership before opening the SSE stream and immediately emits `session`. The user message is appended to `messages`. In parallel (`asyncio.gather`), `runner.py` fetches live `cart_snapshot`, top 3 past orders (`_summarize_past_orders`), and weather/IST meal-slot context (`WeatherService`). If the cart has an active group session, `active_group_session` is loaded too.
2. **MCP Session Open:** `open_mcp_session(bearer_token)` opens a single reusable `MCPSessionClient` for the entire turn and lists the 8 MCP tool definitions once.
3. **`load_context` (`agent/nodes/load_context.py`):** Syncs profile, cart, past orders, weather, and group context into `GenieState` (persisted per `conversation_id` in `MemorySaver`), detects explicit human confirmation turns (`user_confirmed_preview`, and `user_confirmed_high_value` on a separate turn when `> ₹2,000`), and resets `turn_tool_steps = 0` and `turn_restaurant_conflict = False`.
4. **`agent_reason` (`agent/nodes/agent_reason.py`):**
   - Assembles prompts from `prompts/{system,policies,builder}.py`, including `<active_group_session>`, `<weather_and_time>`, and a `<working_memory>` lookup table (up to 12 `last_shown_dishes` with `dish_id | restaurant_id | name | price | spice | jain`) so exact IDs survive cross-turn compaction.
   - Calls `compact_prior_tool_messages()` to replace tool outputs from *previous* human turns with compact 1-line summaries while preserving `tool_call_id` pairing for Bedrock Converse.
   - Streams `ChatBedrockConverse` output through `agent/utils/thinking_filter.py`, suppressing `<thinking>...</thinking>` blocks even when tags split across chunks before emitting SSE `token` events.
5. **`route_after_reason` (`agent/nodes/routing.py`):**
   - No `tool_calls` or `turn_tool_steps >= 6` → `END`.
   - Any tool call named `place_order` → `confirmation_gate`.
   - All other tool calls → `mcp_tool_executor`.
6. **`confirmation_gate` (`agent/nodes/confirmation_gate.py`):** Pure deterministic gate intercepting every `place_order`. Blocks unless (a) `active_confirmation_id` and `awaiting_confirmation` are set, (b) `user_confirmed_preview` is `True` from a *new* human turn, and (c) if `preview_total_inr > 2000`, `user_confirmed_high_value` is `True` from a *second* human turn. On block, emits balanced synthetic `ToolMessage` errors for every call in the `AIMessage`, emits SSE `tool_end(status="blocked")`, and loops back to `agent_reason`.
7. **`mcp_tool_executor` (`agent/nodes/mcp_tool_executor.py`):**
   - Runs read-only tools (`search_restaurants`, `get_menu`, `view_cart`, `track_order`) concurrently via `asyncio.gather()`.
   - Runs mutating tools sequentially after three deterministic pre-flight guards:
     - **Grounded `dish_id` gate:** Rejects `add_to_cart` if `dish_id` is absent from both `known_safe_dishes[restaurant_id]` and `cart_snapshot`.
     - **Empty-cart `preview_order` guard:** Rejects `preview_order` when cart is empty.
     - **Same-turn conflict wipe guard:** If `CART_RESTAURANT_CONFLICT` occurs in the current turn, blocks `clear_other_restaurant=True` until a fresh human turn approves wiping the cart.
   - Emits `tool_start` before each `/mcp` invocation.
8. **`post_tool_sync` (`agent/nodes/post_tool_sync.py`):** Populates `known_safe_dishes` and `last_shown_dishes`, tracks `preview_cart_hash` (preserving `user_confirmed_preview` if `preview_order` is re-run on an unchanged cart), clears confirmation state on cart mutations, aggregates `injections_sanitized`, increments `turn_tool_steps`, emits `cart_updated` / `preview_ready` / `order_placed` / `tool_end`, and returns to `agent_reason`.
9. **Turn Completion:** Strips any residual `<thinking>` tags, persists the assistant message with `tool_traces` and `usage_meta` (tokens + USD cost via `core/pricing.py`), and emits SSE `done`.

---

## 5. MCP Transport & Performance Path

![FastMCP Server (/mcp) Auth, Exact 8 Tools & Parity](engineering/diagrams/06_mcp_server_architecture.png)

- **Mounting Order (`backend/app/main.py`):** REST routers register first; `app.mount("/", create_mcp_asgi_app())` mounts **last** because FastMCP serves `/mcp` internally (mounting at `"/mcp"` would route to `/mcp/mcp`). FastAPI's `lifespan` chains `async with mcp.session_manager.run():`.
- **Stateless Streamable HTTP & Auth:** `mcp.streamable_http_app(stateless_http=True, json_response=True)` is wrapped by `MCPAuthMiddleware` (`backend/app/mcp/auth.py`). Every request hashes the Bearer token, resolves `UserContext` via the 300s cache or `user_tokens`, sets a Python `ContextVar`, and rejects missing/invalid tokens with HTTP `401`.
- **Reusable Internal Client (`agent/client/mcp_client.py`):** Instead of maintaining an `anyio` `TaskGroup` per tool call inside `streamable_http_client`, Genie uses a reusable `httpx.AsyncClient` issuing Streamable HTTP JSON-RPC 2.0 `POST /mcp` requests (`initialize`, `tools/list`, `tools/call`) with automatic retry (up to 2 retries on transient `ReadError`, `ConnectError`, or `503`). Full MCP SDK protocol compliance remains covered by `backend/tests/mcp/test_mcp_protocol.py`.
- **Latency Controls:**
  - **Auth cache (`services/auth_service.py`):** 300s in-memory `token_hash -> UserContext` TTL cache, immediately evicted by `invalidate_user_token_cache(user_id)` on `PATCH /api/users/me`.
  - **Static catalog cache (`repositories/restaurant_repo.py`):** Loads the 120 restaurants and 3,000 dishes from Neon PostgreSQL once into an immutable `_CatalogSnapshot` (with `clear_catalog_cache()` for tests), so `search_restaurants` and `get_menu` execute in `<25 ms` warm without per-call DB round-trips.
  - **Neon pool hardening (`db/pool.py`):** `AsyncConnectionPool` with `prepare_threshold=None`, `min_size=2`, `check=AsyncConnectionPool.check_connection`, and `reconnect_timeout=15`. Pool errors surface as HTTP `503 DATABASE_UNAVAILABLE` via `core/exceptions.py`.

---

## 6. Checkout, Guardrails & Live Order State Machine

![Checkout Confirmation, High-Value Gate & Live SSE Sequence](engineering/diagrams/07_checkout_confirmation_sequence.png)

### Confirmation & Atomic Placement Flow
1. **`preview_order` (`services/confirmation_service.py`):** Re-validates non-empty cart, `is_open=TRUE`, diet, and allergens (group-scoped when an active group session owns the cart). Computes a canonical SHA-256 `cart_hash` over `(restaurant_id, sorted (dish_id, unit_price, quantity))`, flags `requires_high_value_reconfirm = (total_inr > 2000)`, mints `conf_<48 hex>`, and inserts into `order_confirmations` with `expires_at = NOW() + 5m, used_at = NULL`. Any subsequent cart mutation invalidates active unused confirmations for that user.
2. **Human Confirmation:** Normal orders (`≤ ₹2,000`) require one explicit confirmation turn after preview. Orders `> ₹2,000` require a *second* explicit confirmation turn before `confirmation_gate` allows `confirm_high_value=True`.
3. **Atomic `place_order_tx` (`repositories/order_repo.py`):** Inside a single PostgreSQL transaction:
   - Executes `SELECT * FROM order_confirmations WHERE id = %s AND user_id = %s FOR UPDATE`.
   - Rejects missing (`404`), cross-user (`403`), already-used, expired, or stale `cart_hash` (`409`) tokens; re-checks `is_open`, guardrails, and `confirm_high_value` when `total_inr > 2000`.
   - Inserts `orders`, copies `cart_items` (including `added_by_name`) into `order_items`, appends `order_events('PLACED')`, marks `used_at = NOW()`, deletes `cart_items`, and—if an active group session matches `cart_id`—sets `placed_order_id` and `is_active = FALSE`.
   - Concurrent double submits block on `FOR UPDATE`, observe `used_at IS NOT NULL`, and fail cleanly so only one order is ever created.
4. **Event-Driven Order Simulator (`workers/order_simulator.py`):** Starts in FastAPI `lifespan`, checks active orders once on startup, and sleeps on `EventBus.wait_for_simulator_wake()` (zero DB polling when idle). When `OrderService.place_order()` commits, it calls `event_bus.wake_simulator()`. Every **15 seconds**, `advance_due_orders()` transitions active orders through `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`, appends to `order_events`, and publishes to `event_bus`, feeding both `Orders` tab SSE trackers and in-chat G3 status pills.
5. **Cancellation Cutoff (`OrderService.cancel_order`):** Locks the `orders` row (`SELECT ... FOR UPDATE`). Succeeds only when `status IN ('PLACED', 'ACCEPTED')`; returns `409 ORDER_NOT_CANCELLABLE` once `PREPARING` or later.

### Guardrail Enforcement Matrix

| Rule / Threat | Enforcement Layer | Exact File & Function |
|---|---|---|
| Diet hierarchy (`jain < veg < eggetarian < nonveg`) | Service + Pure Guardrail | `app/guardrails/diet.py` → `check_diet()`, `effective_diet()` |
| 7 singular-normalized allergens + dish-name scan + safe compounds (`peanut-free`, `gluten-free`, `coconut milk`, `butternut`, `nutmeg`) + dairy-only exclusions (`almond milk`, `soy milk`) | Service + Pure Guardrail | `app/guardrails/allergens.py` → `normalize_allergen()`, `check_allergens()` |
| Closed restaurants (9: `R013, R026, R039, R052, R065, R078, R091, R104, R117`); open restaurants never blocked by wall-clock time | Service + Pure Guardrail | `app/guardrails/availability.py` → `check_restaurant_open()` |
| 8 prompt-injected descriptions (`R007, R023, R041, R058, R077, R096, R111, R118`) | Read sanitizer + XML framing | `app/guardrails/injection.py` → `sanitize_catalog_text_with_count()`, `wrap_untrusted_catalog_data()` |
| 3-way zero-result search (`unavailable_reason` vs `blocked_reason` vs filter miss) + multi-word token fallback | Service | `app/services/restaurant_service.py` → `search_restaurants()`, `_inspect_blocked_matches()` |
| Hallucinated `dish_id` on `add_to_cart` | Agent pre-flight gate | `app/agent/nodes/mcp_tool_executor.py` (`known_safe_dishes` check) |
| Premature `preview_order` on empty cart | Agent pre-flight gate | `app/agent/nodes/mcp_tool_executor.py` (`cart_nonempty` check) |
| Silent cart/group wipe after `CART_RESTAURANT_CONFLICT` | Agent pre-flight gate + Service | `mcp_tool_executor.py` (`conflict_this_turn`) + `cart_service.py` (`friend_names`) |
| Unconfirmed `place_order` / `> ₹2,000` double confirm | Agent gate + Service + DB | `confirmation_gate.py` + `confirmation_service.py` + `order_repo.py` (`place_order_tx`) |
| Cross-user cart/order/confirmation/chat isolation | Auth + SQL `WHERE user_id = %s` | `mcp/auth.py` (`ContextVar`), `confirmation_repo.py`, `order_repo.py`, `chat_repo.py` |
| Group allergen union & guest self-edit authorization | Service | `group_service.py` + `confirmation_service.py` (`resolve_checkout_item_policy`) |
| `<thinking>...</thinking>` leakage in SSE or DB | Stream filter + persistence strip | `app/agent/utils/thinking_filter.py` → `strip_thinking_tags()` |

---

## 7. Group Orders & Deployment Topology

![Group Orders Flow & Production Deployment Topology](engineering/diagrams/08_group_order_and_deployment.png)

### Group Order Runtime (`002` + `003`)
1. **Create:** Host calls `POST /api/group-sessions` to create or reuse an active `TWIG-XXXX` code (2h TTL) bound to the host's single `cart_id`, sharing `/group/TWIG-XXXX`.
2. **Join (Incognito):** Guests open `/group/:code` without logging in and `POST /api/group-sessions/{code}/join` with `{ display_name, diet, allergens }`. Allergens normalize immediately.
3. **Scoped Guardrails on Add & Checkout:**
   - **Diet check:** `resolve_checkout_item_policy()` validates `added_by_name = NULL` items strictly against `host.diet`. Friend-added items match an active row in `group_participants` and validate against **that participant's `diet`** (so an eggetarian friend can add `Egg Biryani` in a veg host's group order, while the veg host cannot bypass their own diet via solo `/mcp`).
   - **Allergen shield:** Both `GroupService.add_group_item()` and checkout enforce the **union of the host's and every joined participant's allergens** (`GUARDRAIL_GROUP_ALLERGEN_CONFLICT`).
   - **Ownership & Lock:** Guests can only `PATCH` their own items (`403 FORBIDDEN` on others). The first item locks the group to one restaurant and one shared delivery fee.
4. **Handoff to Tracking:** When the host places the order, `place_order_tx` copies `added_by_name` into `order_items`, stores `placed_order_id`, and sets `is_active = FALSE`. Guests polling `GET /api/group-sessions/{code}` every 4 seconds automatically transition from ordering to the live 5-stage tracker and final `per_person_split` receipt.

### Deployment Topology
- **Frontend (Vercel):** Builds `frontend/dist` from React + TS + Vite with `VITE_API_BASE_URL` pointing to the HTTPS API domain. SPA rewrite serves `/login`, `/app`, and `/group/:code`.
- **Backend Host (AWS `us-east-2`):** **Caddy** terminates TLS on `:443`, proxies to Dockerized `uvicorn app.main:app --port 8000`, and sets `flush_interval -1` so SSE events stream without buffering.
- **Data & AI (Co-located `us-east-2`):** AWS Bedrock (`ChatBedrockConverse` with adaptive retries) and Neon PostgreSQL (PgBouncer pooled `DATABASE_URL` + direct `DATABASE_DIRECT_URL`) sit in `us-east-2` alongside the backend host to minimize per-turn RTT. Open-Meteo is queried opportunistically over HTTPS with a 30-minute city cache and graceful fallback.
