# Discovery note — Dellivery NDR rescue pilot

## Users and current workflow
Ritu (operations head) owns RTO, service levels and pilot economics. Fatima and the 40-person NDR desk work from spreadsheets, manually calling customers and resolving exceptions. Karan owns the TMS API and courier-facing updates. Customers need a low-friction, language-appropriate way to resolve failed COD deliveries. Brands bear ₹150–200 in return freight. Around 18% of COD shipments fail first attempt; the desk reaches roughly 35% of NDR customers, often too late. Wrong or repeated reschedules penalize couriers.

## Success metrics and measurement
- Four-week target: pilot-brand RTO rate from 31% to below 24%; validate the denominator and cohort with Ops before comparing. Track actual terminal RTOs from TMS, not chat promises.
- Re-attempt success above 70%: successful deliveries divided by completed re-attempts, excluding pending attempts.
- Median resolution under two hours: elapsed time from NDR creation to confirmed TMS outcome, with unresolved cohort and p90 reported separately.
- Outreach within 30 minutes of failed attempt: report SLA attainment and overdue backlog; distinguish attempted outreach from customer reply. Polling (webhook later), with throttling and outage exceptions visible.
- Cost per rescued shipment: incremental messaging, inference and operational costs divided by verified recovered deliveries; target under ₹10. Report provisional recovery requests separately until delivery outcome is observed.

## Scope and non-scope
Pilot: WhatsApp-style web chat in English, Hindi, Hinglish and Tamil; reason-aware outreach; re-attempts today through three days ahead (IST), no Sundays; address with house number, landmark and serviceable pincode; customer-authorized prepaid switch; confirmed refusal/RTO; one reminder then human escalation; opt-out; searchable Ops queue, timeline and human takeover. Use the sandbox and synthetic demo data. Do not claim real WhatsApp reach, real payments, production access or actual delivered savings. No refunds, discounts, free delivery, autonomous cancellation without consent, arbitrary courier routing, or unapproved payment collection. Voice is optional only if it is a working, consent-aware sandbox feature.

## Risks, mitigations and open decisions
- TMS rate limit, dropped webhooks, transient 500s and ambiguous writes: shared per-key limiter, paginated poll, bounded retry, durable operation ledger and unchanged idempotency key; alert on uncertain outcomes. A 2,000-event initial backfill requires at least 40 page requests and must share capacity with customer writes.
- Bad extraction and ambiguous language: structured intent, validated fields, explicit confirmation, human handoff; no model authority to mutate TMS directly.
- PII and opt-out: minimize access, redact before external inference/logging, never put credentials in Git; suppress outbound messages immediately even if TMS opt-out is awaiting retry.
- Validate in kickoff follow-up: exact RTO denominator, channel consent and retention, brand actions, reminder delay, escalation SLA, TMS serviceability response and delivered-status availability. Pilot defaults: reminder after 15 minutes, handoff after another 15 minutes; confirm with desk before rollout.
