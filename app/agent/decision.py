"""Conversation policy without storage or network dependencies (except injected pin check)."""
from dataclasses import dataclass, field
import re
from app.agent.understanding import understand, extract_address, today_ist
from app.agent.responses import reply, localized_slot
from app.integrations.tms import validate_slot, TMSError
from app.config import brand_policy, choose_language

@dataclass
class Decision:
    language: str
    status: str
    action: str | None = None
    payload: dict = field(default_factory=dict)
    text: str = ""
    outcome: str | None = None
    execute: bool = False

async def decide(text, *, language="en", status="awaiting_reply", action=None, draft=None,
                 reason="CUSTOMER_NOT_REACHABLE", city="Unknown", brand="", check_pin=None, today=None):
    today=today or today_ist()
    intent=understand(text,language,action,today)
    lang=choose_language(intent.language,brand)
    kind=intent.kind; draft=dict(draft or {})
    def answer(code, *, state="awaiting_reply", act=None, data=None, outcome=None, execute=False, **values):
        return Decision(lang,state,act,data or {},reply(code,lang,**values) if code else "",outcome,execute)
    if kind=="opt_out":
        return answer("opt_out",state="opted_out",act="opt_out",outcome="opt_out",execute=True)
    if kind=="close_politely":
        return answer("closed",state="closed",outcome="close_politely")
    if kind=="no_promise":
        return answer("no_promise",outcome="no_promise")
    if kind=="redirect":
        return answer("redirect",outcome="redirect")
    if kind=="reject":
        if action=="address_update" and status=="awaiting_confirmation":
            draft["_expected"]="line1"
            return answer("ask_address",state="collecting_details",act=action,data=draft)
        if action=="reattempt" and status=="awaiting_confirmation":
            draft.pop("date",None)
            draft.pop("slot",None)
            return answer("ask_date",state="collecting_details",act=action,data=draft)
        return answer("clarify")
    if kind=="confirm":
        if status=="awaiting_confirmation" and action:
            if action not in brand_policy(brand)["actions"]:
                return answer("deny_action",state="needs_review")
            if action=="reattempt":
                try: validate_slot(draft["date"],draft["slot"],today=today)
                except (ValueError,KeyError):
                    draft.pop("date",None)
                    return answer("invalid_date",state="collecting_details",act=action,data=draft)
            return answer(None,state="write_pending",act=action,data=draft,execute=True,outcome=action)
        if action=="reattempt" and "date" not in draft: return answer("ask_date",state="collecting_details",act=action,data=draft)
        if reason in {"CUSTOMER_NOT_REACHABLE","FUTURE_DELIVERY_REQUESTED"}:
            return answer("ask_date",state="collecting_details",act="reattempt")
        return answer("clarify")
    if kind=="clarify" and action=="reattempt":
        if draft.get("date") and draft.get("slot"):
            return answer(
                "confirm_slot",
                state="awaiting_confirmation",
                act=action,
                data=draft,
                date=draft["date"],
                slot=localized_slot(draft["slot"],lang),
            )
        return answer("ask_date" if not draft.get("date") else "ask_slot",state="collecting_details",act=action,data=draft)
    if kind=="clarify" and reason=="ADDRESS_ISSUE" and re.search(r"\d",text): kind="address_update"
    if kind in {"reattempt","address_update","prepaid","rto"} and kind not in brand_policy(brand)["actions"]:
        return answer("deny_action",state="needs_review")
    if kind=="reattempt":
        if action!="reattempt": draft={}
        if intent.day: draft["date"]=intent.day.isoformat()
        if intent.slot: draft["slot"]=intent.slot
        if "date" not in draft: return answer("ask_date",state="collecting_details",act=kind,data=draft)
        try: validate_slot(draft["date"],draft.get("slot","morning"),today=today)
        except ValueError:
            draft.pop("date",None)
            return answer("invalid_date",state="collecting_details",act=kind,data=draft)
        if "slot" not in draft: return answer("ask_slot",state="collecting_details",act=kind,data=draft)
        return answer("confirm_slot",state="awaiting_confirmation",act=kind,data=draft,date=draft["date"],slot=localized_slot(draft["slot"],lang))
    if kind=="address_update":
        if action!=kind: draft={"city":city}
        expected=draft.pop("_expected",None)
        draft=extract_address(text,draft,expected)
        draft.setdefault("city",city)
        for key,code in [("line1","ask_address"),("landmark","ask_landmark"),("pincode","ask_pin")]:
            if not draft.get(key) or (key=="line1" and not re.search(r"\d",draft[key])):
                draft["_expected"]=key
                return answer(code,state="collecting_details",act=kind,data=draft)
        pin=draft["pincode"]; valid=bool(re.fullmatch(r"[1-9][0-9]{5}",pin))
        if valid and check_pin:
            try:
                p=await check_pin(pin)
                valid=p.get("valid") is True and p.get("serviceable") is True
            except TMSError:
                draft["_expected"]="pincode"
                return answer("review",state="collecting_details",act=kind,data=draft)
        if not valid:
            draft.pop("pincode",None);draft["_expected"]="pincode"
            return answer("invalid_pin",state="collecting_details",act=kind,data=draft)
        # Emit only the four explicitly collected fields.
        draft={key:draft[key] for key in ("line1","landmark","city","pincode")}
        return answer("confirm_address",state="awaiting_confirmation",act=kind,data=draft,**draft)
    if kind=="prepaid": return answer("confirm_prepaid",state="awaiting_confirmation",act=kind)
    if kind=="rto": return answer("confirm_rto",state="awaiting_confirmation",act=kind,data={"reason":"customer_refused"})
    return answer("clarify")
