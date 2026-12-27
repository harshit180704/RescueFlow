import pytest
from app.agent.understanding import understand

@pytest.mark.parametrize("message,intent", [
    ("return it", "rto"),
    ("please return it", "rto"),
    ("reattempt delivery", "reattempt"),
    ("please reattempt delivery", "reattempt"),
    ("STOP", "opt_out"),
])
def test_common_customer_requests(message, intent):
    assert understand(message).kind == intent
