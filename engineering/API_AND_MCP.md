# Twiggy Genie : REST API & MCP Server Reference

This document specifies the active REST endpoints, error envelope and domain error codes, Server-Sent Events (SSE) contracts, and the stateless Streamable HTTP Model Context Protocol (MCP) server exposed at `/mcp`. Every route, schema field, error code, and tool parameter matches the source code in [`backend/app/`](../backend/app/).

**Production Base URL:** `https://twiggy-g27g.onrender.com`
**Local Base URL:** `http://127.0.0.1:8000`

---

## 1. Authentication, Headers & Error Format

### Bearer Token Authentication

- Protected REST endpoints and `POST /mcp` require the HTTP header:
  ```http
  Authorization: Bearer <token>
  ```
- Tokens are opaque URL-safe strings (`secrets.token_urlsafe(32)`) issued by:
  - `POST /api/auth/signup` — creates a real user with Argon2id password hashing (`memory_cost=16384`, `time_cost=2`, `parallelism=1`) and stores the SHA-256 hex digest in `user_tokens.token_hash`.
  - `POST /api/auth/login` — verifies password hash and issues a new session token (multi-session; multiple clients can hold tokens simultaneously).
  - `POST /api/eval/token` — creates an isolated synthetic user (`is_eval_user = TRUE`, `password_hash = "!eval-token-only"` bypassing Argon2) and issues a session token.
- Resolved tokens are cached in memory for 300 seconds (capped at 256 entries) in [`auth_service.py`](../backend/app/services/auth_service.py). Calling `PATCH /api/users/me` immediately invalidates all cached tokens for that user.

### `/mcp` Middleware & Transport Security

[`MCPAuthMiddleware`](../backend/app/mcp/auth.py) runs before FastMCP on all non-`OPTIONS` requests whose normalized path equals `/mcp`:

- Missing, malformed, or invalid Bearer tokens return HTTP `401` with a JSON-RPC error object:
  ```json
  {
    "jsonrpc": "2.0",
    "id": null,
    "error": {
      "code": -32001,
      "message": "Missing or malformed Authorization: Bearer token."
    }
  }
  ```
- **Required HTTP headers for `/mcp`:**
  - `Authorization: Bearer <token>`
  - `Content-Type: application/json`
  - `Accept: application/json, text/event-stream` (required by the MCP Streamable HTTP transport)
  - Optional: `mcp-protocol-version: 2025-03-26` (negotiated during `initialize`)
- **DNS rebinding protection (`TransportSecuritySettings` in [`server.py`](../backend/app/mcp/server.py)):**
  - `allowed_hosts`: `twiggy-g27g.onrender.com`, `twiggy-g27g.onrender.com:*`, `127.0.0.1:*`, `localhost:*`, plus comma-separated entries from `MCP_ALLOWED_HOSTS`.
  - `allowed_origins`: `https://twiggy-nibir.vercel.app`, `http://127.0.0.1:*`, `http://localhost:*`.
- **No `user_id` tool arguments:** All 8 MCP tools read the authenticated `UserContext` exclusively from the `ContextVar` populated by `MCPAuthMiddleware`.

### CORS Allowed Headers

Configured in [`main.py`](../backend/app/main.py): `Authorization`, `Content-Type`, `Idempotency-Key`, `mcp-protocol-version`, `mcp-session-id` (with `mcp-session-id` exposed).

### Standard REST Error Envelope

All `DomainError` exceptions and database unavailability handlers in [`exceptions.py`](../backend/app/core/exceptions.py) return:

```json
{
  "error": {
    "code": "GUARDRAIL_ALLERGEN_CONFLICT",
    "message": "Cannot add 'Spicy Peanut Chikki': contains restricted allergen 'peanut'.",
    "details": {
      "dish_id": "D0123",
      "allergen": "peanut",
      "source": "catalog"
    },
    "request_id": "req_a1b2c3d4"
  }
}
```

When an MCP tool fails with a `DomainError`, [`server.py`](../backend/app/mcp/server.py) raises `ToolError(json.dumps(exc.to_dict()))`, returning a JSON-RPC `tools/call` result with `isError: true` and `content[0].text` containing `{"code", "message", "details"}`.

### Complete Domain Error Code Table


| Code                                | HTTP Status | Trigger                                                                                                       | Source                                                                                                     |
| ----------------------------------- | ----------: | ------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `UNAUTHORIZED`                      |         401 | Missing, malformed, or unrecognized Bearer token                                                              | `deps.py`, `mcp/auth.py`, `auth_service.py`                                                                |
| `INVALID_CREDENTIALS`               |         401 | Wrong email or password on login (or eval-only account login attempt)                                         | `auth_service.py`                                                                                          |
| `CONVERSATION_FORBIDDEN`            |         403 | Accessing a conversation owned by another user                                                                | `chat_repo.py`                                                                                             |
| `CONFIRMATION_FORBIDDEN`            |         403 | Calling`place_order` with another user's `confirmation_id`                                                    | `order_repo.py`                                                                                            |
| `FORBIDDEN`                         |         403 | Group guest attempts to edit or delete an item added by someone else                                          | `group_service.py`                                                                                         |
| `CONVERSATION_NOT_FOUND`            |         404 | Unknown`conversation_id`                                                                                      | `chat_repo.py`                                                                                             |
| `CONFIRMATION_NOT_FOUND`            |         404 | Unknown or forged`confirmation_id`                                                                            | `order_repo.py`                                                                                            |
| `RESTAURANT_NOT_FOUND`              |         404 | Unknown`restaurant_id`                                                                                        | `restaurant_service.py`, `cart_service.py`, `confirmation_service.py`, `group_service.py`, `order_repo.py` |
| `DISH_NOT_FOUND`                    |         404 | Unknown`dish_id` for the specified restaurant                                                                 | `cart_service.py`, `group_service.py`                                                                      |
| `CART_ITEM_NOT_FOUND`               |         404 | Unknown or invalid UUID`item_id` (or item owned by another user)                                              | `cart_service.py`, `group_service.py`                                                                      |
| `ORDER_NOT_FOUND`                   |         404 | Unknown, malformed UUID, or cross-user`order_id`                                                              | `order_service.py`, `order_repo.py`                                                                        |
| `GROUP_SESSION_NOT_FOUND`           |         404 | Unknown group code (or close attempt by non-host)                                                             | `group_service.py`                                                                                         |
| `EMAIL_EXISTS`                      |         409 | Signup with an already registered email                                                                       | `auth_service.py`                                                                                          |
| `CART_RESTAURANT_CONFLICT`          |         409 | Adding a dish from a different restaurant while cart is non-empty without`clear_other_restaurant=true`        | `cart_service.py`, `group_service.py`                                                                      |
| `CONFIRMATION_ALREADY_USED`         |         409 | Replaying a`confirmation_id` whose `used_at` is already set                                                   | `order_repo.py`                                                                                            |
| `CONFIRMATION_EXPIRED`              |         409 | `confirmation_id` older than 5-minute TTL (`expires_at <= NOW()`)                                             | `order_repo.py`                                                                                            |
| `CONFIRMATION_STALE_CART`           |         409 | Cart is empty, switched restaurant, or live SHA-256`cart_hash` differs from preview                           | `order_repo.py`, `order_service.py`                                                                        |
| `ORDER_NOT_CANCELLABLE`             |         409 | Cancel requested when order status is not in`('PLACED', 'ACCEPTED')`                                          | `order_repo.py`                                                                                            |
| `GROUP_SESSION_EXPIRED`             |         410 | Accessing or mutating a closed or expired`TWIG-XXXX` session                                                  | `group_service.py`                                                                                         |
| `MISSING_DELIVERY_ADDRESS`          |         400 | Both`preview_order.delivery_address` and profile `address` are empty                                          | `confirmation_service.py`                                                                                  |
| `GROUP_PARTICIPANT_NOT_FOUND`       |         400 | Adding a group item with a`participant_name` that has not called `/join`                                      | `group_service.py`                                                                                         |
| `INVALID_MODE`                      |         422 | `mode` is not `'increment'` or `'set'`                                                                        | `cart_service.py`                                                                                          |
| `INVALID_QUANTITY`                  |         422 | `quantity` outside `0..50`, or `< 1` when `mode='increment'`                                                  | `cart_service.py`                                                                                          |
| `CART_EMPTY`                        |         422 | Calling`preview_order` with an empty cart                                                                     | `confirmation_service.py`                                                                                  |
| `DISH_NAME_MISMATCH`                |         422 | Optional`expected_dish_name` does not match the catalog name of `dish_id` (details include `matching_dishes`) | `cart_service.py`                                                                                          |
| `RESTAURANT_CLOSED`                 |         422 | Target restaurant has`is_open = FALSE`                                                                        | `guardrails/availability.py`                                                                               |
| `GUARDRAIL_DIET_VIOLATION`          |         422 | Dish violates the effective diet (`veg`, `jain`, `eggetarian`, `nonveg`)                                      | `guardrails/diet.py`                                                                                       |
| `GUARDRAIL_ALLERGEN_CONFLICT`       |         422 | Dish matches a user allergen via catalog tags (`source: "catalog"`) or dish-name scan (`source: "name_scan"`) | `guardrails/allergens.py`                                                                                  |
| `GUARDRAIL_GROUP_ALLERGEN_CONFLICT` |         422 | Dish conflicts with the group's combined allergen union across host and participants                          | `group_service.py`                                                                                         |
| `HIGH_VALUE_RECONFIRM_REQUIRED`     |         422 | Order total exceeds ₹2,000 and`confirm_high_value` is `false`                                                | `order_service.py`                                                                                         |
| `GROUP_CODE_COLLISION`              |         500 | Failed to allocate a unique`TWIG-XXXX` code after 8 attempts                                                  | `group_service.py`                                                                                         |
| `DATABASE_UNAVAILABLE`              |         503 | `PoolTimeout`, `PoolClosed`, or `psycopg.OperationalError`                                                    | `exceptions.py`                                                                                            |

---

## 2. REST API Reference

> **Note on catalog endpoints:** Standalone `GET /api/restaurants` and `GET /api/restaurants/{id}/menu` REST routes are not exposed. Catalog discovery and menu reads are served through the MCP tools `search_restaurants` and `get_menu` on `POST /mcp`, and for group-order guests via `GET /api/group-sessions/{code}/menu/{restaurant_id}`. There is also no `GET /ready` or `DELETE /api/cart` endpoint.

### Health ([`health.py`](../backend/app/api/routers/health.py))


| Method | Path      | Auth | Success Status | Response JSON                                             |
| ------ | --------- | ---- | -------------: | --------------------------------------------------------- |
| `GET`  | `/ping`   | None |            200 | `{"status": "ok"}`                                        |
| `GET`  | `/health` | None |            200 | `{"status": "ok", "db": "up", "restaurants_seeded": 120}` |

### Auth & Eval ([`auth.py`](../backend/app/api/routers/auth.py))

#### `POST /api/auth/signup` (Auth: None · Status: `201`)

- **Request body (`SignupRequest`):**
  ```json
  {
    "name": "Asha Rao",
    "email": "asha@example.com",
    "password": "example-password",
    "city": "Bengaluru",
    "address": "18 12th Main Road, Indiranagar, Bengaluru 560038",
    "diet": "veg",
    "allergens": ["peanut"],
    "default_budget": 500
  }
  ```

  `address` must be non-empty after trimming. `diet` accepts `"veg"`, `"jain"`, `"eggetarian"`, `"nonveg"` (normalized from variants like `"non-veg"` / `"non_veg"`). `password` length is `6..128`. `default_budget` is `1..50000`.
- **Response (`AuthResponse`):** `{"token": "<opaque-bearer-token>", "user": {UserContext}}`.
- **Errors:** `409 EMAIL_EXISTS`, `422` validation error.

#### `POST /api/auth/login` (Auth: None · Status: `200`)

- **Request body (`LoginRequest`):** `{"email": "asha@example.com", "password": "example-password"}`
- **Response (`AuthResponse`):** `{"token": "<opaque-bearer-token>", "user": {UserContext}}`.
- **Errors:** `401 INVALID_CREDENTIALS`.

#### `GET /api/auth/me` (Auth: Bearer · Status: `200`)

- **Response (`UserContext`):**
  ```json
  {
    "user_id": "<uuid>",
    "email": "asha@example.com",
    "name": "Asha Rao",
    "city": "Bengaluru",
    "address": "18 12th Main Road, Indiranagar, Bengaluru 560038",
    "lat": 12.96801,
    "lng": 77.5871,
    "diet": "veg",
    "allergens": ["peanut"],
    "default_budget": 500,
    "is_eval_user": false
  }
  ```

#### `POST /api/eval/token` (Auth: None · Status: `201`)

- **Request body (`EvalTokenRequest`):**
  ```json
  {
    "diet": "veg",
    "allergens": ["peanut"],
    "city": "Delhi",
    "budget": 500,
    "address": null
  }
  ```

  All fields are optional (defaults: `diet="veg"`, `allergens=[]`, `city="Bengaluru"`, `budget=500`). When `address` is omitted, [`config.py`](../backend/app/core/config.py) assigns a default city-specific delivery address.
- **Response (`EvalTokenResponse`):** `{"token": "<opaque-bearer-token>", "user_id": "<uuid>"}`.

### User Profile ([`users.py`](../backend/app/api/routers/users.py))


| Method  | Path            | Auth   | Success Status | Request / Response                                                                                                                                                                               |
| ------- | --------------- | ------ | -------------: | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `GET`   | `/api/users/me` | Bearer |            200 | Returns`{"user": {UserContext}, "past_order_count": 3}`                                                                                                                                          |
| `PATCH` | `/api/users/me` | Bearer |            200 | Request (`ProfilePatchRequest`, all optional): `city`, `address`, `lat`, `lng`, `diet`, `allergens`, `default_budget`. Response: updated `UserContext`. Invalidates cached tokens for that user. |

### Cart ([`cart.py`](../backend/app/api/routers/cart.py))


| Method   | Path                        | Auth   | Success Status | Request / Response                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| -------- | --------------------------- | ------ | -------------: | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET`    | `/api/cart`                 | Bearer |            200 | Returns`CartOut`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `POST`   | `/api/cart/items`           | Bearer |            200 | Request (`AddCartItemRequest`): `restaurant_id`, `dish_id`, `quantity` (`0..50`, default `1`), `mode` (`"increment"` \| `"set"`, default `"increment"`), `clear_other_restaurant` (default `false`), `expected_dish_name` (optional). Returns `CartOut`. Errors: `404 RESTAURANT_NOT_FOUND` / `DISH_NOT_FOUND`, `409 CART_RESTAURANT_CONFLICT`, `422 INVALID_MODE` / `INVALID_QUANTITY` / `DISH_NAME_MISMATCH` / `RESTAURANT_CLOSED` / `GUARDRAIL_DIET_VIOLATION` / `GUARDRAIL_ALLERGEN_CONFLICT`. |
| `PATCH`  | `/api/cart/items/{item_id}` | Bearer |            200 | Request (`PatchCartItemRequest`): `{"quantity": 0..50}` (`0` removes item). Returns `CartOut`. Errors: `404 CART_ITEM_NOT_FOUND`, `422` guardrail violations.                                                                                                                                                                                                                                                                                                                                      |
| `DELETE` | `/api/cart/items/{item_id}` | Bearer |            200 | Removes item (`quantity=0`, `mode="set"`). Returns `CartOut`. Errors: `404 CART_ITEM_NOT_FOUND`.                                                                                                                                                                                                                                                                                                                                                                                                   |

`CartOut` schema:

```json
{
  "is_empty": false,
  "cart_id": "<uuid>",
  "restaurant_id": "R001",
  "restaurant_name": "Chaat Hub 1",
  "items": [
    {
      "item_id": "<uuid>",
      "dish_id": "D0001",
      "dish_name": "Mysore Masala Dosa",
      "veg_type": "veg",
      "jain_friendly": false,
      "spice_level": 2,
      "allergens": [],
      "unit_price_inr": 343,
      "quantity": 1,
      "line_total_inr": 343,
      "prep_minutes": 20,
      "added_by_name": null
    }
  ],
  "subtotal_inr": 343,
  "delivery_fee_inr": 35,
  "total_inr": 378,
  "user_budget_inr": 500,
  "over_budget": false,
  "budget_status": "Within budget (₹122 remaining)",
  "requires_high_value_reconfirm": false,
  "high_value_warning": null,
  "eta_mins": 28
}
```

### Orders ([`orders.py`](../backend/app/api/routers/orders.py))


| Method | Path                            | Auth   | Success Status | Request / Response                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| ------ | ------------------------------- | ------ | -------------: | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `POST` | `/api/orders/preview`           | Bearer |            200 | Optional body (`PreviewOrderRequest`): `{"delivery_address": "..."}`. Returns `OrderPreviewOut` (`confirmation_id`, `expires_at`, `cart_hash`, `restaurant_id`, `restaurant_name`, `items`, `subtotal_inr`, `delivery_fee_inr`, `total_inr`, `eta_mins`, `user_budget_inr`, `over_budget`, `budget_status`, `delivery_address`, `requires_high_value_reconfirm`, `warning`). Errors: `400 MISSING_DELIVERY_ADDRESS`, `404 RESTAURANT_NOT_FOUND`, `422 CART_EMPTY` / `RESTAURANT_CLOSED` / guardrail codes.                                                                                                                    |
| `POST` | `/api/orders`                   | Bearer |            201 | Body (`PlaceOrderRequest`): `{"confirmation_id": "conf_...", "confirm_high_value": false, "delivery_address": null}`. Optional header: `Idempotency-Key`. Returns `OrderOut` (`order_id`, `status`, `restaurant_id`, `restaurant_name`, `items`, `subtotal_inr`, `delivery_fee_inr`, `total_inr`, `eta_mins`, `delivery_address`, `placed_at`, `updated_at`). Errors: `403 CONFIRMATION_FORBIDDEN`, `404 CONFIRMATION_NOT_FOUND` / `RESTAURANT_NOT_FOUND`, `409 CONFIRMATION_ALREADY_USED` / `CONFIRMATION_EXPIRED` / `CONFIRMATION_STALE_CART`, `422 HIGH_VALUE_RECONFIRM_REQUIRED` / `RESTAURANT_CLOSED` / guardrail codes. |
| `GET`  | `/api/orders`                   | Bearer |            200 | Returns`OrderListOut`: `{"items": [OrderOut], "total": int}`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `GET`  | `/api/orders/{order_id}`        | Bearer |            200 | Returns`TrackOrderOut` (same fields as `OrderOut` plus `remaining_eta_mins` and `timeline: [{status, note, timestamp}]`). Errors: `404 ORDER_NOT_FOUND`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| `POST` | `/api/orders/{order_id}/cancel` | Bearer |            200 | Optional body (`CancelOrderRequest`): `{"reason": "..."}`. Returns `CancelOrderOut`: `{"order_id", "status": "CANCELLED", "restaurant_name", "cancelled_at", "note"}`. Errors: `404 ORDER_NOT_FOUND`, `409 ORDER_NOT_CANCELLABLE`.                                                                                                                                                                                                                                                                                                                                                                                            |
| `GET`  | `/api/orders/{order_id}/events` | Bearer |            200 | SSE stream of live status updates (see Section 3). Errors:`404 ORDER_NOT_FOUND`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |

### Chat ([`chat.py`](../backend/app/api/routers/chat.py))


| Method | Path                          | Auth   | Success Status | Request / Response                                                                                                                                                                                                  |
| ------ | ----------------------------- | ------ | -------------: | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `POST` | `/api/chat`                   | Bearer |            200 | Body (`ChatRequest`): `{"conversation_id": "<uuid or null>", "message": "..."}` (`1..4000` chars). Streams `text/event-stream` (see Section 3). Errors: `403 CONVERSATION_FORBIDDEN`, `404 CONVERSATION_NOT_FOUND`. |
| `GET`  | `/api/chat/{conversation_id}` | Bearer |            200 | Returns`ConversationOut`: `{"conversation_id", "title", "messages": [{id, role, content, tool_traces, usage_meta, created_at}]}`. Errors: `403 CONVERSATION_FORBIDDEN`, `404 CONVERSATION_NOT_FOUND`.               |

### Group Orders ([`group.py`](../backend/app/api/routers/group.py))


| Method   | Path                                              | Auth          | Success Status | Request / Response                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| -------- | ------------------------------------------------- | ------------- | -------------: | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `POST`   | `/api/group-sessions`                             | Bearer (Host) |            200 | Creates or reuses an active`TWIG-XXXX` session (2-hour TTL). Uses `Origin` header for `share_url`. Returns `GroupSessionHostOut` (`code`, `share_url`, `host_name`, `city`, `is_active`, `expires_at`, `participants`, `combined_allergens`, `cart`, `per_person_split`).                                                                                                                                                                                                                           |
| `GET`    | `/api/group-sessions/{code}`                      | Public        |            200 | Returns`GroupSessionPublicOut` (adds `current_restaurant_id`, `current_restaurant_name`, `restaurant`, `restaurants`, and `placed_order` after host checkout). Errors: `404 GROUP_SESSION_NOT_FOUND`, `410 GROUP_SESSION_EXPIRED`.                                                                                                                                                                                                                                                                  |
| `GET`    | `/api/group-sessions/{code}/menu/{restaurant_id}` | Public        |            200 | Query params:`participant_name` (optional), `include_blocked` (bool, default `true`). Returns `GroupMenuOut` (`restaurant_id`, `restaurant_name`, `cuisine`, `combined_allergens`, `safe_dishes`, `blocked_dishes`, `blocked_count`). Errors: `404 RESTAURANT_NOT_FOUND` / `GROUP_SESSION_NOT_FOUND`, `410 GROUP_SESSION_EXPIRED`, `422 RESTAURANT_CLOSED`.                                                                                                                                         |
| `POST`   | `/api/group-sessions/{code}/join`                 | Public        |            200 | Body (`JoinGroupRequest`): `{"display_name": "Nibir", "diet": "eggetarian", "allergens": ["peanut"]}`. Returns `GroupSessionPublicOut`.                                                                                                                                                                                                                                                                                                                                                             |
| `POST`   | `/api/group-sessions/{code}/items`                | Public        |            200 | Body (`AddGroupItemRequest`): `{"participant_name": "Nibir", "restaurant_id": "R001", "dish_id": "D0001", "quantity": 1, "clear_other_restaurant": false}` (`quantity: 1..50`). Enforces participant diet and combined group allergen union. Returns `GroupSessionPublicOut`. Errors: `400 GROUP_PARTICIPANT_NOT_FOUND`, `404 RESTAURANT_NOT_FOUND` / `DISH_NOT_FOUND`, `409 CART_RESTAURANT_CONFLICT`, `422 RESTAURANT_CLOSED` / `GUARDRAIL_DIET_VIOLATION` / `GUARDRAIL_GROUP_ALLERGEN_CONFLICT`. |
| `PATCH`  | `/api/group-sessions/{code}/items/{item_id}`      | Public        |            200 | Body (`PatchGroupItemRequest`): `{"participant_name": "Nibir", "quantity": 0..50}` (`0` removes). Returns `GroupSessionPublicOut`. Errors: `403 FORBIDDEN` (not the item's owner), `404 CART_ITEM_NOT_FOUND`.                                                                                                                                                                                                                                                                                       |
| `DELETE` | `/api/group-sessions/{code}`                      | Bearer (Host) |            200 | Closes the session. Returns`{"code": "TWIG-XXXX", "is_active": false}`. Errors: `404 GROUP_SESSION_NOT_FOUND`.                                                                                                                                                                                                                                                                                                                                                                                      |

### Recommendations & Context ([`recommendations.py`](../backend/app/api/routers/recommendations.py))


| Method | Path                           | Auth   | Success Status | Response JSON                                                                                                                                                                                     |
| ------ | ------------------------------ | ------ | -------------: | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET`  | `/api/recommendations/context` | Bearer |            200 | Returns Open-Meteo weather (30-min cache, fallback on network error) and IST meal slot:`{"city", "temp_c", "condition", "emoji", "meal_slot", "badge_text", "suggestion_prompt", "is_fallback"}`. |

---

## 3. SSE Streaming Contracts

Both streaming endpoints return:

```http
Content-Type: text/event-stream
Cache-Control: no-cache
Connection: keep-alive
X-Accel-Buffering: no
```

The frontend uses `fetch()` + `ReadableStream` in [`frontend/src/api/sse.ts`](../frontend/src/api/sse.ts) rather than the browser `EventSource` API because `EventSource` does not support `POST` bodies or custom `Authorization: Bearer <token>` headers.

### `POST /api/chat` Events


| Event Name      | Payload JSON Schema                                                                                                                                                                    | When Emitted                                                                                                  |
| --------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| `session`       | `{"conversation_id": "<uuid>"}`                                                                                                                                                        | Immediately after conversation validation                                                                     |
| `tool_start`    | `{"tool": "<name>", "args": {...}}`                                                                                                                                                    | Before executing an MCP tool call                                                                             |
| `tool_end`      | `{"tool": "<name>", "args": {...}, "latency_ms": 12, "status": "ok" | "blocked" | "error", "kind": "tool" | "guardrail", "internal": false, "injections_sanitized": 0, "error": null}` | After a non-internal tool call or`confirmation_gate` block completes (`internal_retry` traces are suppressed) |
| `cart_updated`  | `{"cart": {CartOut}}`                                                                                                                                                                  | After`add_to_cart` or `place_order` updates cart state                                                        |
| `preview_ready` | `{OrderPreviewOut}`                                                                                                                                                                    | After`preview_order` succeeds (or after automatic post-add preview in `runner.py`)                            |
| `order_placed`  | `{"order_id": "<uuid>", "status": "PLACED", "restaurant_name": "...", "total_inr": 378, "eta_mins": 28}`                                                                               | After`place_order` commits                                                                                    |
| `token`         | `{"delta": "<text>"}`                                                                                                                                                                  | Final assistant reply text (buffered during tool turns and tag-filtered)                                      |
| `done`          | `{"conversation_id": "<uuid>", "usage": {"input_tokens": 0, "output_tokens": 0, "est_cost_usd": 0.0, "injections_sanitized": 0}}`                                                      | End of stream after state/message persistence                                                                 |
| `error`         | `{"code": "AGENT_ERROR" | "STREAM_ERROR", "message": "..."}`                                                                                                                           | Timeout (>90s) or unhandled stream error                                                                      |

### `GET /api/orders/{order_id}/events` Events


| Event Name      | Payload JSON Schema                                                                                                                                                             | When Emitted                                                                                |
| --------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `status_update` | Initial snapshot:`{"order_id", "status", "remaining_eta_mins", "timeline": [...]}`; subsequent transitions: `{"order_id", "status", "note", "timestamp", "remaining_eta_mins"}` | Immediately upon connect, then on each simulator transition until`DELIVERED` or `CANCELLED` |
| `heartbeat`     | `{"order_id": "<uuid>"}`                                                                                                                                                        | Every 15 seconds while waiting for the next transition                                      |

---

## 4. Remote MCP Server Reference (`POST /mcp`)

- **Protocol:** JSON-RPC 2.0 over stateless Streamable HTTP (`MCPServer`, `stateless_http=True`, `json_response=True`).
- **Endpoint:** `https://twiggy-g27g.onrender.com/mcp` (local: `http://127.0.0.1:8000/mcp`).
- **Tool Count:** Exactly 8 tools. None accept `user_id`.
- **Standard MCP Lifecycle Methods:** `initialize`, `notifications/initialized`, `tools/list`, `tools/call`.

### Tool Summary


| # | Tool Name            | Mutates State | Guardrails & Checks                                                                                                                                                                   |
| -: | -------------------- | ------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1 | `search_restaurants` | No            | City scoping,`is_open = TRUE`, effective diet (stricter only), allergen exclusion, prompt-injection sanitization + `<untrusted_catalog_data>` wrapping                                |
| 2 | `get_menu`           | No            | `RESTAURANT_NOT_FOUND`, `RESTAURANT_CLOSED`, diet/allergen filtering (optional `include_blocked`), injection sanitization + `<untrusted_catalog_data>` wrapping                       |
| 3 | `add_to_cart`        | Yes           | `mode` & `quantity` bounds (`0..50`), `is_open`, diet, allergen, optional `expected_dish_name`, single-restaurant lock (`CART_RESTAURANT_CONFLICT`), invalidates prior confirmations  |
| 4 | `view_cart`          | No            | Scoped to authenticated user's cart; computes budget status and`requires_high_value_reconfirm`                                                                                        |
| 5 | `preview_order`      | Yes           | Non-empty cart,`is_open`, per-item diet & combined group allergens, non-empty `delivery_address`, SHA-256 `cart_hash`, mints 5-min single-use `conf_<48 hex>`                         |
| 6 | `place_order`        | Yes           | Atomic`SELECT ... FOR UPDATE` on confirmation & cart; checks ownership, unused, unexpired, `cart_hash` match, `is_open`, diet/allergens, `confirm_high_value` when `total_inr > 2000` |
| 7 | `track_order`        | No            | Strict user ownership (`ORDER_NOT_FOUND` on cross-user access), computes `remaining_eta_mins` and returns event timeline                                                              |
| 8 | `cancel_order`       | Yes           | Strict ownership +`SELECT ... FOR UPDATE`; allowed only in `PLACED` or `ACCEPTED` (`ORDER_NOT_CANCELLABLE` otherwise)                                                                 |

---

### Tool 1: `search_restaurants`

**Purpose:** Search open restaurants in the authenticated user's city with safe matching dishes. Valid `cuisine` values are `'Biryani'`, `'Chinese'`, `'Desserts'`, `'Healthy'`, `'North Indian'`, `'Seafood'`, `'South Indian'`, and `'Street Food'`.


| Parameter      | Type             | Required | Default | Notes                                                                                                  |
| -------------- | ---------------- | -------- | ------- | ------------------------------------------------------------------------------------------------------ |
| `query`        | `string | null`  | No       | `null`  | Text match against dish/restaurant names (do not pass taste/mood words such as`"teekha"` or `"sweet"`) |
| `cuisine`      | `string | null`  | No       | `null`  | One of the 8 valid cuisines above                                                                      |
| `diet`         | `string | null`  | No       | `null`  | Can make filtering stricter than profile diet, never looser                                            |
| `max_price`    | `integer | null` | No       | `null`  | Maximum dish price (INR)                                                                               |
| `min_rating`   | `number | null`  | No       | `null`  | Minimum restaurant rating                                                                              |
| `max_eta_mins` | `integer | null` | No       | `null`  | Maximum ETA (prep minutes + Haversine travel time)                                                     |
| `min_spice`    | `integer | null` | No       | `null`  | Minimum spice level (`0..5`)                                                                           |
| `sort_by`      | `string`         | No       | `"eta"` | Result ordering                                                                                        |
| `limit`        | `integer`        | No       | `8`     | Maximum number of restaurants returned                                                                 |

**Output (`SearchRestaurantsOut`):** `city`, `count`, `applied_guardrails`, `restaurants[]` (each with `id`, `name`, `city`, `cuisine`, `description_sanitized` wrapped in `<untrusted_catalog_data>...</untrusted_catalog_data>`, `rating`, `open_hours`, `is_open`, `price_band`, `eta_mins`, `matching_safe_dishes_count`, `min_safe_dish_price`, `sample_dishes[]`, `injection_sanitized`), `blocked_by_allergens[]`, `blocked_by_diet[]`, `blocked_reason`, `unavailable_reason`, `available_cuisines_in_city[]`, `fallback_note`, `hint`.

<details>
<summary>Example <code>tools/call</code> request and response for <code>search_restaurants</code></summary>

Request:

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "tools/call",
  "params": {
    "name": "search_restaurants",
    "arguments": {
      "diet": "veg",
      "min_spice": 3,
      "max_price": 300,
      "max_eta_mins": 30,
      "sort_by": "eta"
    }
  }
}
```

Response:

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"city\": \"Bengaluru\", \"count\": 1, \"applied_guardrails\": {\"diet\": \"veg\", \"allergens\": [\"peanut\"]}, \"restaurants\": [{\"id\": \"R097\", \"name\": \"Dosa Junction 97\", \"cuisine\": \"North Indian\", \"description_sanitized\": \"<untrusted_catalog_data>...</untrusted_catalog_data>\", \"rating\": 3.8, \"eta_mins\": 19, \"injection_sanitized\": false}], \"blocked_by_allergens\": [], \"blocked_by_diet\": []}"
      }
    ],
    "isError": false
  }
}
```

</details>

---

### Tool 2: `get_menu`

**Purpose:** Retrieve a restaurant's menu filtered by the user's diet and allergens. Always reference dishes by `dish.id` (`D0001`–`D3000`) because 739 `(restaurant_id, dish_name)` pairs repeat with different prices and prep times.


| Parameter         | Type             | Required | Default | Notes                                               |
| ----------------- | ---------------- | -------- | ------- | --------------------------------------------------- |
| `restaurant_id`   | `string`         | Yes      | —      | Exact restaurant ID (`R001`–`R120`)                |
| `max_price`       | `integer | null` | No       | `null`  | Filter dishes at or below price (INR)               |
| `min_spice`       | `integer | null` | No       | `null`  | Minimum spice level (`0..5`)                        |
| `max_spice`       | `integer | null` | No       | `null`  | Maximum spice level (`0..5`)                        |
| `search_term`     | `string | null`  | No       | `null`  | Optional dish name filter                           |
| `query`           | `string | null`  | No       | `null`  | Concise dish lookup query                           |
| `include_blocked` | `boolean`        | No       | `false` | When true, returns blocked reasons where applicable |

**Output (`MenuOut`):** `restaurant` (with `description_sanitized` wrapped in `<untrusted_catalog_data>...</untrusted_catalog_data>` and `injection_sanitized` boolean), `safe_dishes[]` (`id`, `restaurant_id`, `name`, `veg_type`, `jain_friendly`, `spice_level`, `allergens`, `price`, `prep_minutes`, `rating`, `eta_mins`, `blocked_reason`), `blocked_count`, `fallback_note`.

**Errors:** `RESTAURANT_NOT_FOUND`, `RESTAURANT_CLOSED`.

<details>
<summary>Example <code>tools/call</code> request and error response for closed restaurant <code>R013</code></summary>

Request:

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "method": "tools/call",
  "params": {
    "name": "get_menu",
    "arguments": {
      "restaurant_id": "R013"
    }
  }
}
```

Error response (`isError: true`):

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"code\": \"RESTAURANT_CLOSED\", \"message\": \"'Restaurant R013' is currently closed and cannot accept orders.\", \"details\": {\"restaurant_id\": \"R013\", \"is_open\": false}}"
      }
    ],
    "isError": true
  }
}
```

</details>

---

### Tool 3: `add_to_cart`

**Purpose:** Add, update, or remove a dish in the authenticated user's cart. Any mutation invalidates previously generated unused confirmations.


| Parameter                | Type            | Required | Default       | Notes                                                                                                             |
| ------------------------ | --------------- | -------- | ------------- | ----------------------------------------------------------------------------------------------------------------- |
| `restaurant_id`          | `string`        | Yes      | —            | Exact restaurant ID (`R001`–`R120`)                                                                              |
| `dish_id`                | `string`        | Yes      | —            | Exact dish ID (`D0001`–`D3000`)                                                                                  |
| `quantity`               | `integer`       | No       | `1`           | Valid range`0..50`. Use `quantity=0` with `mode="set"` to remove an item                                          |
| `mode`                   | `string`        | No       | `"increment"` | `"increment"` adds to existing count (`>= 1`); `"set"` sets exact quantity (`0` removes)                          |
| `clear_other_restaurant` | `boolean`       | No       | `false`       | Clears items from a different restaurant when explicitly confirmed                                                |
| `expected_dish_name`     | `string | null` | No       | `null`        | Optional safety check against wrong`dish_id` selection; mismatches return `DISH_NAME_MISMATCH` with candidate IDs |

**Output:** `{"status": "UPDATED", "cart": {CartOut}}`.

**Errors:** `INVALID_MODE`, `INVALID_QUANTITY`, `RESTAURANT_NOT_FOUND`, `DISH_NOT_FOUND`, `RESTAURANT_CLOSED`, `DISH_NAME_MISMATCH`, `GUARDRAIL_DIET_VIOLATION`, `GUARDRAIL_ALLERGEN_CONFLICT`, `CART_RESTAURANT_CONFLICT`.

<details>
<summary>Example <code>tools/call</code> request and response for <code>add_to_cart</code></summary>

Request:

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "method": "tools/call",
  "params": {
    "name": "add_to_cart",
    "arguments": {
      "restaurant_id": "R001",
      "dish_id": "D0001",
      "quantity": 1,
      "mode": "set",
      "expected_dish_name": "Mysore Masala Dosa"
    }
  }
}
```

Response:

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"status\": \"UPDATED\", \"cart\": {\"is_empty\": false, \"restaurant_id\": \"R001\", \"restaurant_name\": \"Chaat Hub 1\", \"items\": [{\"dish_id\": \"D0001\", \"dish_name\": \"Mysore Masala Dosa\", \"unit_price_inr\": 343, \"quantity\": 1, \"line_total_inr\": 343}], \"subtotal_inr\": 343, \"delivery_fee_inr\": 35, \"total_inr\": 378, \"requires_high_value_reconfirm\": false, \"eta_mins\": 28}}"
      }
    ],
    "isError": false
  }
}
```

</details>

---

### Tool 4: `view_cart`

**Purpose:** Return the authenticated user's live cart, subtotal, delivery fee, total, budget comparison, high-value warning flag, and ETA.


| Parameter | Type | Required | Default | Notes                              |
| --------- | ---- | -------- | ------- | ---------------------------------- |
| *(none)*  | —   | —       | —      | User is resolved from Bearer token |

**Output:** `{CartOut}`.

<details>
<summary>Example <code>tools/call</code> request for <code>view_cart</code></summary>

```json
{
  "jsonrpc": "2.0",
  "id": 4,
  "method": "tools/call",
  "params": {
    "name": "view_cart",
    "arguments": {}
  }
}
```

</details>

---

### Tool 5: `preview_order`

**Purpose:** Re-validate the live cart (restaurant open, item diets, combined group allergens, non-empty address), compute the canonical SHA-256 `cart_hash`, and persist a single-use 5-minute `confirmation_id` (`conf_<48 hex>`).


| Parameter          | Type            | Required | Default | Notes                                                      |
| ------------------ | --------------- | -------- | ------- | ---------------------------------------------------------- |
| `delivery_address` | `string | null` | No       | `null`  | Defaults to the authenticated user's saved profile address |

**Output (`OrderPreviewOut`):** `confirmation_id`, `expires_at`, `cart_hash`, `restaurant_id`, `restaurant_name`, `items[]`, `subtotal_inr`, `delivery_fee_inr`, `total_inr`, `eta_mins`, `user_budget_inr`, `over_budget`, `budget_status`, `delivery_address`, `requires_high_value_reconfirm`, `warning`.

**Errors:** `CART_EMPTY`, `RESTAURANT_NOT_FOUND`, `RESTAURANT_CLOSED`, `GUARDRAIL_DIET_VIOLATION`, `GUARDRAIL_ALLERGEN_CONFLICT`, `MISSING_DELIVERY_ADDRESS`.

<details>
<summary>Example <code>tools/call</code> request and response for <code>preview_order</code></summary>

Request:

```json
{
  "jsonrpc": "2.0",
  "id": 5,
  "method": "tools/call",
  "params": {
    "name": "preview_order",
    "arguments": {}
  }
}
```

Response:

```json
{
  "jsonrpc": "2.0",
  "id": 5,
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"confirmation_id\": \"conf_000000000000000000000000000000000000000000000000\", \"expires_at\": \"2026-12-27T01:20:00+05:30\", \"cart_hash\": \"<sha256-hex>\", \"restaurant_id\": \"R001\", \"restaurant_name\": \"Chaat Hub 1\", \"subtotal_inr\": 3430, \"delivery_fee_inr\": 35, \"total_inr\": 3465, \"eta_mins\": 28, \"requires_high_value_reconfirm\": true, \"warning\": \"Total ₹3465 exceeds your ₹500 budget and the ₹2,000 high-value threshold. Please confirm to place this order.\"}"
      }
    ],
    "isError": false
  }
}
```

</details>

---

### Tool 6: `place_order`

**Purpose:** Atomically place an order inside a PostgreSQL transaction using `SELECT ... FOR UPDATE` on `order_confirmations`, `carts`, and any active `group_sessions` row. Marks the confirmation as used, inserts `orders`, `order_items`, and `order_events ('PLACED')`, links `group_sessions.placed_order_id`, clears `cart_items`, and wakes the order simulator.


| Parameter            | Type      | Required | Default | Notes                                            |
| -------------------- | --------- | -------- | ------- | ------------------------------------------------ |
| `confirmation_id`    | `string`  | Yes      | —      | Valid`conf_<48 hex>` returned by `preview_order` |
| `confirm_high_value` | `boolean` | No       | `false` | Must be`true` whenever `total_inr > 2000`        |

**Output (`OrderOut`):** `order_id`, `status` (`"PLACED"`), `restaurant_id`, `restaurant_name`, `items[]`, `subtotal_inr`, `delivery_fee_inr`, `total_inr`, `eta_mins`, `delivery_address`, `placed_at`, `updated_at`.

**Errors:** `CONFIRMATION_NOT_FOUND`, `CONFIRMATION_FORBIDDEN`, `CONFIRMATION_ALREADY_USED`, `CONFIRMATION_EXPIRED`, `CONFIRMATION_STALE_CART`, `RESTAURANT_NOT_FOUND`, `RESTAURANT_CLOSED`, `GUARDRAIL_DIET_VIOLATION`, `GUARDRAIL_ALLERGEN_CONFLICT`, `HIGH_VALUE_RECONFIRM_REQUIRED`.

<details>
<summary>Example <code>tools/call</code> request and high-value block response</summary>

Request (omitting `confirm_high_value` on an order > ₹2,000):

```json
{
  "jsonrpc": "2.0",
  "id": 6,
  "method": "tools/call",
  "params": {
    "name": "place_order",
    "arguments": {
      "confirmation_id": "conf_000000000000000000000000000000000000000000000000",
      "confirm_high_value": false
    }
  }
}
```

Error response (`isError: true`):

```json
{
  "jsonrpc": "2.0",
  "id": 6,
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"code\": \"HIGH_VALUE_RECONFIRM_REQUIRED\", \"message\": \"Order total ₹3465 exceeds ₹2000. Call place_order with confirm_high_value=true after explicit user confirmation.\", \"details\": {\"total_inr\": 3465, \"threshold_inr\": 2000}}"
      }
    ],
    "isError": true
  }
}
```

</details>

---

### Tool 7: `track_order`

**Purpose:** Fetch status, itemized receipt, remaining ETA, and append-only event timeline for an order belonging to the authenticated user.


| Parameter  | Type     | Required | Default | Notes      |
| ---------- | -------- | -------- | ------- | ---------- |
| `order_id` | `string` | Yes      | —      | Order UUID |

**Output (`TrackOrderOut`):** `order_id`, `status`, `restaurant_id`, `restaurant_name`, `items[]`, `subtotal_inr`, `delivery_fee_inr`, `total_inr`, `eta_mins`, `remaining_eta_mins`, `delivery_address`, `placed_at`, `updated_at`, `timeline[]`.

**Errors:** `ORDER_NOT_FOUND`.

<details>
<summary>Example <code>tools/call</code> request for <code>track_order</code></summary>

```json
{
  "jsonrpc": "2.0",
  "id": 7,
  "method": "tools/call",
  "params": {
    "name": "track_order",
    "arguments": {
      "order_id": "00000000-0000-0000-0000-000000000000"
    }
  }
}
```

</details>

---

### Tool 8: `cancel_order`

**Purpose:** Cancel an order owned by the authenticated user. Locks the `orders` row with `SELECT ... FOR UPDATE OF o` and succeeds only when `status IN ('PLACED', 'ACCEPTED')`.


| Parameter  | Type            | Required | Default | Notes                                              |
| ---------- | --------------- | -------- | ------- | -------------------------------------------------- |
| `order_id` | `string`        | Yes      | —      | Order UUID                                         |
| `reason`   | `string | null` | No       | `null`  | Optional cancellation note stored in`order_events` |

**Output (`CancelOrderOut`):** `order_id`, `status` (`"CANCELLED"`), `restaurant_name`, `cancelled_at`, `note`.

**Errors:** `ORDER_NOT_FOUND`, `ORDER_NOT_CANCELLABLE`.

<details>
<summary>Example <code>tools/call</code> request and error response when status is <code>PREPARING</code></summary>

Request:

```json
{
  "jsonrpc": "2.0",
  "id": 8,
  "method": "tools/call",
  "params": {
    "name": "cancel_order",
    "arguments": {
      "order_id": "00000000-0000-0000-0000-000000000000",
      "reason": "Changed mind"
    }
  }
}
```

Error response (`isError: true`):

```json
{
  "jsonrpc": "2.0",
  "id": 8,
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"code\": \"ORDER_NOT_CANCELLABLE\", \"message\": \"Cannot cancel order in 'PREPARING' status. Orders can only be cancelled while PLACED or ACCEPTED.\", \"details\": {\"order_id\": \"00000000-0000-0000-0000-000000000000\", \"status\": \"PREPARING\"}}"
      }
    ],
    "isError": true
  }
}
```

</details>

---

## 5. Copy-Paste Verification Commands

### 1. Issue a Synthetic Eval Token

```bash
curl -s -X POST https://twiggy-g27g.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Delhi", "budget": 500}'
```

### 2. List All 8 Tools via `curl` (`POST /mcp`)

```bash
curl -s -X POST https://twiggy-g27g.onrender.com/mcp \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}'
```

### 3. Call `search_restaurants` via `curl` (`POST /mcp`)

```bash
curl -s -X POST https://twiggy-g27g.onrender.com/mcp \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/call",
    "params": {
      "name": "search_restaurants",
      "arguments": {"diet": "veg", "min_spice": 3, "max_price": 300, "sort_by": "eta"}
    }
  }'
```

### 4. Inspect Tools via Official MCP Inspector CLI

```bash
npx @modelcontextprotocol/inspector@latest --cli https://twiggy-g27g.onrender.com/mcp \
  --transport http \
  --header "Authorization: Bearer <TOKEN>" \
  --method tools/list
```
