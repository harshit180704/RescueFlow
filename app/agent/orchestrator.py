"""Transactional conversation state and TMS boundary."""
import os
from datetime import datetime, timezone
from uuid import UUID
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from app.database import AsyncSessionLocal
from app.executor import execute_operation
from app.ingestion import normalize_event, tenant_fingerprint
from app.integrations.tms import TMSError
from app.ledger import queue_in_session
from app.models import Conversation, NDREvent, Message, Operation, TimelineEvent, OptOut
from app.privacy import encrypt_payload, decrypt_payload
from app.agent.decision import decide
from app.agent.understanding import understand
from app.agent.responses import opening_message, reply, localized_slot
from app.config import choose_language, brand_policy

def timeline(session,conversation,event_type,source="system"):
    session.add(TimelineEvent(conversation_id=conversation.id,event_type=event_type,source=source))

def save_message(session,conversation,sender,text,message_id=None):
    payload={"text":text}
    if message_id is not None:
        payload["message_id"]=str(message_id)
    session.add(Message(conversation_id=conversation.id,sender=sender,encrypted_content=encrypt_payload(payload)))

def send_reply(session,conversation,text):
    save_message(session,conversation,"agent",text)
    timeline(session,conversation,"agent_replied","agent")
    return [{"text":text}]

async def is_opted_out(session,conversation,ndr):
    return conversation.opted_out_at is not None or bool(ndr.customer_ref and await session.get(OptOut,(ndr.tenant_id,ndr.customer_ref)))

async def persist_opt_out(session,conversation,ndr):
    if conversation.opted_out_at is None:
        conversation.opted_out_at=datetime.now(timezone.utc)
        timeline(session,conversation,"customer_opted_out","customer")
    conversation.status="opted_out";conversation.pending_action=None;conversation.pending_payload=None
    if ndr.customer_ref:
        await session.execute(insert(OptOut).values(tenant_id=ndr.tenant_id,customer_ref=ndr.customer_ref).on_conflict_do_nothing())

async def start_from_event(event,api_key,remote_optout=False):
    tenant=tenant_fingerprint(api_key)
    record=normalize_event(event,tenant,os.environ["PII_HASH_KEY"])
    async with AsyncSessionLocal.begin() as session:
        await session.execute(insert(NDREvent).values(record).on_conflict_do_nothing(constraint="uq_tenant_ndr"))
        ndr=await session.scalar(select(NDREvent).where(NDREvent.tenant_id==tenant,NDREvent.ndr_id==record["ndr_id"]).with_for_update())
        cv=await session.scalar(select(Conversation).where(Conversation.ndr_event_id==ndr.id).with_for_update())
        created=cv is None
        if created:
            cv=Conversation(ndr_event_id=ndr.id,language=choose_language(ndr.preferred_language or "en",ndr.brand),encrypted_tms_key=encrypt_payload({"api_key":api_key}))
            session.add(cv);await session.flush();timeline(session,cv,"conversation_created")
        elif not cv.encrypted_tms_key: cv.encrypted_tms_key=encrypt_payload({"api_key":api_key})
        if remote_optout or event.get("opted_out") is True or await is_opted_out(session,cv,ndr):
            await persist_opt_out(session,cv,ndr);messages=[]
        elif created:
            text=opening_message(ndr.reason_code,ndr.brand,cv.language)
            if brand_policy(ndr.brand)["tone"]=="formal":
                text={"en":"Delivery support: ","hinglish":"Delivery support: ","hi":"डिलीवरी सहायता: ","ta":"டெலிவரி உதவி: "}[cv.language]+text
            messages=send_reply(session,cv,text);timeline(session,cv,"outreach_created")
        else:
            prior=await session.scalar(select(Message).where(Message.conversation_id==cv.id,Message.sender=="agent").order_by(Message.id.desc()).limit(1))
            messages=[decrypt_payload(prior.encrypted_content)] if prior else []
        return {"conversation_id":str(cv.id),"messages":messages}

async def start_conversation(awb,api_key,pool):
    client=pool.for_key(api_key)
    page=1; seen=set()
    while page is not None:
        if not isinstance(page,int) or page in seen: raise TMSError(None)
        seen.add(page)
        data=await client.ndr_page(page=page,awb=awb)
        event=next((e for e in data.get("data",[]) if e["awb"]==awb),None)
        if event:
            ship=await client.shipment(awb)
            return await start_from_event(event,api_key,ship.get("opted_out") is True)
        page=data["next_page"]
    # A previous successful write may have removed the open NDR from the feed.
    # Return the existing conversation only after authenticating this shipment via TMS.
    await client.shipment(awb)
    async with AsyncSessionLocal() as session:
        row=(await session.execute(select(Conversation,NDREvent).join(NDREvent,Conversation.ndr_event_id==NDREvent.id).where(NDREvent.tenant_id==tenant_fingerprint(api_key),NDREvent.awb==awb).order_by(Conversation.created_at.desc()).limit(1))).one_or_none()
        if not row: raise LookupError("Open NDR not found")
        cv,ndr=row
        if await is_opted_out(session,cv,ndr): return {"conversation_id":str(cv.id),"messages":[]}
        prior=await session.scalar(select(Message).where(Message.conversation_id==cv.id,Message.sender=="agent").order_by(Message.id.desc()).limit(1))
        return {"conversation_id":str(cv.id),"messages":[decrypt_payload(prior.encrypted_content)] if prior else []}

async def acknowledge_outcome(conversation_id,outcome):
    async with AsyncSessionLocal.begin() as session:
        cv=await session.scalar(select(Conversation).where(Conversation.id==conversation_id).with_for_update())
        if not cv: return []
        ndr=await session.get(NDREvent,cv.ndr_event_id)
        if cv.human_takeover or await is_opted_out(session,cv,ndr): return []
        if outcome["status"]!="succeeded": return send_reply(session,cv,reply("review",cv.language))
        prior=await session.scalar(select(TimelineEvent.id).where(TimelineEvent.conversation_id==cv.id,TimelineEvent.event_type=="resolution_acknowledged").limit(1))
        if prior: return []
        action=outcome["action"]; values={}
        if action=="reattempt":
            op=await session.get(Operation,UUID(outcome["operation_id"]))
            data=decrypt_payload(op.encrypted_payload)
            values={"date":data["date"],"slot":localized_slot(data["slot"],cv.language)}
        text=reply("success_"+action,cv.language,**values)
        if action=="prepaid":
            result=outcome.get("result") or {}; link=result.get("payment_link") or result.get("payment_url")
            if isinstance(link,str) and link.startswith("https://"): text+="\n"+link
        timeline(session,cv,"resolution_acknowledged")
        return send_reply(session,cv,text)

async def process_message(conversation_id,text,pool,message_id=None):
    op_id=None; stop_response=None
    async with AsyncSessionLocal.begin() as session:
        cv=await session.scalar(select(Conversation).where(Conversation.id==conversation_id).with_for_update())
        if not cv: raise LookupError("Conversation not found")
        ndr=await session.get(NDREvent,cv.ndr_event_id)
        if await is_opted_out(session,cv,ndr): return []
        if not cv.encrypted_tms_key: raise ValueError("Conversation credentials unavailable")
        key=decrypt_payload(cv.encrypted_tms_key)["api_key"]
        if tenant_fingerprint(key)!=ndr.tenant_id: raise ValueError("Tenant mismatch")
        if message_id is not None:
            previous=(await session.scalars(
                select(Message.encrypted_content).where(
                    Message.conversation_id==cv.id,
                    Message.sender=="customer"
                )
            )).all()
            if any(decrypt_payload(item).get("message_id")==str(message_id) for item in previous):
                return []
        save_message(session,cv,"customer",text,message_id=message_id)
        cv.last_customer_at=datetime.now(timezone.utc);timeline(session,cv,"customer_replied","customer")
        intent=understand(text,cv.language,cv.pending_action)
        if intent.kind=="opt_out":
            cv.language=choose_language(intent.language,ndr.brand)
            await persist_opt_out(session,cv,ndr)
            op_id=await queue_in_session(session,cv,"opt_out",{})
            stop_response=send_reply(session,cv,reply("opt_out",cv.language))
        elif cv.human_takeover or cv.status in {"closed","resolved","opted_out"}: return []
        elif cv.status in {"write_pending","needs_review"}:
            existing=await session.scalar(select(Operation).where(Operation.conversation_id==cv.id,Operation.scope=="resolution"))
            if intent.kind=="confirm" and existing and existing.status in {"pending","uncertain"}: op_id=existing.id
            else: return send_reply(session,cv,reply("review",cv.language))
        else:
            draft=decrypt_payload(cv.pending_payload) if cv.pending_payload else {}
            decision=await decide(text,language=cv.language,status=cv.status,action=cv.pending_action,draft=draft,reason=ndr.reason_code,city=ndr.city,brand=ndr.brand,check_pin=pool.for_key(key).pincode)
            cv.language=decision.language;cv.status=decision.status
            if decision.execute:
                op_id=await queue_in_session(session,cv,decision.action,decision.payload)
                timeline(session,cv,"customer_confirmed","customer")
                cv.pending_action=cv.pending_payload=None
            else:
                cv.pending_action=decision.action;cv.pending_payload=encrypt_payload(decision.payload) if decision.action else None
                if decision.outcome: timeline(session,cv,decision.outcome,"agent")
                return send_reply(session,cv,decision.text)
    # Confirmation and opt-out are already committed. Stable operation ID is reused on failures.
    outcome=await execute_operation(op_id,key,pool)
    if stop_response is not None: return stop_response
    return await acknowledge_outcome(conversation_id,outcome)
