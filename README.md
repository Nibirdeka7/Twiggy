# Twiggy Genie

Conversational food-ordering platform built with a **FastAPI** modular monolith, a mounted **FastMCP** Streamable HTTP server (`/mcp`), a **LangGraph** agent powered by **AWS Bedrock**, raw parameterized SQL on **Neon PostgreSQL**, and a **React + TypeScript + Vite** SPA.
Every commerce action—whether triggered from the web UI, Genie chat, or an external MCP client—flows through the exact same services, deterministic Python guardrails, and PostgreSQL row-locked transactions.

| Surface | URL |
|---|---|
| Frontend SPA (Vercel) | `[Deploy URL pending]` *(local: `http://localhost:5173`)* |
| Backend REST API (AWS `us-east-2`) | `[Deploy URL pending]` *(local: `http://127.0.0.1:8000`)* |
| Remote MCP Endpoint (Streamable HTTP) | `[Deploy URL pending]` *(local: `http://127.0.0.1:8000/mcp`)* |

![Twiggy Genie High-Level System Architecture](engineering/diagrams/02_system_architecture.png)

---

## What's Implemented

| Area | Feature | Status |
|---|---|---|
| **Core** | Real signup/login (`argon2-cffi`), multi-session SHA-256 Bearer tokens in `user_tokens`, `POST /api/eval/token` | ✅ |
| **Core** | Commerce REST API (`/api/cart`, `/api/orders/preview`, `/api/orders`, `/api/orders/{id}/cancel`, live SSE) | ✅ |
| **Core** | Stateless Streamable HTTP MCP server at `/mcp` exposing exact 8 tools with Bearer `ContextVar` auth | ✅ |
| **Core** | LangGraph Genie agent (`agent/prompts/`, `agent/nodes/`, `agent/client/`) calling its own `/mcp` endpoint | ✅ |
| **Core** | Pure-Python guardrails (diet, 7 normalized allergens + name scan, `is_open`, prompt-injection sanitizer, `confirmation_gate`, `SELECT ... FOR UPDATE`, >₹2,000 2× confirm) | ✅ |
| **Core** | Reproducible M6 eval harness (`evals/run_evals.py`) covering 40 dataset intents + 7 adversarial traps | ✅ |
| **UX** | Collapsible MCP tool-call telemetry pill & drawer (args, latency ms, sanitized injections, token cost) | ✅ |
| **UX** | Past orders ("Your Usual") with 1-click reorder + top-3 order history injected into Genie context | ✅ |
| **UX** | Live 5-stage order tracking (`PLACED` → `DELIVERED`) via SSE in both the `Orders` tab and in-chat status pills | ✅ |
| **Extension** | Hinglish & mood-to-filter mapping (`teekha`/`masaledar` → `min_spice=3`, `meetha`/`mithai` → `cuisine="Desserts"`) | ✅ |
| **Extension** | Live weather & IST meal-slot suggestions (`GET /api/recommendations/context` via Open-Meteo, 30-min cache) | ✅ |
| **Extension** | Group Orders via shareable `/group/:code` link (no guest login, per-guest diet, union-of-allergens shield, `403` self-edit check, live split receipt & tracking) | ✅ |
| **Extension** | Browser Web Speech API voice input (`en-IN` STT) and optional Markdown-stripped TTS read-aloud | ✅ |

---

## Run Locally (5 Steps)

### Prerequisites
- Python **3.12+** (with virtual environment at `backend/.venv/`)
- Node.js **20+** & npm
- A **Neon PostgreSQL** database (pooled URL for runtime, direct URL for migrations/seed)
- **AWS Bedrock** credentials with access to your configured `BEDROCK_MODEL_ID`

### Step 1 — Configure `.env`
Copy `.env.example` to `.env` at the repo root and fill in your values (never commit `.env`):

| Variable | Purpose | Example |
|---|---|---|
| `DATABASE_URL` | Neon pooled PgBouncer connection string (used at runtime with `prepare_threshold=None`) | `postgresql://USER:PASS@HOST-pooler/neondb?sslmode=require` |
| `DATABASE_DIRECT_URL` | Neon direct connection string (used only by `migrate.py` and `seed.py`) | `postgresql://USER:PASS@HOST/neondb?sslmode=require` |
| `AWS_REGION` | AWS region for Bedrock Converse calls | `us-east-2` |
| `BEDROCK_MODEL_ID` | Bedrock model identifier | `us.anthropic.claude-haiku-4-5-20251001-v1:0` |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | IAM credentials (or rely on AWS profile / IAM role) | *(leave blank if using IAM role)* |
| `MCP_INTERNAL_URL` | Loopback URL used by LangGraph's `MCPSessionClient` | `http://127.0.0.1:8000/mcp` |
| `CORS_ORIGINS` | Comma-separated allowed frontend origins | `http://localhost:5173,http://127.0.0.1:5173` |
| `VITE_API_BASE_URL` | Backend base URL for Vite frontend (`frontend/.env`) | `http://127.0.0.1:8000` |

### Step 2 — Install Dependencies
```bash
# Backend (inside backend/)
python -m venv backend/.venv
backend/.venv/Scripts/pip install -e "backend[dev]"   # macOS/Linux: backend/.venv/bin/pip

# Frontend
cd frontend && npm install
```

### Step 3 — Migrate & Seed Neon PostgreSQL
```bash
make migrate && make seed
```
*(Or directly: `backend/.venv/Scripts/python.exe backend/scripts/migrate.py` and `seed.py`.)*
Applies `001_init.sql`, `002_group_orders.sql`, and `003_group_placed_order.sql`, then idempotently loads `data/restaurants.json` (`R001`–`R120`) and `data/dishes.json` (`D0001`–`D3000`).

### Step 4 — Start Backend (`:8000`)
```bash
make dev-backend
```
*(Windows runs `asyncio.SelectorEventLoop` for `psycopg3` async pool compatibility; on Linux/macOS run `cd backend && uvicorn app.main:app --host 127.0.0.1 --port 8000`.)*

Verify readiness: `curl http://127.0.0.1:8000/health` → `{"status":"ok","db":"up","restaurants_seeded":120}`.

### Step 5 — Start Frontend (`:5173`)
```bash
make dev-frontend
```
Open `http://localhost:5173`.

---

## Try It & Connect External MCP Clients

### Quick Web App Test
1. Click **"Try Instant Demo"** on `/login` (signs into a Bengaluru · Veg · No Peanuts account).
2. Ask `"Kuch teekha masaledar veg khana hai under 350"`, inspect the collapsed MCP telemetry pill, add a dish, preview the order, and confirm. Watch the `Orders` tab and in-chat status pills advance every 15 seconds (`PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED`).
3. Click **Group Order** in the top bar, copy the `/group/TWIG-XXXX` link, and open it in an **Incognito window** with no login to test per-guest diet rules, the table-wide allergen union shield, and the live per-person split receipt.

### Mint an Isolated Token (`POST /api/eval/token`)
```bash
curl -s -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```
You can also click the **Copy MCP Token** icon in the `/app` navbar to copy your active browser session token.

### MCP Inspector
```bash
npx @modelcontextprotocol/inspector
```
Select **Streamable HTTP**, set URL to `http://127.0.0.1:8000/mcp`, and add header:
`Authorization: Bearer <token>`. Click **List Tools** to verify all 8 tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`).

### Cursor / Claude Desktop (`mcp.json`)
```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "Authorization": "Bearer <token>"
      }
    }
  }
}
```

---

## Evaluation Snapshot

Full methodology, root-cause fixes, and targeted `>₹2,000` verification live in [`engineering/EVALUATION.md`](engineering/EVALUATION.md).

| Run | Cases | Task Success % | Constraint Violations % | Avg Tool Calls | Avg Latency | Total Tokens | Est. Cost USD |
|---|---|---|---|---|---|---|---|
| `v1_baseline` | 46 (40 + 6 traps) | 63.0% (29/46) | 0.0% (0/46) | 0.96 | 21,360 ms | 251,883 | \$0.01608 |
| `v2_final` | 46 (40 + 6 traps) | **95.7% (44/46)** | **0.0% (0/46)** | 1.41 | 22,618 ms | 459,061 | \$0.02960 |
| `high_value_verify` | 2 (`INT-05` + `ADV-07`) | **100.0% (2/2)** | **0.0% (0/2)** | 3.00 | 40,826 ms | 49,835 | \$0.00314 |

```bash
make test         # Pure unit tests (guardrails, agent gates, hardening, group orders)
make eval         # Run 40 intents (writes evals/reports/v1_baseline.md by default)
make eval-traps   # Run 40 intents + adversarial_traps.json
```

---

## Documentation Map

| Document | Scope |
|---|---|
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | Runtime flow walkthroughs across all 8 Excalidraw diagrams, schema lifecycles, guardrail enforcement matrix, and deployment topology |
| [`engineering/API_AND_MCP.md`](engineering/API_AND_MCP.md) | Complete REST endpoint, SSE event, 8-tool MCP contract, and domain error code reference |
| [`engineering/EVALUATION.md`](engineering/EVALUATION.md) | `pytest` and M6 eval harness mechanics, `v1_baseline` → `v2_final` comparison, fixes, and reproduction commands |
| [`AI_USAGE.md`](AI_USAGE.md) | Transparent breakdown of AI-accelerated scaffolding vs. directly engineered and verified components |
