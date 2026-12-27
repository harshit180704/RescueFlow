# RescueFlow architecture

```mermaid
flowchart LR
  T[TMS sandbox] -->|Paginated poll| I[Ingestion worker]
  I --> D[(PostgreSQL)]
  D --> O[Conversation orchestrator]
  O <--> C[Customer web chat]
  O --> N[Local multilingual NLU]
  N --> V[Policy and validation]
  V -->|Confirmed outcome| L[Durable operation ledger]
  L --> X[Idempotent executor]
  X --> W[Rate-limited TMS client]
  W --> T
  D <--> A[Ops console]
  S[Reminder and recovery worker] --> O
  E[Flag-gated evaluation routes] --> O
```

## Components and boundaries

| File | Responsibility |
| --- | --- |
| `app/integrations/tms.py` | Async TMS transport, per-key limiter, retry/backoff, pagination, action validation |
| `app/ingestion.py` | Dedupe NDRs by tenant and event; minimize stored PII |
| `app/models.py`, `migrations/` | Persistent NDRs, conversations, encrypted messages, operations, timeline, opt-outs |
| `app/agent/understanding.py` | Language, intent, date, slot, address and safety extraction; bounded similarity fallback |
| `app/agent/decision.py` | Dialogue state and explicit confirmation; brand restrictions and pincode validation |
| `app/agent/responses.py` | Localized, controlled response text |
| `app/agent/orchestrator.py` | Lock conversation, store turn, update state, enqueue action and acknowledge success |
| `app/ledger.py`, `app/executor.py` | Immutable operation IDs, one resolution per conversation, durable write status |
| `app/agent/inactivity.py`, `app/worker.py` | One reminder, handoff, polling and recovery |
| `app/main.py`, `app/static/index.html` | FastAPI, customer web chat, filtered Ops console, timeline and metrics |
| `scripts/evaluate.py` | Offline labelled-sample evaluation (no live write) |

## Confirmation and uncertain writes

1. A customer turn is recorded, intent and fields extracted, and the action
   proposed. No external write occurs before confirmation (STOP is immediate).
2. The confirmation transaction locks the conversation and creates one
   resolution operation with a stable UUID and encrypted payload. The
   unique constraint on (conversation_id, scope) prevents double queueing.
3. Execution locks the persisted operation and uses its UUID as the
   TMS Idempotency-Key for every retry. A separate scope allows STOP even
   when a resolution exists. TMS 500s, 429s and transport failures are
   bounded and retried; unknown outcomes remain uncertain.
4. Persist the TMS result before acknowledging success. A scheduled recovery
   replays an uncertain operation with the original key and body, never
   creates a replacement. Exhausted/failed operations need human review.

## Data and security

All evaluation credentials and decrypted messages stay within the server.
Customer reference is a tenant-scoped HMAC of normalized phone number.
Names, phone numbers, item details, full original addresses and raw remarks
are not stored by ingestion. Conversation messages, drafts, API keys and
operation payloads/results are encrypted with Fernet. Database engine hides
parameters, HTTP access logs are disabled in the deployment command, and
errors are sanitized. No external language model receives any customer
content. Demo Ops masks common PII patterns; this is not a general-purpose
PII anonymizer. Real deployment would need signed customer tokens, RBAC,
key rotation, retention/deletion and audit policies.

## Pilot reliability

One process shares one TMS pool across worker and requests. Limits are per
TMS key and include retries. Polling walks next_page incrementally to avoid
one very long ingestion request, restarting on completion or restarts.
Unique event keys make re-polling safe. Worker stores reminder timestamp
under a row lock and won't send a second reminder. No customer response
after the handoff interval moves to human takeover. STOP suppresses future
messages immediately and schedules a TMS opt-out if necessary.

The demo's outreach is a stored web chat, not an actual WhatsApp message.
Requests for real delivery/return status are not inferred from chat
success. The sandbox supports recovery actions; the first week of a real
pilot should measure RTO rate, re-attempt success, time to resolution,
reply rate, escalation and error/duplicate rates, plus realized costs.
