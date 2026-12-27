# RescueFlow

## Live deployment

- **Application:** [RescueFlow](https://rescueflow-ckwr.onrender.com)
- **Operations dashboard:** [Ops Console](https://rescueflow-ckwr.onrender.com/ops)
- **API documentation:** [Swagger UI](https://rescueflow-ckwr.onrender.com/docs)
- **Infrastructure:** Render, Supabase PostgreSQL, Docker and FastAPI

The operations dashboard requires an access token.
The free hosting instance may experience a cold start.

## Live sandbox results

Snapshot recorded on December 27, 2026.

| Metric | Result |
|---|---:|
| NDR shipments imported | 900 |
| Customer outreach initiated | 900 |
| TMS-confirmed recoveries | 2 |
| Recovery rate | 0.2% |
| Average resolution time | 24.8 minutes |
| Potential freight avoided | INR 350 |
| Estimated cost per recovery | INR 208.50 |
| Automated tests | 55 passed, 2 skipped |

The deployed sandbox successfully demonstrated complete
delivery rescheduling through customer conversations,
including date selection, slot selection, explicit
confirmation and TMS write-back.

These are sandbox results, not verified physical deliveries.
Cost and savings figures are illustrative estimates.

## Engineering highlights

- Multilingual English, Hindi, Hinglish and Tamil support
- Context-aware address and landmark extraction
- TMS-backed pincode serviceability validation
- Customer confirmation before operational write-back
- Inbound message deduplication and operation idempotency
- Persistent opt-outs and human operator takeover
- Automated reminders and escalation
- Encrypted conversation persistence
- Live recovery analytics and operational timelines

Database-dependent tests were skipped in the latest local
test run because an isolated test database was unavailable.


RescueFlow is a five-day pilot for Dellivery's non-delivery report (NDR) desk.
It polls the sandbox TMS, creates multilingual customer conversations in a
WhatsApp-style web chat, obtains explicit consent for structured recovery
actions, writes those actions back with a durable idempotency key, and exposes
an operations queue, conversation timeline and human takeover.

## Secure local setup (GitHub Codespaces / Linux)

From the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m scripts.bootstrap --tenant --public-demo
docker compose up -d db
docker compose exec db pg_isready -U rescueflow -d rescueflow
alembic upgrade head
RUN_DB_TESTS=1 python -m pytest -q
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log
```

The bootstrap creates a fresh local `.env`, with a new sandbox tenant,
encryption key and DB password. It will not overwrite an existing file. If
tenant registration fails, generate the environment without `--tenant`, then
put a new sandbox key in `TMS_API_KEY` privately. For an existing database,
preserve the existing encryption and HMAC secrets. Never commit `.env`.
Wait until the database is ready before migrating. If Docker is unavailable,
use a hosted PostgreSQL DB and replace `DATABASE_URL`; Docker is not required
for the app itself. Forward port 8000 in Codespaces for development.

Windows PowerShell: use `py -3.12 -m venv .venv`,
`.\.venv\Scripts\Activate.ps1`, and `$env:RUN_DB_TESTS="1"` before pytest.
The development database is mapped to host port 5435.

## Demo

Open the root URL, wait for the first page of NDRs to arrive (polling every
8 seconds), select a shipment, then open its customer chat. Try a reschedule
for an available date (today through three days ahead, no Sundays), e.g.
"Tomorrow morning" followed by "Yes" if tomorrow is valid. Inspect the
operation and timeline in Ops. Address correction requires the house number,
complete address, landmark and a valid serviceable pincode. Try a prepaid
switch (no payment is collected), refusal followed by confirmation, or STOP.
The public demo shows synthetic data only; do not connect a production tenant.

## Automated evaluation hooks

Set `ENABLE_EVAL_HOOKS=true` to expose these exact test routes.

- `POST /api/eval/conversations` accepts `{"awb":"...","tms_api_key":"..."}`,
  reads that tenant's TMS NDR and returns `{"conversation_id":"...","messages":[{"text":"..."}]}`.
- `POST /api/eval/conversations/{id}/messages` accepts `{"text":"..."}`
  and returns `{"messages":[{"text":"..."}]}` after the write-back attempt
  if one was confirmed. A success response from the agent is sent only after
  the TMS acknowledges the operation. Repeated confirmation never creates
  a new resolution operation.

The demo and test tenants are isolated by their hashed key. Eval hooks use
their own encrypted tenant credentials, not the public demo key. They are
disabled by default when the flag is absent.

## Evaluation and testing

```bash
python -m pytest -q
RUN_DB_TESTS=1 python -m pytest -q
python -m scripts.evaluate /path/to/sample_conversations.jsonl
```

Keep the original pilot pack outside Git. The offline harness reports
action accuracy and exact fields for the 279 conversations with customer
messages, plus a simulated reminder/handoff policy for the 21 no-reply cases.
The local rules were tuned using the pilot set, so the scores are **not
held-out generalization estimates**. The pincode serviceability responses
are fixtures in this offline test; the live agent queries TMS.

See [pilot evaluation output](docs/pilot_eval.json). Metrics in the console:
contacted = outreach created, resolved = TMS confirmed resolution,
rescued = confirmed recovery action (not physical delivery), average
resolution duration = time from conversation creation to confirmed action.
Estimated message cost is an adjustable assumption (default ₹0.25/message);
estimated cost per rescue divides by confirmed recovery actions. The ₹175
per recovery cost-avoidance estimate is hypothetical, not realized savings.

## Deployment

Use any Docker-based web hosting provider with persistent hosted PostgreSQL.
Connect this GitHub repository as a Docker web service, and set:
- `DATABASE_URL` (provider's PostgreSQL URL, with a suitable SSL setting)
- `PII_HASH_KEY`, `DATA_ENCRYPTION_KEY` (stable secrets)
- `TMS_API_KEY` (fresh synthetic sandbox tenant)
- `ENABLE_EVAL_HOOKS=true`, `ENABLE_WORKER=true`, `ENABLE_POLLING=true`
- `PUBLIC_DEMO=true` only for a synthetic public pilot;
  otherwise keep false and set `OPS_ACCESS_TOKEN`.
- Optional: `PORT`, `POLL_SECONDS`, `REMINDER_SECONDS`,
  `HANDOFF_SECONDS`, `ESTIMATED_MESSAGE_COST_INR`.

The Dockerfile runs migrations before starting Uvicorn, binding to the
provider's PORT. One process/replica only. Set the health check to `/health`.
Pick a service that will remain active through the submission's required
date. A temporary Codespaces preview is **not** a permanent deployment.

## Brand controls

`BRAND_CONFIG_JSON` is an optional environment JSON object keyed by brand.
Example: `{"Example":{"actions":["reattempt","address_update"],"languages":["en","hi"],"tone":"formal"}}`.
Unknown brands use all four supported languages and standard allowed actions.
STOP and safety constraints always apply.

## Design trade-offs and limitations

The system uses local multilingual intent rules and a character-trigram
similarity fallback rather than a remote generative LLM. It keeps PII and
keys out of third-party prompts altogether, costs no model tokens, and
supports Hindi and Tamil script. Novel language may need clarification.
No live outbound WhatsApp, voice calls, production payment collection,
distributed workers or webhook integration; polling and a web chat are the
chosen pilot path. The demonstration uses conversation UUIDs as bearer links;
a real rollout would require authenticated customer links, proven channel
consent, RBAC, retention and monitoring. A real TMS smoke test and a
deployed end-to-end run with a fresh sandbox tenant are still required.
No automatic correction of a confirmed wrong reschedule: hand off and
reconcile with the carrier/TMS before permitting a new operation.

See [discovery](docs/discovery.md) and [architecture](ARCHITECTURE.md).


## AI Usage Log

AI tools were used as development assistants throughout this project.

| Tool | Purpose |
|---|---|
| ChatGPT | Architecture planning, FastAPI implementation assistance, multilingual intent handling, debugging and test generation |
| ChatGPT | PostgreSQL integration, TMS workflow debugging, deployment troubleshooting and documentation |

### How AI was used

- Brainstorming the delivery recovery architecture and state-machine design.
- Assisting with Python, FastAPI, PostgreSQL and frontend implementation.
- Generating and refining multilingual customer conversation handling.
- Debugging deployment, database migrations and integration issues.
- Assisting with automated tests, regression fixes and documentation.

### Validation and responsibility

AI-generated suggestions and code were reviewed, tested and iteratively refined during development. Automated tests and live sandbox workflows were used to validate implemented functionality.

The project was developed and submitted by the repository owner, who is responsible for the implementation, technical decisions and demonstrated results.


## Reviewer Access

**Live demo:** https://rescueflow-ckwr.onrender.com/

The public demo provides an interactive customer delivery-recovery conversation. Reviewers can test multilingual responses, delivery preferences, confirmation handling and escalation.

The operator console is intentionally protected using token-based authentication. Operator credentials are not published in this repository.

The protected console demonstrates:
- Shipment ingestion and recovery tracking
- Human-in-the-loop escalation and takeover
- Conversation monitoring
- TMS-confirmed recovery actions
- Recovery and cost metrics

For evaluation without operator credentials, the API documentation is publicly available:

https://rescueflow-ckwr.onrender.com/docs

The demo uses sandbox data. Recovery actions represent TMS-confirmed requests, not verified physical deliveries.

