# AI Usage — Twiggy Genie

This document records where AI coding tools accelerated development and where engineering decisions, debugging, and verification were performed directly.

| Tool | Area Accelerated | What Was Engineered, Debugged & Verified Directly |
|---|---|---|
| **Antigravity + Gemini** | FastAPI router, Pydantic schema, and repository boilerplate (raw `psycopg3` SQL, zero ORM) | Neon schema design (`001_init.sql`, `002_group_orders.sql`, `003_group_placed_order.sql`), exact dataset IDs (`R001`–`R120`, `D0001`–`D3000`), `spice_level BETWEEN 0 AND 5`, and `prepare_threshold=None` for PgBouncer transaction pooling. |
| **Antigravity + Gemini** | Modular LangGraph node scaffolding (`agent/nodes/`, `agent/prompts/`) | Internal MCP parity via loopback `POST /mcp`, deterministic `confirmation_gate` (1× confirm, 2× above ₹2,000), `known_safe_dishes` grounded `dish_id` gate, empty-cart `preview_order` guard, and same-turn `CART_RESTAURANT_CONFLICT` wipe protection. |
| **Antigravity + Gemini** | React + TypeScript + Vite UI iteration (`frontend/src/`) | Warm editorial design system (`v0.6`), fixed-viewport 2-pane layout, Incognito Group Order UX (`/group/:code`), live SSE tracking in sidebar + chat timeline, and Web Speech API voice controls. |
| **Antigravity + Gemini** | Unit/MCP test scaffolding and Excalidraw diagram JSON layout | Debugging `anyio` `TaskGroup` crashes in the MCP client (replaced with reusable `httpx` JSON-RPC 2.0 + retries), fixing `PoolTimeout` / catalog latency via in-memory caching and 300s auth cache invalidation, fixing `v1_baseline` failures (silent allergen refusal, multi-word fallback, `ADV-07` >₹2,000 flow), and visually inspecting all 8 rendered PNG diagrams. |
| **Antigravity + Gemini** | Documentation drafting (`README.md`, `ARCHITECTURE.md`, `engineering/*.md`) | Verifying every file path, endpoint, error code, SQL constraint, test count, and eval metric directly against live code and `evals/reports/*.md` (zero fabricated metrics). |

## Runtime LLM Usage (Product)

- **Provider:** AWS Bedrock (`langchain-aws` `ChatBedrockConverse`), configured via `AWS_REGION` and `BEDROCK_MODEL_ID` (default template: `us.anthropic.claude-haiku-4-5-20251001-v1:0`).
- **Scope:** Natural-language understanding, Hinglish/mood-to-filter mapping, concise response generation, and tool selection. All safety, diet, allergen, restaurant-availability, injection-sanitization, confirmation, locking, and cancellation invariants execute in deterministic Python and PostgreSQL transactions—never delegated to the LLM.
