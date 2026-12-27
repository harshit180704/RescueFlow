from datetime import datetime,timezone,timedelta
import pytest
from app.agent.inactivity import inactivity_action

START=datetime(2026,12,21,tzinfo=timezone.utc)
def action(elapsed,**kwargs):
    data=dict(now=START+timedelta(seconds=elapsed),created_at=START,last_customer_at=None,
              reminder_sent_at=None,status="awaiting_reply",human_takeover=False,opted_out=False,
              reminder_seconds=900,handoff_seconds=900)
    data.update(kwargs)
    return inactivity_action(**data)
def test_one_reminder_and_handoff():
    assert action(899) is None
    assert action(900)=="remind"
    sent=START+timedelta(seconds=900)
    assert action(1799,reminder_sent_at=sent) is None
    assert action(1800,reminder_sent_at=sent)=="handoff"
@pytest.mark.parametrize("override",[{"opted_out":True},{"human_takeover":True},{"last_customer_at":START},{"status":"resolved"}])
def test_no_reminder_when_suppressed(override):
    assert action(2000,**override) is None
