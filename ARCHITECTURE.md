# RescueFlow AI — architecture (target, milestone 1)

```mermaid
flowchart LR
  T[TMS sandbox] --> I[Webhook + paginated poll]
  I --> D[(Postgres)]
  D --> O[Conversation orchestrator]
  O <--> C[Customer web chat]
  O --> P[PII redaction + intent extraction]
  P --> O
  O --> V[Policy + confirmation]
  V --> L[Durable operation ledger]
  L --> W[TMS client]
  W --> T
  D <--> A[Ops console]
  S[Reminder worker] --> O
  E[Eval hooks] --> O
```

## Implemented now
Async TMS client, bounded retry/backoff, Retry-After, per-key in-process sliding window, pagination, typed operation wrappers, IST slot validation, and simulated failure tests. Read-only live schema probe. No live TMS writes verified yet.

## Planned
FastAPI routes, PostgreSQL transactions and durable action ledger with one operation per confirmed intent; React/TypeScript customer and ops interfaces; persisted timelines, reminders and human control. A language-aware structured extractor proposes intents only. Server validates and confirms them, then executes a persisted operation. Uncertain writes use the same key and payload during recovery, or reconcile with TMS and escalate. No automatic replacement write with a fresh key. Customer-facing success only after TMS acknowledgment. Opt-out suppresses all follow-up outreach locally and synchronizes to TMS.

Start with one backend process sharing the TMS pool. Multiple replicas/workers require distributed rate limiting (e.g. Redis) before scaling. Poll work must leave headroom for interactive requests. API key scope must isolate evaluation tenants and be kept out of logs; eval routes enabled only by explicit environment flag. Store raw address fields only where necessary in protected storage; prompts use placeholders or local extraction, no unredacted personal details sent to an LLM.

## Metrics
Separate contact initiated, replied, resolved, recovery action accepted, and delivery verified. Track cost by actual billed model/channel usage; savings estimate is not realized revenue. Evaluation reports action and field-level correctness, safety violations, duplicate writes, and results by language.
