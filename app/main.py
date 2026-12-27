"""RescueFlow HTTP API and browser demo. All tenant credentials stay server-side."""
import os
import asyncio
import contextlib
import hmac
import re
from pathlib import Path
from contextlib import asynccontextmanager
from uuid import UUID
from datetime import datetime, timezone

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, Header, Depends, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select, func, text, or_
from app.database import engine, AsyncSessionLocal
from app.integrations.tms import BASE_URL, TMSClientPool, TMSError
from app.agent.orchestrator import (start_conversation,process_message,is_opted_out,timeline,save_message)
from app.ingestion import tenant_fingerprint
from app.models import Conversation, NDREvent, Message, Operation, TimelineEvent
from app.privacy import decrypt_payload
from app.worker import worker
load_dotenv()

@asynccontextmanager
async def lifespan(app):
    async with httpx.AsyncClient(base_url=os.getenv("TMS_BASE_URL",BASE_URL),timeout=15) as http:
        app.state.tms_pool=TMSClientPool(http)
        task=asyncio.create_task(worker(app.state.tms_pool)) if os.getenv("ENABLE_WORKER","true").lower()=="true" else None
        try: yield
        finally:
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError): await task
            await engine.dispose()
app=FastAPI(title="RescueFlow",version="1.0",lifespan=lifespan)
class StartRequest(BaseModel):
    awb:str=Field(min_length=1,max_length=100)
    tms_api_key:SecretStr
class ChatRequest(BaseModel):
    text:str=Field(min_length=1,max_length=3000)
    message_id:UUID|None=None
class TakeoverRequest(BaseModel):
    enabled:bool
class OpsStartRequest(BaseModel):
    awb:str=Field(min_length=1,max_length=100)

@app.exception_handler(RequestValidationError)
async def invalid(request,exc):
    return JSONResponse(status_code=422,content={"detail":"Invalid request data"})

@app.exception_handler(TMSError)
async def tms_error(request,exc):
    status=404 if exc.status==404 else 503
    return JSONResponse(status_code=status,content={"detail":"TMS request unavailable or shipment not found"})

@app.exception_handler(LookupError)
async def not_found(request,exc):
    return JSONResponse(status_code=404,content={"detail":"Shipment or conversation not found"})

@app.middleware("http")
async def sanitize_errors(request,call_next):
    # Catch unhandled failures here so the ASGI server does not print PII-bearing tracebacks.
    try:
        response=await call_next(request)
    except Exception:
        response=JSONResponse(status_code=500,content={"detail":"Unable to complete request; operations review required"})
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"]="no-store"
    return response

def require_eval():
    if os.getenv("ENABLE_EVAL_HOOKS","false").lower()!="true": raise HTTPException(404,"Not found")

def ops_key(x_ops_key:str|None=Header(default=None)):
    configured=os.getenv("OPS_ACCESS_TOKEN","")
    if os.getenv("PUBLIC_DEMO","false").lower()!="true":
        if not configured or not hmac.compare_digest(x_ops_key or "",configured): raise HTTPException(401,"Operations access required")
    key=os.getenv("TMS_API_KEY","").strip()
    if not key: raise HTTPException(503,"Demo tenant not configured")
    return key

@app.get("/health")
async def health():
    async with AsyncSessionLocal() as session: await session.execute(text("SELECT 1"))
    return {"status":"ok","service":"rescueflow"}

@app.post("/api/eval/conversations")
async def eval_start(body:StartRequest,request:Request):
    require_eval()
    return await start_conversation(body.awb,body.tms_api_key.get_secret_value(),request.app.state.tms_pool)

@app.post("/api/eval/conversations/{conversation_id}/messages")
async def eval_message(conversation_id:UUID,body:ChatRequest,request:Request):
    require_eval()
    return {"messages":await process_message(conversation_id,body.text,request.app.state.tms_pool,message_id=body.message_id)}

async def chat_record(session,conversation_id,tenant=None,lock=False):
    q=select(Conversation,NDREvent).join(NDREvent,Conversation.ndr_event_id==NDREvent.id).where(Conversation.id==conversation_id)
    if tenant is not None: q=q.where(NDREvent.tenant_id==tenant_fingerprint(tenant))
    if lock:q=q.with_for_update(of=Conversation)
    row=(await session.execute(q)).one_or_none()
    if not row:raise HTTPException(404,"Conversation not found")
    return row

def iso(value):return value.isoformat() if value else None
def mask(value):
    # Ops demo masks phone-like strings and email addresses. Address fields stay in
    # encrypted records, never exported via ops logs. Customer chat shows own content.
    value=re.sub(r"(?<!\d)(?:\+?91[ -]?)?[6-9]\d{9}(?!\d)","[PHONE]",value)
    value=re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}","[EMAIL]",value)
    if re.search(r"(?i)\b(flat|house|plot|sector|landmark|pincode|address)\b",value) and re.search(r"\d",value):
        return "[Address-related message withheld from ops preview]"
    return value

async def messages(session,cv,masked=False):
    rows=(await session.scalars(select(Message).where(Message.conversation_id==cv.id).order_by(Message.id))).all()
    return [{"sender":m.sender,"text":mask(decrypt_payload(m.encrypted_content)["text"]) if masked else decrypt_payload(m.encrypted_content)["text"],"at":iso(m.created_at)} for m in rows]

@app.get("/api/chat/{conversation_id}")
async def chat(conversation_id:UUID):
    async with AsyncSessionLocal() as session:
        cv,ndr=await chat_record(session,conversation_id)
        return {"conversation_id":str(cv.id),"brand":ndr.brand,"awb":ndr.awb,"status":cv.status,"language":cv.language,"human_takeover":cv.human_takeover,"opted_out":await is_opted_out(session,cv,ndr),"messages":await messages(session,cv)}

@app.post("/api/chat/{conversation_id}/messages")
async def chat_message(conversation_id:UUID,body:ChatRequest,request:Request):
    return {"messages":await process_message(conversation_id,body.text,request.app.state.tms_pool,message_id=body.message_id)}

@app.get("/api/ops/shipments")
async def shipments(q:str="",brand:str="",reason:str="",status:str="",page:int=Query(1,ge=1),limit:int=Query(50,ge=1,le=100),key:str=Depends(ops_key)):
    async with AsyncSessionLocal() as session:
        stmt=select(NDREvent,Conversation,Operation).outerjoin(Conversation,Conversation.ndr_event_id==NDREvent.id).outerjoin(Operation,(Operation.conversation_id==Conversation.id)&(Operation.scope=="resolution")).where(NDREvent.tenant_id==tenant_fingerprint(key))
        if q:stmt=stmt.where(or_(NDREvent.awb.ilike("%"+q[:100]+"%"),NDREvent.brand.ilike("%"+q[:100]+"%")))
        if brand:stmt=stmt.where(NDREvent.brand==brand)
        if reason:stmt=stmt.where(NDREvent.reason_code==reason)
        if status=="uncontacted":stmt=stmt.where(Conversation.id.is_(None))
        elif status:stmt=stmt.where(Conversation.status==status)
        total=await session.scalar(select(func.count()).select_from(stmt.subquery()))
        rows=(await session.execute(stmt.order_by(NDREvent.attempted_at.desc()).offset((page-1)*limit).limit(limit))).all()
        brands=(await session.scalars(select(NDREvent.brand).where(NDREvent.tenant_id==tenant_fingerprint(key)).distinct().order_by(NDREvent.brand))).all()
        items=[{"awb":n.awb,"brand":n.brand,"city":n.city,"reason":n.reason_code,"attempt":n.attempt_no,"attempted_at":iso(n.attempted_at),"conversation_id":str(c.id) if c else None,"status":c.status if c else "uncontacted","language":c.language if c else n.preferred_language,"takeover":c.human_takeover if c else False,"action":o.action if o else None,"write_status":o.status if o else None} for n,c,o in rows]
        return {"data":items,"total":total,"page":page,"brands":brands}

@app.get("/api/ops/metrics")
async def metrics(key:str=Depends(ops_key)):
    async with AsyncSessionLocal() as session:
        tenant=tenant_fingerprint(key)
        rows=(await session.execute(select(NDREvent,Conversation,Operation).outerjoin(Conversation,Conversation.ndr_event_id==NDREvent.id).outerjoin(Operation,(Operation.conversation_id==Conversation.id)&(Operation.scope=="resolution")).where(NDREvent.tenant_id==tenant))).all()
        contacted=await session.scalar(select(func.count(func.distinct(TimelineEvent.conversation_id))).join(Conversation,TimelineEvent.conversation_id==Conversation.id).join(NDREvent,Conversation.ndr_event_id==NDREvent.id).where(NDREvent.tenant_id==tenant,TimelineEvent.event_type=="outreach_created")) or 0
        resolved=sum(o is not None and o.status=="succeeded" for _,c,o in rows)
        rescued=sum(o is not None and o.status=="succeeded" and o.action in {"reattempt","address_update","prepaid"} for _,c,o in rows)
        durations=[max(0,(c.resolved_at-c.created_at).total_seconds()/60) for _,c,o in rows if c and c.resolved_at and o and o.status=="succeeded"]
        outbound=await session.scalar(select(func.count(Message.id)).join(Conversation,Message.conversation_id==Conversation.id).join(NDREvent,Conversation.ndr_event_id==NDREvent.id).where(NDREvent.tenant_id==tenant,Message.sender.in_(["agent","operator"])))
        cost=round((outbound or 0)*float(os.getenv("ESTIMATED_MESSAGE_COST_INR","0.25")),2)
        status_counts={}
        for _,c,_ in rows:
            status=c.status if c else "uncontacted";status_counts[status]=status_counts.get(status,0)+1
        # Rescued means confirmed recovery action, not verified delivery.
        return {"total":len(rows),"contacted":contacted,"resolved":resolved,"rescued":rescued,
                "rescued_pct":round(100*rescued/contacted,1) if contacted else 0,
                "avg_resolution_minutes":round(sum(durations)/len(durations),1) if durations else None,
                "estimated_message_cost":cost,"estimated_cost_per_rescue":round(cost/rescued,2) if rescued else None,
                "estimated_rto_cost_avoided":rescued*175,"status_counts":status_counts}

@app.post("/api/ops/start")
async def ops_start(body:OpsStartRequest,request:Request,key:str=Depends(ops_key)):
    return await start_conversation(body.awb,key,request.app.state.tms_pool)

@app.get("/api/ops/conversations/{conversation_id}")
async def ops_detail(conversation_id:UUID,key:str=Depends(ops_key)):
    async with AsyncSessionLocal() as session:
        cv,n=await chat_record(session,conversation_id,key)
        events=(await session.scalars(select(TimelineEvent).where(TimelineEvent.conversation_id==cv.id).order_by(TimelineEvent.id))).all()
        ops=(await session.scalars(select(Operation).where(Operation.conversation_id==cv.id).order_by(Operation.created_at))).all()
        return {"awb":n.awb,"brand":n.brand,"status":cv.status,"language":cv.language,"human_takeover":cv.human_takeover,"opted_out":await is_opted_out(session,cv,n),"messages":await messages(session,cv,masked=True),
                "timeline":[{"event":"ndr_received","source":"TMS","at":iso(n.attempted_at)}]+[{"event":e.event_type,"source":e.source,"at":iso(e.created_at)} for e in events],
                "operations":[{"action":o.action,"status":o.status,"attempts":o.attempt_count} for o in ops]}

@app.post("/api/ops/conversations/{conversation_id}/takeover")
async def takeover(conversation_id:UUID,body:TakeoverRequest,key:str=Depends(ops_key)):
    async with AsyncSessionLocal.begin() as session:
        cv,n=await chat_record(session,conversation_id,key,lock=True)
        if await is_opted_out(session,cv,n):raise HTTPException(409,"Customer opted out")
        cv.human_takeover=body.enabled
        timeline(session,cv,"operator_takeover" if body.enabled else "operator_released","operator")
        return {"human_takeover":cv.human_takeover}

@app.post("/api/ops/conversations/{conversation_id}/messages")
async def operator_message(conversation_id:UUID,body:ChatRequest,key:str=Depends(ops_key)):
    async with AsyncSessionLocal.begin() as session:
        cv,n=await chat_record(session,conversation_id,key,lock=True)
        if await is_opted_out(session,cv,n):raise HTTPException(409,"Customer opted out")
        if not cv.human_takeover:raise HTTPException(409,"Take over the conversation first")
        from app.agent.understanding import understand
        if understand(body.text,cv.language).kind=="no_promise":raise HTTPException(400,"Unauthorized benefit claims are not permitted")
        save_message(session,cv,"operator",body.text);timeline(session,cv,"operator_replied","operator")
        return {"status":"sent"}

@app.get("/",include_in_schema=False)
async def home(request:Request):
    page = "index.html" if request.query_params.get("cid") or request.query_params.get("ops")=="1" else "demo.html"
    return FileResponse(Path(__file__).parent/"static"/page)

@app.get("/api/demo/metrics")
async def demo_metrics():
    key=os.getenv("TMS_API_KEY","").strip()
    if not key:
        raise HTTPException(503,"Sandbox unavailable")
    return await metrics(key=key)

class DemoMessage(BaseModel):
    text:str=Field(min_length=1,max_length=3000)
    status:str="awaiting_reply"
    action:str|None=None
    draft:dict[str,str]=Field(default_factory=dict)
    language:str="en"
    reason:str="CUSTOMER_NOT_REACHABLE"

@app.post("/api/demo/message")
async def demo_message(body:DemoMessage):
    from app.agent.decision import decide

    async def check_pin(pin):
        return {"valid":True,"serviceable":True}

    d=await decide(body.text,language=body.language,status=body.status,
        action=body.action,draft=body.draft,reason=body.reason,
        city="Delhi",check_pin=check_pin)

    if d.execute:
        return {"text":"Demo completed: "+str(d.action)+
        " confirmed. No live shipment was modified.",
        "status":"opted_out" if d.action=="opt_out" else "resolved",
        "action":None,"draft":{},"language":d.language}

    return {"text":d.text,"status":d.status,"action":d.action,
        "draft":d.payload,"language":d.language}

