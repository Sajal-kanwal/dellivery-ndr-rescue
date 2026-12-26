# Dellivery NDR Rescue — Discovery & Scoping Note

## 1. Users & Stakeholders
- **Head of Last-Mile Operations (Ritu Malhotra):** Owns RTO reduction across 2,000 D2C brands, unit economics (cost per rescue vs. ₹150–200 RTO freight loss), and SLA compliance.
- **NDR Operations Desk (40 agents in Gurugram, led by Fatima):** Currently calls failed-COD customers manually from spreadsheets; needs a single live queue, human takeover for edge cases, and clear visibility into every action taken.
- **COD D2C Customers (Tier 1–3 India):** Prefer asynchronous chat in English, Hindi, Hinglish, or Tamil; frequently unreachable during work hours, missing landmarks/house numbers, or temporarily short on cash.
- **D2C Partner Brands:** Sensitive to tone and unauthorized promises (discounts, refunds, free delivery) and billed for preventable RTOs.

## 2. Today's Process & Baseline Pain
- ~18% of COD orders fail on first delivery attempt (`CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE`, `FUTURE_DELIVERY_REQUESTED`, `COD_NOT_READY`, `CUSTOMER_REFUSED`).
- Manual outbound calling reaches only ~35% of customers, frequently after the courier has already marked the shipment for RTO.
- Each RTO costs ₹150–200 in two-way freight; pilot brands are seeing up to 31% RTO rates.
- Legacy TMS enforces a strict 30 req/min rate limit, suffers intermittent 500s, drops webhook events, and double-books couriers if write retries lack `Idempotency-Key`.

## 3. Success Metrics (4-Week Pilot)
| Metric | Baseline | 4-Week Pilot Target | Measurement Definition |
| --- | --- | --- | --- |
| Pilot Brand RTO Rate | 31% | **< 24%** | Confirmed RTO + undelivered returns ÷ shipped COD orders |
| Re-attempt Delivery Success | — | **> 70%** | Delivered shipments ÷ provisionally rescued shipments (requires TMS delivery status) |
| Median Time to Resolve | Hours (manual) | **< 2 hours** | Median of `resolved_at - attempted_at` |
| First Customer Contact | Post-cutoff | **< 30 minutes** | First outbound message timestamp minus `attempted_at` |
| Cost per Rescue | Manual call ops | **≤ ₹10 / rescue** | `(LLM + messaging + hosting cost) ÷ provisionally rescued` |

*Note on reporting:* Outcomes written to TMS (`reattempt`, `address`, `payment-mode`) are tracked in the console as **provisionally rescued** until final delivery confirmation arrives from the courier/TMS.

## 4. Scope vs. Non-Scope
### In Scope (5-Day Pilot)
- **Ingestion:** Paginated polling of `GET /v1/ndr` (prioritized below writes inside 28 req/min cap) + `POST /webhooks/tms` shortcut, deduplicated on `(tenant, ndr_id)`.
- **Multilingual WhatsApp-style Chat Agent:** Supports English, Hinglish, Hindi (Devanagari), and Tamil script; opens in English + Hinglish when `preferred_language` is null and adapts to the customer.
- **Deterministic Guardrails:** Rule-first NLU + optional PII-masked LLM JSON fallback; local address parser with 6-digit validation & TMS pincode serviceability check; IST date rules (today to +3 days, no Sundays, past same-day slot rejection).
- **Idempotent TMS Write-Back & Timeline:** Persistent outbox (`sha256` idempotency key), read-after-write verification on dropped responses, max 1 re-attempt per NDR, and append-only masked event timeline.
- **Safety & Policy:** PII masking in LLM prompts and logs, template-only agent replies (zero discount/refund promises), human-reply promise warnings, per-brand YAML policy (`tone`, `languages`, `actions`), and phone-hash `STOP` opt-out enforcement.
- **Ops Console:** Password-protected queue with filters, conversation view, human takeover/release, and live metrics.

### Out of Scope (Post-Pilot Backlog)
- Production WhatsApp Business API / BSP template approval and Twilio onboarding.
- Outbound automated voice calls for non-responders.
- Collecting online payments inside chat (TMS dispatches the payment link).
- Courier allocation, route optimization, or issuing refunds/discounts.
- Dedicated Tanglish (Tamil in Latin script) template generation beyond rule parsing + LLM intent fallback.

## 5. Key Risks & Mitigations
| Risk | Impact | Mitigation |
| --- | --- | --- |
| **Double re-attempt booking** | Courier penalized; wasted dispatch | Persistent outbox with deterministic `Idempotency-Key`, read-after-write `GET` check, and 1 re-attempt cap per NDR (later edits escalate to human). |
| **Wrong date / Sunday booking** | Failed dispatch / TMS 400 error | Dates computed purely in code (IST); Sunday & >3-day windows rejected and valid alternatives offered; explicit customer confirmation required. |
| **TMS 500s / 30 req/min limit** | Delayed writes or missed NDRs | Per-key token/window limiter at 28 rpm giving writes priority over polling; exponential backoff + `Retry-After` on 429; background outbox retries; console flag on uncertain writes. |
| **PII leakage to LLM / logs** | Legal/compliance breach | Local regex address parser (addresses never sent to LLM), `mask_for_llm` strips names/phones, and global log filter masks phones/addresses/tokens. |
| **Unauthorized promises** | Brand financial liability | Agent replies come strictly from vetted templates tested for zero promise terms; console warns ops agents if manual replies mention discounts/refunds. |
| **Quiet hours vs. 30-min SLA** | Late-night customer complaints / opt-outs | Flagged for ops policy alignment: pilot supports immediate contact or configurable quiet-hour hold windows (e.g. 9 PM–8 AM IST) queued for 8 AM dispatch. |
