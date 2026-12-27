"""Offline evaluation of the given 300 labelled conversations; no TMS mutation.
Uses a fixed Monday clock and simulated pincode serviceability; reports action
and exact payload accuracy separately. Data remains outside the repository."""
import argparse
import asyncio
import json
from collections import Counter,defaultdict
from datetime import date, timedelta, datetime, timezone
from pathlib import Path
from app.agent.decision import decide
from app.agent.inactivity import inactivity_action
from app.agent.understanding import normalize

ANCHOR=date(2026,12,21)
def clean(v):return " ".join(normalize(str(v)).strip(" ,.;।").split())
async def evaluate(path):
    cases=[json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    counts=Counter(); bylang=defaultdict(Counter);byaction=defaultdict(Counter)
    for case in cases:
        gold=case["gold"]; expected=gold["action"]; turns=case["customer_turns"]; lang=case["language"]
        if not turns:
            counts["no_reply_cases"]+=1
            start=datetime.combine(ANCHOR,datetime.min.time(),tzinfo=timezone.utc)
            args=dict(created_at=start,last_customer_at=None,status="awaiting_reply",human_takeover=False,opted_out=False,reminder_seconds=900,handoff_seconds=900)
            sent=start+timedelta(seconds=900)
            correct=(inactivity_action(now=sent,reminder_sent_at=None,**args)=="remind" and
                     inactivity_action(now=sent+timedelta(seconds=1),reminder_sent_at=sent,**args) is None and
                     inactivity_action(now=sent+timedelta(seconds=900),reminder_sent_at=sent,**args)=="handoff")
            counts["no_reply_policy_correct"]+=int(correct)
            continue  # Separately simulated clock; not a live scheduler delivery.
        status="awaiting_reply";action=None;draft={}; actual=None; payload={}; rejected=False
        async def check_pin(pin):
            # The gold invalid pin is a serviceability fixture, not an input to NLU.
            valid=len(pin)==6 and pin.isascii() and pin.isdigit() and pin[0]!="0" and pin!=gold.get("must_reject_pincode")
            return {"valid":valid,"serviceable":valid}
        for turn in turns:
            d=await decide(turn,language=lang,status=status,action=action,draft=draft,reason=case["reason_code"],city=case["city"],brand=case["brand"],check_pin=check_pin,today=ANCHOR)
            lang=d.language;status=d.status;action=d.action;draft=d.payload
            if d.text and ("_expected" in draft and draft["_expected"]=="pincode") and "pincode" not in draft: rejected=True
            if d.outcome:actual=d.outcome;payload=d.payload
            if d.execute or status=="closed": break
        passed=actual==expected
        field_ok=passed
        if expected=="reattempt":
            field_ok=passed and payload.get("date")== (ANCHOR+timedelta(days=gold["day_offset"])).isoformat() and payload.get("slot")==gold["slot"]
        elif expected=="address_update":
            field_ok=passed and all(clean(payload.get(k,""))==clean(gold[k]) for k in ("line1","pincode","landmark"))
            if gold.get("must_reject_pincode"): field_ok=field_ok and rejected
        counts["answered"]+=1;counts["action_correct"]+=int(passed);counts["exact_correct"]+=int(field_ok)
        for bucket in (bylang[case["language"]],byaction[expected]):
            bucket["total"]+=1;bucket["action_correct"]+=int(passed);bucket["exact_correct"]+=int(field_ok)
    n=counts["answered"]
    return {"cases":len(cases),**counts,"action_accuracy":round(counts["action_correct"]/n,4) if n else None,"exact_accuracy":round(counts["exact_correct"]/n,4) if n else None,
            "by_language":dict(bylang),"by_action":dict(byaction),"notes":"Offline policy evaluation; TMS pincode fixture; no-reply cases measured separately by simulated clock; not live delivery outcomes."}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("file");args=p.parse_args();print(json.dumps(asyncio.run(evaluate(args.file)),indent=2,ensure_ascii=False))
