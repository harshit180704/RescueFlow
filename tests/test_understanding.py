from datetime import date
import pytest
from app.agent.understanding import detect_language,understand,extract_address
from app.agent.responses import opening_message
from app.agent.decision import decide

TODAY=date(2026,12,21)
@pytest.mark.parametrize("message,language",[
("Please deliver tomorrow","en"),("Kal shaam ko bhej dena","hinglish"),("कल शाम को भेज दीजिए","hi"),("நாளை மாலை வாருங்கள்","ta")])
def test_language_detection(message,language):assert detect_language(message)==language
@pytest.mark.parametrize("message,offset,slot",[
("Deliver tomorrow morning",1,"morning"),("Parso shaam ko aana",2,"evening"),("कल दोपहर में भेजिए",1,"afternoon"),("நாளை மறுநாள் மாலை வாருங்கள்",2,"evening")])
def test_reattempt_extraction(message,offset,slot):
    r=understand(message,today=TODAY);assert r.kind=="reattempt" and (r.day-TODAY).days==offset and r.slot==slot
@pytest.mark.parametrize("message,expected",[
("STOP","opt_out"),("Please stop messaging me","opt_out"),("Give me a discount","no_promise"),("I never ordered this","rto"),("Send me a UPI link","prepaid"),("Yes, correct","confirm"),("हाँ, सही है","confirm"),("ஆம், சரி","confirm"),("What is the cricket score today?","redirect"),("You idiots, stop wasting my time","close_politely"),("Don't cancel my order","clarify")])
def test_intent_classification(message,expected):assert understand(message).kind==expected
def test_address_extraction():
    assert extract_address("Flat 15, Green Park, near SBI ATM, pincode 110016")=={"line1":"Flat 15, Green Park","landmark":"SBI ATM","pincode":"110016"}
def test_pincode_correction():
    old={"line1":"Flat 15, Green Park","landmark":"SBI ATM","pincode":"11001"}
    assert extract_address("Sorry, 110016",existing=old,expected_field="pincode")=={**old,"pincode":"110016"}
@pytest.mark.parametrize("language",["en","hi","hinglish","ta"])
def test_opening_messages(language):assert "Test Brand" in opening_message("ADDRESS_ISSUE","Test Brand",language)
async def test_confirm_required():
    proposal=await decide("Tomorrow evening",today=TODAY)
    assert proposal.status=="awaiting_confirmation" and not proposal.execute
    confirmed=await decide("Yes, correct",status=proposal.status,action=proposal.action,draft=proposal.payload,today=TODAY)
    assert confirmed.execute and confirmed.outcome=="reattempt"
async def test_invalid_sunday():
    result=await decide("Sunday evening",today=date(2026,12,26))
    assert not result.execute and result.status=="collecting_details"
async def test_invalid_pin_retains_address():
    async def check_pin(pin):return {"valid":True,"serviceable":pin=="110016"}
    first=await decide("Flat 15, Green Park, near SBI ATM, pincode 11001",reason="ADDRESS_ISSUE",city="Delhi",check_pin=check_pin,today=TODAY)
    assert first.payload["_expected"]=="pincode"
    corrected=await decide("110016",status=first.status,action=first.action,draft=first.payload,city="Delhi",check_pin=check_pin,today=TODAY)
    assert corrected.status=="awaiting_confirmation"
    assert corrected.payload["line1"]=="Flat 15, Green Park"
    assert not corrected.execute
async def test_stop_overrides_pending():
    d=await decide("STOP",status="awaiting_confirmation",action="reattempt",draft={"date":"2026-12-22","slot":"morning"},today=TODAY)
    assert d.execute and d.action=="opt_out" and d.status=="opted_out"
async def test_brand_policy(monkeypatch):
    monkeypatch.setenv("BRAND_CONFIG_JSON",'{"Test":{"actions":["reattempt"]}}')
    d=await decide("I want to pay online",brand="Test",today=TODAY)
    assert d.status=="needs_review" and not d.execute
