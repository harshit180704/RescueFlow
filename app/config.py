"""Brand policy is optional; safety defaults apply to every brand."""
import json
import os

ACTIONS={"reattempt","address_update","prepaid","rto"}
LANGUAGES={"en","hinglish","hi","ta"}

def brand_policy(brand):
    try:
        entry=json.loads(os.getenv("BRAND_CONFIG_JSON","{}")).get(brand,{})
        if not isinstance(entry,dict): entry={}
    except (ValueError,AttributeError):
        entry={}
    return {
        "actions": set(entry.get("actions",ACTIONS)) & ACTIONS,
        "languages": (set(entry.get("languages",LANGUAGES)) & LANGUAGES) or {"en"},
        "tone": entry.get("tone","neutral"),
    }

def choose_language(preferred, brand):
    langs=brand_policy(brand)["languages"]
    return preferred if preferred in langs else ("en" if "en" in langs else sorted(langs)[0])
