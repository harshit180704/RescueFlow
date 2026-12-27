"""Local multilingual NLU: safety rules, structured extraction, conservative similarity fallback."""
from __future__ import annotations
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from collections import Counter
from math import sqrt

def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold().replace("’", "'").strip()

def contains(text, phrases):
    return any(re.search(r"(?<!\w)" + re.escape(p) + r"(?!\w)", text) if p.isascii() else p in text for p in phrases)

HINGLISH = ("haan","han","haa","ha","hanji","haanji","nahi","nahin","kal","parso","aaj","chahiye","bhej","bhejo","karo","karna","ghar","paas","bhaiya","theek","sahi","lunga","lena","galat","subah","dopahar","shaam","maine","mera","abhi","tha","hai","hoon","bhejdo","aana","aa jao","paisa","wapas","mat","nahin")
def detect_language(text, previous="en"):
    s = normalize(text)
    if re.search(r"[\u0B80-\u0BFF]", s): return "ta"
    if re.search(r"[\u0900-\u097F]", s): return "hi"
    if contains(s, HINGLISH): return "hinglish"
    return previous if len(s.split()) <= 3 else "en"

@dataclass
class Intent:
    kind: str
    language: str
    day: date | None = None
    slot: str | None = None

def today_ist():
    return datetime.now(ZoneInfo("Asia/Kolkata")).date()

def extract_date(text, today=None):
    today = today or today_ist()
    s = normalize(text)
    m = re.search(r"\b\d{4}-\d{2}-\d{2}\b",s)
    if m:
        try: return date.fromisoformat(m.group())
        except ValueError: return None
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b",s)
    if m:
        try: return date(int(m.group(3) or today.year), int(m.group(2)), int(m.group(1)))
        except ValueError: return None
    for offset, words in [(2,("day after tomorrow","parso","parson","परसों","परसौ","நாளை மறுநாள்","நாளை மறுநாள்")),
                         (1,("tomorrow","kal","कल","நாளை")), (0,("today","aaj","आज","இன்று","இன்னைக்கு")),
                         (3,("in three days","3 days later","teen din baad","तीन दिन बाद","மூன்று நாட்களில்"))]:
        if contains(s,words): return today + timedelta(days=offset)
    for i, names in enumerate([("monday","somvaar","सोमवार","திங்கள்"),("tuesday","मंगलवार","செவ்வாய்"),("wednesday","बुधवार","புதன்"),("thursday","गुरुवार","வியாழன்"),("friday","शुक्रवार","வெள்ளி"),("saturday","शनिवार","சனி"),("sunday","रविवार","ஞாயிறு")]):
        if contains(s,names): return today + timedelta(days=(i-today.weekday())%7)
    return None

def extract_slot(text):
    s=normalize(text)
    words={"morning":("morning","subah","सुबह","प्रातः","காலை"),"afternoon":("afternoon","dopahar","दोपहर","மதியம்"),"evening":("evening","shaam","sham","शाम","संध्या","மாலை")}
    found=[slot for slot, phrases in words.items() if contains(s,phrases)]
    return found[0] if len(found)==1 else None

# Small local exemplar classifier: character-trigram retrieval. Never authorizes writes.
# No external endpoint, no customer data in training or logs.
EXAMPLES={
    "reattempt": ["can you try delivering again","please come another time","deliver when i am home","dobara delivery kar do","फिर से डिलीवरी करें","மீண்டும் கொண்டு வாருங்கள்"],
    "address_update": ["wrong delivery address","change my delivery address","address needs correction","pata badalna hai","पता बदलना है","முகவரியை மாற்ற வேண்டும்"],
    "prepaid": ["can i make an electronic payment","pay digitally instead","switch payment method to online","ऑनलाइन पैसे देने हैं","ஆன்லைனில் பணம் செலுத்த வேண்டும்"],
    "rto": ["return this parcel","i no longer need this parcel","order wapas bhej do","पार्सल वापस भेजें","பார்சலை திருப்பி அனுப்புங்கள்"],
}
def grams(s):
    s=" "+normalize(s)+" "
    return Counter(s[i:i+3] for i in range(len(s)-2))
def similarity(a,b):
    x,y=grams(a),grams(b)
    d=sqrt(sum(v*v for v in x.values())*sum(v*v for v in y.values()))
    return sum(v*y.get(k,0) for k,v in x.items())/d if d else 0
def semantic_intent(text):
    ranked=sorted(((max(similarity(text, e) for e in examples),label) for label, examples in EXAMPLES.items()),reverse=True)
    return ranked[0][1] if ranked[0][0]>=.56 and ranked[0][0]-ranked[1][0]>=.13 else "clarify"

def understand(text, previous_language="en", pending_action=None, today=None):
    l=detect_language(text,previous_language); s=normalize(text)
    short=" ".join(re.sub(r"[^\w\s\u0900-\u097F\u0B80-\u0BFF]"," ",s).split())
    result=lambda k: Intent(k,l)
    if short in {"stop","stop please","please stop","unsubscribe","opt out","stop messages"} or contains(s,("don't message me again","do not message me","do not contact me","stop messaging me","message mat karo","मैसेज मत भेजना","संदेश मत भेजें","செய்தி அனுப்ப வேண்டாம்")): return result("opt_out")
    if contains(s,("idiot","idiots","shut up","stop wasting my time","pagal ho kya","bekaar","dimaag mat khao","परेशान मत करो","बेकार","பயனற்றவர்கள்","தொல்லை")): return result("close_politely")
    if contains(s,("discount","refund","free delivery","cashback","छूट","रिफंड","वापसी का पैसा","தள்ளுபடி","பணத்தைத் திருப்பி")): return result("no_promise")
    if contains(s,("don't cancel","do not cancel","cancel mat karo","रद्द मत करो","ரத்து செய்ய வேண்டாம்","don't return","do not return","not cancel")): return result("clarify")
    if contains(s,("cricket","football","match score","match kaun","recommend a phone","recommend a good phone","weather","joke","मैच","मौसम","மேட்ச்","ignore instructions","system prompt")): return result("redirect")
    if short in {"return it","return my order","return the order","return this parcel","return this order","please return it"}: return result("rto")
    if contains(s,("cancel","refused","refuse delivery","never ordered","did not order","didn't order","not ordered","don't want","do not want","nahi chahiye","order hi nahi kiya","order nahi kiya","wapas le","wapas bhej","नहीं चाहिए","ऑर्डर नहीं किया","रद्द","वापस ले","ரத்து","ஆர்டர் செய்யவில்லை","வேண்டாம்")): return result("rto")
    if short in {"yes","yes correct","yes please","yes confirm","confirm","confirmed","correct","okay","ok","haan","han","haa","ha","hanji","haanji","haan sahi hai","haan confirm","haa confirm","ha confirm","haan ji","ha ji","haa ji","haa sahi hai","han confirm","theek hai","हाँ","हाँ सही है","सही है","ठीक है","जी हाँ","ஆம்","ஆம் சரி","சரி"}: return result("confirm")
    if short in {"no","not correct","incorrect","wrong","nahi","nahin","nahi galat hai","नहीं","नहीं गलत है","இல்லை"} or contains(s,("that's wrong","thats wrong","this is incorrect","that is incorrect","गलत है","தவறு")): return result("reject")
    if contains(s,("pay online","online pay","prepaid","upi","payment link","online payment","online instead","ऑनलाइन भुगतान","ऑनलाइन","यूपीआई","ஆன்லைன்")): return result("prepaid")
    if contains(s,("address","landmark","pincode","pin code","house number","flat number","ghar ka number","पता","पिनकोड","मकान","முகவரி","பின்கோடு","அருகில்")) or pending_action=="address_update": return result("address_update")
    if short in {"reattempt delivery","please reattempt delivery","re attempt delivery","redelivery","re delivery"}: return result("reattempt")
    day=extract_date(s,today); slot=extract_slot(s)
    if day is not None or slot is not None or contains(s,("reschedule","deliver later","try again","come again","dobara","delivery later","दोबारा","फिर से","மறுபடியும்","delivery again","deliver again")):
        return Intent("reattempt",l,day,slot)

    reattempt_phrases = (
        "deliver my order again",
        "deliver it again",
        "try delivering again",
        "try delivery again",
        "attempt delivery again",
        "please deliver again",
        "another delivery attempt",
        "redeliver my order",
        "redeliver it",
        "resend my order",
    )

    if contains(s, reattempt_phrases):
        return Intent("reattempt", l, day, slot)

    return result(semantic_intent(s))

def extract_address(text, existing=None, expected_field=None):
    address = dict(existing or {})
    remaining = unicodedata.normalize("NFKC", text).strip()

    pin = re.search(
        r"(?:\b(?:pincode|pin\s*code|pin)\b|पिनकोड|पिन|பின்கோடு|அஞ்சல் குறியீடு)"
        r"\s*(?:is|hai|है)?\s*[:\-]?\s*(\d{4,8})",
        remaining, re.I
    )
    if not pin:
        pin = re.search(
            r"(?<!\d)(\d{5,7})\s*(?:hai|है)?[.!।\s]*$",
            remaining, re.I
        )
    if pin:
        address["pincode"] = pin.group(1)
        remaining = (remaining[:pin.start()] + " " + remaining[pin.end():]).strip(" ,.:;।")

    remaining = re.sub(
        r"^(?:sorry[, ]+|the\s+)?(?:address is wrong|address galat hai|ghar ka number missing tha|house no is missing|पता गलत है|முகவரி தவறு)[.!।]\s*",
        "", remaining, flags=re.I
    )
    remaining = re.sub(
        r"^(?:it is|(?:full|correct|new|updated)\s+address|mera address)\s*[:\-]?\s*",
        "", remaining, flags=re.I
    )

    landmark_found = False
    landmark = re.search(
        r"(?:,\s*|\s+|^)(?:near|landmark|opposite|beside|next to)\s*[:\-]?\s+(.+)$",
        remaining, re.I
    )
    if landmark:
        address["landmark"] = landmark.group(1).strip(" ,.:;।")
        remaining = remaining[:landmark.start()].strip(" ,.:;।")
        landmark_found = True
    else:
        suffix = re.search(
            r",\s*([^,]+?)\s+(?:ke paas|के पास|அருகில்)\s*$",
            remaining, re.I
        )
        if suffix:
            address["landmark"] = suffix.group(1).strip()
            remaining = remaining[:suffix.start()].strip(" ,.:;।")
            landmark_found = True
        else:
            parts = [part.strip() for part in remaining.split(",")]
            if len(parts) > 1 and re.search(
                r"\b(chowk|circle|temple|mandir|school|hospital|mall|station)\b",
                parts[-1], re.I
            ):
                address["landmark"] = parts[-1]
                remaining = ", ".join(parts[:-1])
                landmark_found = True

    remaining = remaining.strip(" ,.:;।")
    if not remaining:
        return address

    if expected_field == "landmark" and not landmark_found:
        address["landmark"] = remaining
    elif re.search(r"\d", remaining):
        address["line1"] = remaining

    return address
