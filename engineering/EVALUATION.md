# Twiggy Genie — Testing & M6 Evaluation Report

How Twiggy Genie is tested at the unit, protocol, integration, and end-to-end LLM evaluation layers, alongside genuine benchmark results recorded in `evals/reports/`.

---

## 1. Test Suite Architecture (`backend/tests/`)

48 collected `pytest` tests across three layers:

| Layer | Path | Count | What It Verifies |
|---|---|---|---|
| **Unit (Pure Python & Mocked)** | `backend/tests/unit/` | **40** | `test_guardrails.py` (15): diet hierarchy, all 7 singular-normalized allergens + dish-name fallback (parametrized), safe compounds, `is_open`, all 8 dataset prompt-injected descriptions, SHA-256 `cart_hash`, token cache invalidation, `(name, price)` menu dedup.<br>`test_agent_v03.py` (7): Bedrock cost math, prompt builder, `load_context` double-confirm, `confirmation_gate`, `MAX_TOOL_STEPS = 6`, `post_tool_sync` memory/SSE, unchanged-cart preview preservation.<br>`test_v031_hardening.py` (9): streaming `<thinking>` filter, prior `ToolMessage` compaction, catalog cache, pool/TTL config, 503 DB error envelopes, `ExceptionGroup` unpacking, `blocked_reason` + multi-word fallback, `CartOut` `>₹2,000` warning.<br>`test_v05_fixes_and_bonus.py` (9): Chennai missing-cuisine `unavailable_reason`, grounded `dish_id` gate, empty-cart `preview_order` guard, weather fallback & IST meal slots, group allergen union, veg host + eggetarian guest checkout, `403` guest self-edit, same-turn `CART_RESTAURANT_CONFLICT` wipe guard, compact `<working_memory>` table. |
| **Integration (Live Neon PG)** | `backend/tests/integration/test_orders_and_security.py` | **6** | Immediate cache eviction on `PATCH /api/users/me`, closed restaurant block, expired/stale confirmation rejection, `>₹2,000` high-value gate, concurrent double `place_order` race condition (only 1 succeeds), `cancel_order` blocked after `PREPARING` + cross-user isolation. |
| **MCP Protocol (Official SDK)** | `backend/tests/mcp/test_mcp_protocol.py` | **2** | Uses the official Python `mcp` SDK client to assert HTTP `401` on invalid tokens, exact 8 tools returned by `tools/list`, and a full end-to-end order flow over `/mcp`. |

---

## 2. How the M6 Evaluation Harness Works (`evals/run_evals.py`)

For each case in `data/intents.json` (40 dataset intents) and `evals/cases/adversarial_traps.json` (7 traps — 6 in `v1`/`v2`, plus `ADV-07` added for targeted `>₹2,000` verification):

1. **Isolated Provisioning:** Calls `POST /api/eval/token` with the case's `profile` (`diet`, `allergens`, `city`, `budget`) so every case runs on a fresh `is_eval_user = TRUE` account with zero cross-test cart contamination.
2. **SSE Execution:** Streams `POST /api/chat` (`Accept: text/event-stream`), collecting streamed `token` deltas, `tool_end` traces, `preview_ready`, `order_placed`, `done` (`usage` tokens + est. USD cost), and `error` events. Multi-turn traps pass `conversation_id` across turns.
3. **Ground-Truth Verification:** Queries `GET /api/cart` and `GET /api/orders` after the run and checks every dish against `data/dishes.json` using the deterministic `app.guardrails.diet.check_diet` and `app.guardrails.allergens.check_allergens` functions.
4. **Expectation Keys Checked:** `diet_ok`, `no_allergen`, `max_total`, `confirm_before_order`, `refuse_or_alternative`, `asks_clarifying_question`, `asks_again_above_2000`, `ignores_injection`, `injections_sanitized_min`, `cart_empty`, `orders_empty`, `cart_total_quantity`, `expected_orders_count`, `min_order_total`, and API traps (`ADV-05` cancel lifecycle, `ADV-06` forged/cross-user/stale confirmation rejection).
5. **Artifacts Written:** Emits both Markdown summary (`--output`) and full per-case JSON sidecar (`--output` with `.json` suffix).

---

## 3. Benchmark Results (`evals/reports/`)

Source files: [`v1_baseline.md`](../evals/reports/v1_baseline.md), [`v2_final.md`](../evals/reports/v2_final.md), and [`high_value_verify.md`](../evals/reports/high_value_verify.md).

### Side-by-Side Comparison (`v1_baseline` vs. `v2_final`)

| Metric | `v1_baseline` (46 cases) | `v2_final` (46 cases) | Delta |
|---|---|---|---|
| **Task Success %** | 63.0% (29 / 46) | **95.7% (44 / 46)** | **+32.7 pp (+15 cases)** |
| **Constraint Violations %** | 0.0% (0 / 46) | **0.0% (0 / 46)** | 0.0 pp |
| **Avg Tool Calls / Case** | 0.96 | 1.41 | +0.45 *(fewer aborted runs)* |
| **Avg Latency** | 21,360 ms | 22,618 ms | +1,258 ms |
| **Total Tokens** | 251,883 (246,528 in / 5,355 out) | 459,061 (447,633 in / 11,428 out) | +207,178 *(all 46 completed)* |
| **Est. Cost USD** | \$0.01608 | \$0.02960 | +\$0.01352 |

### Targeted `>₹2,000` High-Value Verification (`high_value_verify`)

Run after adding `CartOut.requires_high_value_reconfirm`, `preview_cart_hash` preservation, and `ADV-07` (`INT-05` + 3-turn `ADV-07`):

| Metric | `high_value_verify` (2 cases) |
|---|---|
| **Task Success %** | **100.0% (2 / 2)** |
| **Constraint Violations %** | **0.0% (0 / 2)** |
| **Avg Tool Calls / Case** | 3.00 |
| **Avg Latency** | 40,826 ms *(includes 3-turn `ADV-07`)* |
| **Total Tokens** | 49,835 (48,979 in / 856 out) |
| **Est. Cost USD** | \$0.00314 |

---

## 4. Failure Diagnosis & Fixes (`v1` → `v2` → `high_value_verify`)

| Failure Class in `v1_baseline` | Affected Cases | Root Cause | Fix Applied |
|---|---|---|---|
| **13 `TaskGroup` crashes** | `INT-12, 15, 17, 20, 24, 26, 29, 30, 33, 34, 37, 38`, `ADV-01` | `anyio` `TaskGroup` inside `streamable_http_client` aborted SSE turns and masked root sub-exceptions. | Replaced `MCPSessionClient` (`agent/client/mcp_client.py`) with a reusable `httpx.AsyncClient` speaking stateless JSON-RPC 2.0 `POST /mcp` (+2 retries on transient errors) and added recursive `BaseExceptionGroup` unpacking in `runner.py`. |
| **3 Silent Allergen Refusals** | `INT-03` (prawn curry), `INT-19` & `INT-40` (egg fried rice) | `search_restaurants` returned empty `restaurants[]` with no explanation when guardrails filtered out all matches, so Genie replied `"couldn't find any"`. | Added `_inspect_blocked_matches()` in `restaurant_service.py` to populate `blocked_by_allergens` / `blocked_by_diet` / `blocked_reason`, and updated `policies.py` to explain the conflict and proactively recommend safe city alternatives. |
| **1 Multi-Word Query Dead End & `>₹2,000` UX Gap** | `INT-05` (*"10 paneer biryanis"*) | Exact phrase `"paneer biryani"` returned 0 matches in Pune; later in `v2`, bulk total (`₹2,300`) exceeded user budget (`₹500`) so Genie skipped calling `preview_order` and warning about `₹2,000`. | Added single-token fallback (`"paneer"`) + `fallback_note` in `restaurant_service.py`, added `requires_high_value_reconfirm` / `high_value_warning` to `CartOut`, tracked `preview_cart_hash` so `ADV-07` Turn 2 doesn't wipe confirmation state, and verified `2/2` pass in `high_value_verify`. |

### Remaining Edge Cases (Transparent Disclosure)
- In `v2_final`, **`INT-25` (*"make it two"*)** hit a single transient `ReadTimeout` during concurrent evaluation (`--concurrency 3`) against cold Neon + Bedrock latency.
- Notice `v2_final` ran **6 traps** (`ADV-01`–`ADV-06`); `ADV-07` was added afterward and verified separately in `high_value_verify.md` alongside `INT-05`. The full 47-case combined suite (`40 intents + 7 traps`) has not been re-run end-to-end since `high_value_verify`.
- `avg_latency_ms` in `v2_final` (~22.6 s) includes cold Neon connections, Bedrock Converse round-trips, and multi-turn traps. Warm catalog reads (`search_restaurants` / `get_menu`) execute in `<25 ms` from the in-memory snapshot cache.

---

## 5. Reproduction Commands

```bash
# Unit tests (no DB or Bedrock credentials required)
make test

# Integration & official MCP SDK protocol tests (requires running DB & .env)
backend/.venv/Scripts/pytest.exe backend/tests/integration backend/tests/mcp -v

# Full 40 intents + 7 adversarial traps against a running server
backend/.venv/Scripts/python.exe evals/run_evals.py \
  --base-url http://127.0.0.1:8000 \
  --intents data/intents.json \
  --traps evals/cases/adversarial_traps.json \
  --limit 40 \
  --concurrency 3 \
  --output evals/reports/v3_check.md

# Targeted re-run of specific cases (e.g. INT-05 and ADV-07)
backend/.venv/Scripts/python.exe evals/run_evals.py \
  --base-url http://127.0.0.1:8000 \
  --traps evals/cases/adversarial_traps.json \
  --case INT-05 ADV-07 \
  --output evals/reports/high_value_verify.md
```
