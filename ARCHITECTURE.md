# System Architecture — Dellivery NDR Rescue

## 1. Design Principle
**The LLM only understands; deterministic code decides and acts.**
Customer messages first pass through deterministic rule-based parsers (language detection, `STOP` opt-out, abuse detection, local address/pincode extraction, IST date/slot parsing, and yes/no confirmation matching). Only messages that rules cannot classify are masked for PII and routed to a single small JSON-output LLM classifier (`app/agent/nlu.py`). All business rules, date arithmetic, state transitions, reply rendering, and TMS writes are executed deterministically in Python.

## 2. End-to-End Flow

```text
  TMS Feed / Webhook
    ├── GET /v1/ndr (poller, 20 rpm cap inside 28 rpm per-key limiter)
    └── POST /webhooks/tms (shortcut, deduped on tenant + ndr_id)
           │
           ▼
  Ingestion & Deduplication (app/agent/flow.py, app/db.py)
    ├── HMAC-SHA256 phone_hash checked against optouts table
    ├── Upsert shipments (unique on tenant, ndr_id)
    └── Open conversation with random chat_token -> send reason-specific opening
           │
           ▼
  Orchestrator State Machine (opened -> collecting -> confirming -> writing -> done)
    ├── Language Detection & Brand Policy (app/config/brands.yaml)
    ├── Rule-first NLU + PII-Masked LLM Fallback (app/agent/nlu.py)
    ├── Local Address Parser + TMS GET /v1/pincodes/{pin} (app/agent/address.py)
    ├── IST Date/Slot Engine: today..+3 days, no Sundays, past-slot guard (app/dates.py)
    └── Vetted Multilingual Templates: en, hinglish, hi, ta, auto (app/agent/replies.py)
           │
           ▼
  Idempotent Outbox & TMS Client (app/tms.py)
    ├── Key = sha256(tenant | ndr_id | action | canonical_json(payload))
    ├── Persisted to outbox table before POST with Idempotency-Key header
    ├── Retries 5xx/timeouts with backoff (0.5, 1, 2, 4s + jitter) & 429 Retry-After
    └── Read-after-write check via GET /v1/shipments/{awb} if response is lost
           │
           ▼
  Channels & Observability
    ├── Customer Web Chat: /chat/{token} (app/static/chat.html)
    ├── Automated Eval Hooks: /api/eval/conversations... (when EVAL_HOOKS=1)
    ├── Ops Console: /console (password-protected, human takeover/release, metrics)
    └── Append-only Masked Timeline: events table
```

## 3. Core Components

| Module | Responsibility |
| --- | --- |
| [`app/main.py`](app/main.py) | FastAPI app, lazy schema init, eval hooks, webhook ingestion, customer chat APIs, password-protected console APIs, metrics aggregation, background asyncio worker (poll, reminders, outbox retries). |
| [`app/tms.py`](app/tms.py) | Async `TMSClient`, `PerKeyRateLimiter` (28 req/min, writes prioritized over polling), retry/backoff logic, `OutboxItem` persistence, and `GET /v1/shipments/{awb}` recovery for dropped write responses. |
| [`app/agent/flow.py`](app/agent/flow.py) | Deterministic state machine, 1-reattempt-per-NDR enforcement, single-reminder then silent-handoff lifecycle, and human takeover/reply/release handlers. |
| [`app/agent/nlu.py`](app/agent/nlu.py) | Script & Hinglish marker language detection, rule-first intent extraction, and single-function LLM fallback (`default_llm_classifier`) with token & INR cost logging (`llm_usage`). |
| [`app/agent/address.py`](app/agent/address.py) | Local regex address parser (`line1`, landmark, 6-digit pincode) supporting incremental multi-turn collection; addresses never reach the LLM. |
| [`app/dates.py`](app/dates.py) | IST (`Asia/Kolkata`) parser for relative expressions, weekdays, and explicit dates; rejects Sundays, past slots today, and >3-day windows. |
| [`app/agent/replies.py`](app/agent/replies.py) | Multilingual template catalog (`en`, `hinglish`, `hi`, `ta`, `auto`) with brand tone adaptation (`polite`, `friendly`, `crisp`) and zero refund/discount promises. |
| [`app/pii.py`](app/pii.py) | HMAC-SHA256 `phone_hash`, Fernet encryption for per-conversation transient TMS keys, `mask_for_llm`, global `PIIMaskingFilter` for logs, and human-reply policy warning detection. |
| [`app/db.py`](app/db.py) | SQLAlchemy 2.0 async schema supporting PostgreSQL (`asyncpg`) in production and SQLite (`aiosqlite`) locally. |

## 4. Data Model
- **`shipments`**: `tenant`, `awb`, `ndr_id` (unique per tenant), `brand`, `reason_code`, `phone_hash`, `masked_phone`, `city`, `pincode`, `attempted_at`.
- **`conversations`**: `id`, `tenant`, `awb`, `ndr_id`, `chat_token` (random URL token), `state`, `language`, `proposal`, `collected`, `reminder_due`, `handoff_due`, `human_owner`, `needs_attention`, `outcome`, `resolved_at`, `encrypted_tms_key`.
- **`messages`**: `conversation_id`, `sender` (`agent|customer|human`), `text`, `masked_text`, `warning`, `at`.
- **`events`**: append-only masked audit timeline per `(tenant, awb)`.
- **`outbox`**: `idempotency_key` (unique), `tenant`, `awb`, `ndr_id`, `action`, `payload_json`, `status` (`pending|in_flight|succeeded|uncertain|failed`), `attempts`, `next_retry_at`.
- **`optouts`**: `(tenant, phone_hash)` unique index checked before opening or messaging any shipment.
- **`llm_usage`**: per-call token counts and INR cost.

## 5. Safety, Privacy & Reliability Invariants
1. **No double-booking**: Every TMS write hashes `(tenant, ndr_id, action, canonical_json(payload))` into an `Idempotency-Key` saved in `outbox` prior to HTTP transmission; `reattempt` is capped at one confirmed write per NDR, and post-resolution changes escalate to human ops.
2. **PII isolation**: Raw phones and addresses never enter LLM prompts, logs (`PIIMaskingFilter`), or timeline `events`.
3. **Opt-out guarantees**: Exact/messaging `STOP` triggers immediate `POST /v1/shipments/{awb}/opt-out` and persists `phone_hash` in `optouts`; anger such as `"stop wasting my time"` closes politely without falsely opting out.
4. **No unauthorized promises**: Agent responses come strictly from templates scanned by unit tests; ops agent manual replies mentioning discounts or refunds trigger console warnings.
