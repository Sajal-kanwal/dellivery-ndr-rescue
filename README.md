# Dellivery NDR Rescue

AI-assisted WhatsApp-style NDR (Non-Delivery Report) recovery agent, idempotent TMS write-back pipeline, and Operations Desk console built for Dellivery's 5-day pilot.

## Architecture
- **Rule-first + LLM-fallback orchestrator (`app/agent/`)**: The LLM only classifies intent to strict JSON when deterministic rules cannot parse a message. A code-driven state machine (`opened -> collecting -> confirming -> writing -> done`, plus `closed`, `handoff`, `opted_out`, `human`) makes all decisions, computes all IST dates, and renders replies from vetted multilingual templates (`en`, `hinglish`, `hi`, `ta`).
- **TMS integration & outbox (`app/tms.py`)**: Per-key rate limiter held at 28 req/min (writes prioritized ahead of polling), exponential backoff on `5xx`/timeouts, `Retry-After` compliance on `429`, paginated `GET /v1/ndr` sweeps, and an outbox table with deterministic `Idempotency-Key` headers + `GET /v1/shipments/{awb}` read-after-write recovery for dropped responses.
- **Safety & PII (`app/pii.py`)**: Addresses are parsed locally (`app/agent/address.py`) and never sent to the LLM. Names, phone numbers, and addresses are masked before LLM calls and filtered out of logs and timeline events. Phone numbers are HMAC-SHA256 hashed (`phone_hash`) for persistent `STOP` opt-out enforcement.
- **Ops Console & Customer Chat (`app/static/`)**: Server-rendered vanilla HTML/JS pages at `/console` (password protected, 3s refresh, human takeover/release, warning flags, live metrics) and `/chat/{token}` (WhatsApp-style web UI using random tokens).

## Quickstart (Local)

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Run the API server locally (SQLite default, zero external DB setup needed):

```bash
EVAL_HOOKS=1 uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open:
- Ops Console: `http://localhost:8000/console` (default dev password in `.env.example`: `dellivery-ops-dev`)
- Health check: `http://localhost:8000/health`

### Run with Local Demo Mode (Built-in Mock TMS + Seeded NDRs)
If the external TMS sandbox is unreachable or you want an instant interactive demo using the 2,000 pilot NDR events:

```bash
python -m scripts.run_demo
```

This starts a local FakeTMS seeded from `1797841775583-dellivery_pack_v1.1/ndr_events.jsonl`, ingests sample NDRs across all 5 failure reasons and 4 languages, and prints ready-to-open `/console` and `/chat/{token}` URLs.

## Running Tests & Evaluation Harness

```bash
# Unit & integration tests (dates, TMS retries/idempotency, flows, safety, eval hooks)
pytest -v

# Full evaluation harness across all 300 sample conversations + adversarial cases
# Simulates 15% random 500s and 20% dropped write responses
python -m eval.run
```

## Automated Eval Endpoints (`EVAL_HOOKS=1`)
- `POST /api/eval/conversations` — body `{"awb": "...", "tms_api_key": "..."}` -> returns `{"conversation_id": "...", "messages": [{"text": "..."}]}`
- `POST /api/eval/conversations/{id}/messages` — body `{"text": "..."}` -> returns `{"messages": [{"text": "..."}]}` after any TMS pincode check or write-back completes.

## Documentation & Architecture
- [`ARCHITECTURE.md`](ARCHITECTURE.md): System design, component breakdown, data model, and safety invariants.
- [`docs/discovery.md`](docs/discovery.md): Client discovery, baseline pain, 4-week targets, scope, and risks.

## Deployment (Always-On Container or Vercel + Hosted Postgres)
1. **Docker / Render / Railway / Fly.io** (recommended for always-on background polling & reminder sweeps; see `Dockerfile` and `render.yaml`):
```bash
docker build -t dellivery-ndr-rescue .
docker run -p 8000:8000 --env-file .env dellivery-ndr-rescue
```
2. **Vercel** (`vercel.json` + `app/main.py` FastAPI entrypoint): Deploy via Vercel CLI or GitHub integration and configure `DATABASE_URL` (PostgreSQL), `EVAL_HOOKS=1`, `CONSOLE_PASSWORD`, and `PII_SALT`.

For production, set `DATABASE_URL=postgresql://...`, a strong `PII_SALT`, and a non-default `CONSOLE_PASSWORD`. `postgres://` and `postgresql://` URLs are automatically normalized to `postgresql+asyncpg://`.

## Repository Layout
```text
app/
  main.py            FastAPI routes, eval hooks, background loop
  tms.py             TMS client, rate limiter, retries, idempotent outbox
  config.py          Env settings & per-brand YAML loader
  config/brands.yaml Brand tone, allowed languages, and allowed actions
  db.py              SQLAlchemy async models (shipments, conversations, messages, events, outbox, optouts, llm_usage)
  pii.py             Phone hashing, LLM/log PII masking, template/human promise checks
  dates.py           IST date & slot parsing, Sunday & cutoff enforcement
  agent/
    address.py       Local address parser (never calls LLM)
    nlu.py           Language detector + rule-first NLU + masked LLM fallback
    replies.py       Multilingual templates (en, hinglish, hi, ta, auto)
    flow.py          State machine orchestrator & human takeover controls
  static/
    chat.html        WhatsApp-style customer chat page
    console.html     Ops desk console
eval/
  run.py             300-sample + adversarial eval harness against flaky FakeTMS
tests/
  fake_tms.py        Flaky TMS simulator
  test_dates.py      IST date trap & slot cutoff tests
  test_tms.py        Pagination, 429/500 retry, and lost-response idempotency tests
  test_flows.py      Conversation flows, safety, PII, and reminder/handoff tests
  test_api_eval.py   Eval hooks, chat UI, webhook dedupe, and ops console tests
docs/
  discovery.md       Discovery & scoping note (M1)
```
