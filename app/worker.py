"""Single-process pilot worker. Polls incrementally; recovers confirmed operations and reminders."""
import asyncio
import os
import logging
from datetime import datetime, timezone, timedelta
from sqlalchemy import select
from app.database import AsyncSessionLocal
from app.models import Conversation, NDREvent, Operation
from app.privacy import decrypt_payload
from app.executor import execute_operation
from app.agent.inactivity import inactivity_action
from app.agent.orchestrator import start_from_event, is_opted_out, send_reply, timeline, acknowledge_outcome
import traceback

log=logging.getLogger("rescueflow.worker")
def seconds(name,default):
    return max(1,int(os.getenv(name,str(default))))

async def maintenance(pool):
    now=datetime.now(timezone.utc)
    reminder=timedelta(seconds=seconds("REMINDER_SECONDS",900))
    handoff=timedelta(seconds=seconds("HANDOFF_SECONDS",900))
    async with AsyncSessionLocal.begin() as session:
        rows=(await session.execute(select(Conversation,NDREvent).join(NDREvent,Conversation.ndr_event_id==NDREvent.id).where(
            Conversation.status=="awaiting_reply",Conversation.human_takeover.is_(False),
            Conversation.last_customer_at.is_(None),Conversation.created_at<=now-reminder
        ).order_by(Conversation.created_at).limit(250).with_for_update(of=Conversation,skip_locked=True))).all()
        for cv,ndr in rows:
            action=inactivity_action(now=now,created_at=cv.created_at,last_customer_at=cv.last_customer_at,
                reminder_sent_at=cv.reminder_sent_at,status=cv.status,human_takeover=cv.human_takeover,
                opted_out=await is_opted_out(session,cv,ndr),reminder_seconds=int(reminder.total_seconds()),handoff_seconds=int(handoff.total_seconds()))
            if action=="remind":
                cv.reminder_sent_at=now
                from app.agent.responses import reply
                send_reply(session,cv,reply("reminder",cv.language));timeline(session,cv,"reminder_sent")
            elif action=="handoff":
                cv.status="needs_review";cv.human_takeover=True
                timeline(session,cv,"no_reply_escalated")
    async with AsyncSessionLocal() as session:
        rows=(await session.execute(select(Operation,Conversation).join(Conversation,Operation.conversation_id==Conversation.id).where(
            Operation.status.in_(["pending","uncertain"]),Operation.attempt_count<4,
            Operation.created_at<=now-timedelta(seconds=30),Conversation.encrypted_tms_key.is_not(None)
        ).order_by(Operation.created_at).limit(10))).all()
        jobs=[(op.id,cv.id,decrypt_payload(cv.encrypted_tms_key)["api_key"],op.action) for op,cv in rows if op.action=="opt_out" or not cv.human_takeover]
    for op,cv,key,action in jobs:
        try:
            outcome=await execute_operation(op,key,pool)
            if action!="opt_out" and outcome["status"]=="succeeded": await acknowledge_outcome(cv,outcome)
        except Exception:
            log.warning("Recovery operation deferred")

async def worker(pool):
    log.warning("RESCUEFLOW WORKER STARTED")
    page = 1
    ticks = 0

    while True:
        key = os.getenv("TMS_API_KEY", "").strip()

        polling_enabled = (
            os.getenv("ENABLE_POLLING", "true").lower() == "true"
        )

        if key and polling_enabled:
            try:
                data = await pool.for_key(key).ndr_page(page=page)

                events = data.get("data", [])

                log.info(
                    "TMS polling succeeded: page=%s, events=%s",
                    page,
                    len(events),
                )

                for event in events:
                    try:
                        await start_from_event(event, key)
                    except Exception as exc:
                        log.error(
                            "Shipment processing failed: %s | "
                            "Missing field: %s | Event keys: %s\n%s",
                             type(exc).__name__,
                             str(exc),
                             list(event.keys()),
                             traceback.format_exc(),
                        )

                next_page = data.get("next_page")

                page = (
                    next_page
                    if isinstance(next_page, int) and next_page > page
                    else 1
                )

            except asyncio.CancelledError:
                raise

            except Exception as exc:
                log.warning(
                    "TMS polling deferred: %s, status=%s",
                    type(exc).__name__,
                    getattr(exc, "status", None),
                )

        elif not key and ticks % 10 == 0:
            log.warning("TMS polling disabled: API key not configured")

        if ticks % 3 == 0:
            try:
                await maintenance(pool)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning(
                    "Worker maintenance deferred: %s",
                    type(exc).__name__,
                )

        ticks += 1
        await asyncio.sleep(seconds("POLL_SECONDS", 8))
