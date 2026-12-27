"""A pure inactivity policy; the database worker persists the decision under a lock."""
from datetime import timedelta

def inactivity_action(*,now,created_at,last_customer_at,reminder_sent_at,status,human_takeover,opted_out,reminder_seconds,handoff_seconds):
    if status!="awaiting_reply" or human_takeover or opted_out or last_customer_at is not None:
        return None
    if reminder_sent_at is None:
        return "remind" if now-created_at>=timedelta(seconds=reminder_seconds) else None
    return "handoff" if now-reminder_sent_at>=timedelta(seconds=handoff_seconds) else None
