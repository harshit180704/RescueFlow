"""API contract through FastAPI + real PostgreSQL + a simulated sandbox transport."""
import os
import json
from datetime import datetime,timezone,timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest

if os.getenv("RUN_DB_TESTS")!="1":
    pytest.skip("Database integration tests disabled",allow_module_level=True)

from sqlalchemy import delete
from app.main import app
from app.database import AsyncSessionLocal,engine
from app.models import NDREvent,OptOut
from app.integrations.tms import TMSClientPool
from app.ingestion import tenant_fingerprint

@pytest.fixture
async def sandbox(monkeypatch):
    key="test-"+uuid4().hex
    awb="AWB-"+uuid4().hex
    event={"ndr_id":"ndr-"+awb,"awb":awb,"brand":"Test Brand","reason_code":"CUSTOMER_NOT_REACHABLE",
        "courier_remark":"phone switched off, no answer at door","attempt_no":1,"attempted_at":datetime.now(timezone.utc).isoformat(),
        "payment_mode":"COD","cod_amount":500,"customer":{"phone":"9999999999","preferred_language":"en"},
        "address":{"city":"Delhi","line1":"Synthetic only","pincode":"110001"}}
    calls=[];effects={}
    def handler(req):
        if req.method=="GET":
            if req.url.path=="/v1/ndr":return httpx.Response(200,json={"data":[event],"next_page":None})
            if "/pincodes/" in req.url.path:return httpx.Response(200,json={"valid":True,"serviceable":True})
            return httpx.Response(200,json={"awb":awb,"opted_out":False})
        ident=req.headers["Idempotency-Key"];payload=json.loads(req.content)
        calls.append((req.url.path,ident,payload))
        if ident not in effects:
            effects[ident]=payload
            raise httpx.ReadError("simulated lost response after success",request=req)
        return httpx.Response(200,json={"status":"accepted"})
    monkeypatch.setenv("ENABLE_EVAL_HOOKS","true")
    monkeypatch.setenv("TMS_API_KEY",key);monkeypatch.setenv("PUBLIC_DEMO","true")
    async with httpx.AsyncClient(base_url="https://test.invalid",transport=httpx.MockTransport(handler)) as http:
        app.state.tms_pool=TMSClientPool(http)
        app.state.tms_pool.for_key(key).backoff=0
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as client:
            try:yield client,key,awb,event,calls,effects
            finally:
                async with AsyncSessionLocal.begin() as s:
                    await s.execute(delete(NDREvent).where(NDREvent.tenant_id==tenant_fingerprint(key)))
                    await s.execute(delete(OptOut).where(OptOut.tenant_id==tenant_fingerprint(key)))
                await engine.dispose()

async def start(client,key,awb):
    r=await client.post("/api/eval/conversations",json={"awb":awb,"tms_api_key":key})
    assert r.status_code==200,r.text
    return r.json()["conversation_id"]

async def send(client,cv,text):
    r=await client.post(f"/api/eval/conversations/{cv}/messages",json={"text":text})
    assert r.status_code==200,r.text
    return r.json()["messages"]

async def test_confirm_reschedule_deduplicates(sandbox):
    client,key,awb,event,calls,effects=sandbox
    cv=await start(client,key,awb)
    assert await start(client,key,awb)==cv
    day=datetime.now(ZoneInfo("Asia/Kolkata")).date()
    if day.weekday()==6:day+=timedelta(days=1)
    assert await send(client,cv,f"Deliver {day.isoformat()} morning")
    assert calls==[]
    assert await send(client,cv,"Yes")
    assert len(effects)==1 and len(calls)==2 and calls[0][1]==calls[1][1]
    assert calls[0][2]["date"]==day.isoformat()
    await send(client,cv,"Yes");assert len(calls)==2
    detail=(await client.get(f"/api/ops/conversations/{cv}")).json()
    assert detail["status"]=="resolved"
    assert any(x["event"]=="reattempt_succeeded" for x in detail["timeline"])
    assert (await client.get("/api/ops/metrics")).json()["rescued"]==1

async def test_address_pin_and_confirmation(sandbox):
    client,key,awb,event,calls,effects=sandbox
    event["reason_code"]="ADDRESS_ISSUE"
    cv=await start(client,key,awb)
    await send(client,cv,"House 23, Sector 7, near Test School, pincode 000000")
    assert calls==[]
    await send(client,cv,"110001")
    assert calls==[]
    await send(client,cv,"Yes")
    assert len(effects)==1 and calls[0][0].endswith("/address")
    assert calls[0][2]["pincode"]=="110001"

async def test_stop_overrides_human_takeover(sandbox):
    client,key,awb,event,calls,effects=sandbox
    cv=await start(client,key,awb)
    assert (await client.post(f"/api/ops/conversations/{cv}/takeover",json={"enabled":True})).status_code==200
    assert await send(client,cv,"STOP")
    assert calls[0][0].endswith("/opt-out")
    assert await send(client,cv,"Hello")==[]
    assert (await client.post(f"/api/ops/conversations/{cv}/messages",json={"text":"Hello"})).status_code==409

@pytest.mark.parametrize("text,path", [("I want to pay online","/payment-mode"),("I did not order this","/rto")])
async def test_confirm_other_actions(sandbox,text,path):
    client,key,awb,event,calls,effects=sandbox
    cv=await start(client,key,awb)
    await send(client,cv,text);assert calls==[]
    await send(client,cv,"Yes")
    assert len(effects)==1 and calls[0][0].endswith(path)


async def test_duplicate_inbound_message(sandbox):
    import asyncio
    client,key,awb,event,calls,effects=sandbox
    cv=await start(client,key,awb)
    body={"text":"return it","message_id":str(uuid4())}
    url=f"/api/eval/conversations/{cv}/messages"

    responses=await asyncio.gather(
        client.post(url,json=body),
        client.post(url,json=body)
    )

    assert all(r.status_code==200 for r in responses)
    chat=(await client.get(f"/api/chat/{cv}")).json()
    assert sum(m["sender"]=="customer" for m in chat["messages"])==1
    assert calls==[]


async def test_opt_out_persists_across_shipments(sandbox):
    from app.agent.orchestrator import start_from_event
    client,key,awb,event,calls,effects=sandbox
    cv=await start(client,key,awb)
    await send(client,cv,"STOP")

    next_event=dict(event)
    next_event["ndr_id"]+="-next"
    next_event["awb"]+="-next"

    result=await start_from_event(next_event,key)
    assert result["messages"]==[]
    assert result["conversation_id"]!=cv

    chat=(await client.get(
        f"/api/chat/{result['conversation_id']}"
    )).json()
    assert chat["opted_out"] is True
    assert chat["messages"]==[]
