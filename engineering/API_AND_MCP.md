# Twiggy Genie — API & MCP Contract Reference

Complete developer reference for the REST API (`backend/app/api/routers/`), SSE streams, and Streamable HTTP MCP server (`backend/app/mcp/server.py`). All REST routers and MCP tool handlers delegate to the same shared services in `backend/app/services/`.

---

## 1. Authentication & Error Envelope

### Bearer Authentication
- Pass `Authorization: Bearer <token>` on all protected REST endpoints and on every `POST /mcp` request.
- Raw tokens are hashed with **SHA-256** and stored in `user_tokens` (multiple concurrent sessions supported across browser and external MCP clients).
- `AuthService.resolve_bearer_token()` caches `token_hash -> UserContext` in memory for **300 seconds**. `PATCH /api/users/me` calls `invalidate_user_token_cache(user_id)` immediately after commit so diet/allergen changes take effect on the very next request.
- On `/mcp`, `MCPAuthMiddleware` (`backend/app/mcp/auth.py`) resolves the Bearer token and injects `UserContext` via Python `ContextVar`. Missing or invalid tokens return HTTP `401`. No MCP tool accepts a `user_id` argument.

### Unified REST Error Envelope
Implemented in `backend/app/core/exceptions.py`:

```json
{
  "error": {
    "code": "GUARDRAIL_ALLERGEN_CONFLICT",
    "message": "Cannot add 'Lemon Rice': contains restricted allergen 'peanut'.",
    "details": { "dish_id": "D0142", "allergen": "peanut", "source": "catalog" },
    "request_id": "req_a1b2c3d4"
  }
}
```

Database pool exhaustion or connectivity loss (`PoolTimeout`, `PoolClosed`, `psycopg.OperationalError`) returns HTTP `503` with `"code": "DATABASE_UNAVAILABLE"`.

---

## 2. REST API Endpoints

### Health
| Method & Path | Auth | Response |
|---|---|---|
| `GET /health` | Public | `{ status: "ok", db: "up", restaurants_seeded: int }` |

### Auth & User Profile (`auth.py`, `users.py`)
| Method & Path | Auth | Request Body | Response |
|---|---|---|---|
| `POST /api/auth/signup` | Public | `{ name, email, password, city, address?, diet, allergens[], default_budget? }` | `201` `{ token, user: UserContext }` |
| `POST /api/auth/login` | Public | `{ email, password }` | `200` `{ token, user: UserContext }` |
| `GET /api/auth/me` | Bearer | — | `200` `UserContext` (`user_id`, `email`, `name`, `city`, `address`, `lat`, `lng`, `diet`, `allergens[]`, `default_budget`, `is_eval_user`) |
| `POST /api/eval/token` | Public | `{ diet, allergens[], city, budget }` | `201` `{ token, user_id }` (provisions isolated `is_eval_user = TRUE` account) |
| `GET /api/users/me` | Bearer | — | `200` profile summary |
| `PATCH /api/users/me` | Bearer | Partial `{ city?, address?, lat?, lng?, diet?, allergens[]?, default_budget? }` | `200` updated `UserContext` + immediate token cache invalidation |

### Cart (`cart.py`)
| Method & Path | Auth | Request Body | Response |
|---|---|---|---|
| `GET /api/cart` | Bearer | — | `200` `CartOut` (`is_empty`, `cart_id`, `restaurant_id`, `restaurant_name`, `items[]`, `subtotal_inr`, `delivery_fee_inr`, `total_inr`, `user_budget_inr`, `over_budget`, `requires_high_value_reconfirm`, `high_value_warning`, `eta_mins`) |
| `POST /api/cart/items` | Bearer | `{ restaurant_id, dish_id, quantity (0..50, default 1), mode ("increment" \| "set"), clear_other_restaurant (bool) }` | `200` `CartOut` (invalidates active `order_confirmations`) |
| `PATCH /api/cart/items/{item_id}` | Bearer | `{ quantity (0..50) }` (`0` removes) | `200` `CartOut` |
| `DELETE /api/cart/items/{item_id}` | Bearer | — | `200` `CartOut` |

> Catalog discovery (`search_restaurants` and `get_menu`) is exposed via `/mcp` (and internally by the agent and group-order endpoints). There is no standalone public REST catalog search endpoint for solo users.

### Orders & Live Tracking (`orders.py`)
| Method & Path | Auth | Request / Headers | Response |
|---|---|---|---|
| `POST /api/orders/preview` | Bearer | `{ delivery_address? }` (optional) | `200` `OrderPreviewOut` (`confirmation_id` = `conf_<48 hex>`, `expires_at`, `cart_hash`, `items[]`, `subtotal_inr`, `delivery_fee_inr`, `total_inr`, `eta_mins`, `over_budget`, `requires_high_value_reconfirm`, `warning`) |
| `POST /api/orders` | Bearer | `{ confirmation_id, confirm_high_value (bool), delivery_address? }` + optional `Idempotency-Key` header | `201` `OrderOut` (`order_id`, `status: "PLACED"`, `items[]`, `subtotal_inr`, `delivery_fee_inr`, `total_inr`, `eta_mins`, `placed_at`, `updated_at`) |
| `GET /api/orders` | Bearer | — | `200` `{ items: OrderOut[], total }` |
| `GET /api/orders/{order_id}` | Bearer | — | `200` `TrackOrderOut` (adds `remaining_eta_mins` and `timeline: [{ status, note, timestamp }]`) |
| `POST /api/orders/{order_id}/cancel` | Bearer | `{ reason? }` | `200` `CancelOrderOut` (`status: "CANCELLED"`). Succeeds only in `PLACED` or `ACCEPTED`; returns `409 ORDER_NOT_CANCELLABLE` once `PREPARING+` |
| `GET /api/orders/{order_id}/events` | Bearer | — | `text/event-stream` (`status_update`, `heartbeat`). Ownership verified before stream opens |

### Conversational Chat (`chat.py`)
| Method & Path | Auth | Request Body | Response |
|---|---|---|---|
| `POST /api/chat` | Bearer | `{ conversation_id?, message (1..4000 chars) }` | `text/event-stream` (see Section 3) |
| `GET /api/chat/{conversation_id}` | Bearer | — | `200` `{ conversation_id, title, messages: [{ id, role, content, tool_traces, usage_meta, created_at }] }` |

### Group Orders (`group.py`)
| Method & Path | Auth | Request Body | Response |
|---|---|---|---|
| `POST /api/group-sessions` | Bearer (Host) | — | `200` `GroupSessionHostOut` (`code`, `share_url`, `participants[]`, `combined_allergens[]`, `cart`, `per_person_split[]`) |
| `GET /api/group-sessions/{code}` | Public | — | `200` `GroupSessionPublicOut` (works after order placement to serve live `placed_order` + `per_person_split[]`) |
| `GET /api/group-sessions/{code}/menu/{restaurant_id}` | Public | Query: `participant_name?` | `200` `GroupMenuOut` (`safe_dishes[]`, `blocked_dishes[]`, `blocked_count`, `combined_allergens[]`) |
| `POST /api/group-sessions/{code}/join` | Public | `{ display_name, diet, allergens[] }` | `200` `GroupSessionPublicOut` |
| `POST /api/group-sessions/{code}/items` | Public | `{ participant_name, restaurant_id, dish_id, quantity (1..50), clear_other_restaurant? }` | `200` `GroupSessionPublicOut` (enforces participant diet + table-wide allergen union) |
| `PATCH /api/group-sessions/{code}/items/{item_id}` | Public | `{ participant_name, quantity (0..50) }` | `200` `GroupSessionPublicOut`. Returns `403 FORBIDDEN` if editing another member's item |
| `DELETE /api/group-sessions/{code}` | Bearer (Host) | — | `200` session closed |

### Weather & Meal-Slot Context (`recommendations.py`)
| Method & Path | Auth | Response |
|---|---|---|
| `GET /api/recommendations/context` | Bearer | `200` `{ city, temp_c, condition, meal_slot, badge_text, suggestion_prompt }` (30-min city cache via Open-Meteo; graceful fallback on failure) |

---

## 3. Server-Sent Events (SSE)

Both SSE endpoints send `Cache-Control: no-cache`, `Connection: keep-alive`, and `X-Accel-Buffering: no`. Because browser `EventSource` cannot send `Authorization` headers, the frontend consumes them via `fetch()` + `ReadableStream` (`frontend/src/api/sse.ts`).

### `POST /api/chat` Events
| Event | Payload | When Emitted |
|---|---|---|
| `session` | `{ conversation_id }` | Immediately after conversation lookup/creation |
| `tool_start` | `{ tool, args }` | Before `mcp_tool_executor` invokes an MCP tool |
| `tool_end` | `{ tool, args, latency_ms, status, injections_sanitized, error }` | After tool finishes (`status`: `"ok"`, `"blocked"`, or `"error"`). Also emitted with `latency_ms: 0` when `confirmation_gate` blocks `place_order` |
| `token` | `{ delta }` | Streamed assistant prose after `thinking_filter.py` strips `<thinking>...</thinking>` |
| `cart_updated` | `{ cart: CartOut }` | After `add_to_cart` or `place_order` (resets cart to empty) |
| `preview_ready` | `OrderPreviewOut` | After `preview_order` succeeds |
| `order_placed` | `{ order_id, status, restaurant_name, total_inr, eta_mins }` | After `place_order` commits |
| `done` | `{ conversation_id, usage }` | End of turn (includes token counts, est. USD cost, `injections_sanitized`) |
| `error` | `{ code, message }` | Context load error (`CONTEXT_LOAD_ERROR`), agent error (`AGENT_ERROR`), or stream error (`STREAM_ERROR`) |

### `GET /api/orders/{order_id}/events` Events
| Event | Payload | When Emitted |
|---|---|---|
| `status_update` | `{ order_id, status, remaining_eta_mins, timeline[] }` | Initial snapshot on connect, and every status transition published by `order_simulator` (`ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, or `CANCELLED`). Stream closes after terminal statuses |
| `heartbeat` | `{ order_id }` | Every 15 seconds while awaiting the next transition |

---

## 4. MCP Server Tools (`POST /mcp`)

Mounted LAST in `backend/app/main.py` via `app.mount("/", create_mcp_asgi_app())` using `MCPServer("twiggy-genie")` (`stateless_http=True, json_response=True`). Protocol headers: `Authorization: Bearer <token>`, `Accept: application/json, text/event-stream`, `Content-Type: application/json`.

| Tool Name | Exact Parameters (Defaults) | Return Shape | Behavior & Notes |
|---|---|---|---|
| `search_restaurants` | `query: str \| None = None`, `cuisine: str \| None = None`, `diet: str \| None = None`, `max_price: int \| None = None`, `min_rating: float \| None = None`, `max_eta_mins: int \| None = None`, `min_spice: int \| None = None`, `sort_by: str = "eta"`, `limit: int = 8` | `SearchRestaurantsOut` (`city`, `count`, `applied_guardrails`, `restaurants[]` with `sample_dishes[]` & `description_sanitized` wrapped in `<untrusted_catalog_data>`, `blocked_by_allergens`, `blocked_by_diet`, `blocked_reason`, `unavailable_reason`, `available_cuisines_in_city`, `fallback_note`, `hint`) | Reads in-memory static catalog cache (<25 ms warm). 3-way zero-result classification distinguishes missing city cuisine from guardrail blocks vs. overly strict filters, plus multi-word query token fallback. |
| `get_menu` | `restaurant_id: str`, `max_price: int \| None = None`, `min_spice: int \| None = None`, `max_spice: int \| None = None`, `search_term: str \| None = None`, `include_blocked: bool = False` | `MenuOut` (`restaurant` with wrapped sanitized description, `safe_dishes[]`, `blocked_count`) | Deduplicates exact `(name, price)` pairs keeping highest-rated `dish_id`. Rejects closed restaurants (`RESTAURANT_CLOSED`). |
| `add_to_cart` | `restaurant_id: str`, `dish_id: str`, `quantity: int = 1`, `mode: str = "increment"`, `clear_other_restaurant: bool = False` | `{ status: "UPDATED", cart: CartOut }` | `quantity` must be `0..50` (negative forbidden). Reduce qty via `mode="set", quantity=1`; remove via `mode="set", quantity=0`. Enforces `is_open`, diet, and allergens. Invalidates active confirmations. |
| `view_cart` | *(none)* | `CartOut` | Returns live items (including `added_by_name` for group orders), subtotal, delivery fee, total, ETA, and `requires_high_value_reconfirm` / `high_value_warning` when `total_inr > 2000`. |
| `preview_order` | `delivery_address: str \| None = None` | `OrderPreviewOut` | Re-validates non-empty cart, `is_open`, diet, and allergens (group-scoped when applicable). Mints `conf_<48 hex>` with SHA-256 `cart_hash` and 5-minute TTL. |
| `place_order` | `confirmation_id: str`, `confirm_high_value: bool = False` | `OrderOut` | Atomic `SELECT ... FOR UPDATE` transaction. Verifies ownership, unused, unexpired, live `cart_hash` match, `is_open`, guardrails, and `confirm_high_value=True` if `total_inr > 2000`. |
| `track_order` | `order_id: str` | `TrackOrderOut` | User-scoped status, itemized snapshot, append-only `timeline`, and `remaining_eta_mins`. |
| `cancel_order` | `order_id: str`, `reason: str \| None = None` | `CancelOrderOut` | Locks `orders` row (`SELECT ... FOR UPDATE`). Succeeds only while `status IN ('PLACED', 'ACCEPTED')`. |

---

## 5. Error Codes Reference

All domain error codes raised by `backend/app/services/` and returned either in the REST `error.code` envelope or as a JSON `ToolError` string from `/mcp`:

| Code | Trigger |
|---|---|
| `UNAUTHORIZED` / `INVALID_CREDENTIALS` / `EMAIL_EXISTS` | Missing/invalid Bearer token, wrong login password, or duplicate signup email |
| `FORBIDDEN` | Guest attempting to modify/remove another member's item in a group cart (`403`) |
| `RESTAURANT_NOT_FOUND` / `DISH_NOT_FOUND` / `ORDER_NOT_FOUND` | Unknown ID or order not owned by caller |
| `RESTAURANT_CLOSED` | Attempt to read menu, add to cart, preview, or place from a closed restaurant (`R013`, `R026`, `R039`, `R052`, `R065`, `R078`, `R091`, `R104`, `R117`) |
| `GUARDRAIL_DIET_VIOLATION` | Dish violates caller's diet (`jain < veg < eggetarian < nonveg`) or group participant's diet |
| `GUARDRAIL_ALLERGEN_CONFLICT` | Dish contains caller's normalized allergen (catalog field OR dish-name keyword scan) |
| `GUARDRAIL_GROUP_ALLERGEN_CONFLICT` | Dish in a group session contains an allergen belonging to the host or any joined participant |
| `CART_EMPTY` | `preview_order` called with 0 items in cart |
| `CART_RESTAURANT_CONFLICT` | Adding from a different restaurant without `clear_other_restaurant=True` (includes `friend_items_count` & `friend_names` when group items exist) |
| `CONFIRMATION_NOT_FOUND` / `CONFIRMATION_FORBIDDEN` | Unknown/forged `confirmation_id` (`404`) or belonging to another user (`403`) |
| `CONFIRMATION_EXPIRED` / `CONFIRMATION_ALREADY_USED` | Token past 5-min TTL or already consumed by an earlier `place_order` |
| `CONFIRMATION_STALE_CART` | Cart mutated after `preview_order` (live `cart_hash` mismatch, `409`) |
| `HIGH_VALUE_RECONFIRM_REQUIRED` | `total_inr > 2000` and `confirm_high_value` is `False` |
| `ORDER_NOT_CANCELLABLE` | Attempt to cancel once status reached `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, or `CANCELLED` (`409`) |
| `GROUP_SESSION_NOT_FOUND` / `GROUP_SESSION_EXPIRED` / `GROUP_PARTICIPANT_NOT_FOUND` | Missing, expired/inactive, or unjoined group order code/participant |
| `CONVERSATION_NOT_FOUND` / `CONVERSATION_FORBIDDEN` | Unknown `conversation_id` or belonging to another user |
| `DATABASE_UNAVAILABLE` | `PoolTimeout`, `PoolClosed`, or `psycopg.OperationalError` (`503`) |
