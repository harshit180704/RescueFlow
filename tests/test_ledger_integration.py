import asyncio
import os
from datetime import datetime, timezone, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest

if os.getenv("RUN_DB_TESTS") != "1":
    pytest.skip(
        "Database integration tests disabled",
        allow_module_level=True,
    )

from sqlalchemy import delete

from app.database import AsyncSessionLocal, engine
from app.executor import execute_operation
from app.ingestion import tenant_fingerprint
from app.integrations.tms import TMSClientPool
from app.ledger import (
    queue_confirmed_operation,
    OperationConflict,
)
from app.models import NDREvent, Conversation


TEST_KEY = "synthetic-integration-test-key"


class FastTestClientPool(TMSClientPool):

    def for_key(self, api_key):
        client = super().for_key(api_key)
        client.backoff = 0
        client.attempts = 2
        return client


def delivery_payload():

    day = datetime.now(
        ZoneInfo("Asia/Kolkata")
    ).date()

    if day.weekday() == 6:
        day += timedelta(days=1)

    return {
        "date": day.isoformat(),
        "slot": "morning",
    }


@pytest.fixture
async def test_conversation():

    suffix = uuid4().hex

    async with AsyncSessionLocal.begin() as session:

        ndr = NDREvent(
            tenant_id=tenant_fingerprint(TEST_KEY),
            ndr_id=f"TEST-NDR-{suffix}",
            awb=f"TEST-AWB-{suffix}",
            brand="Test Brand",
            reason_code="CUSTOMER_NOT_REACHABLE",
            attempt_no=1,
            attempted_at=datetime.now(timezone.utc),
            payment_mode="COD",
            cod_amount=500,
            city="Delhi",
            preferred_language="en",
        )

        session.add(ndr)

        await session.flush()

        ndr_id = ndr.id

        conversation = Conversation(
            ndr_event_id=ndr_id,
            language="en",
        )

        session.add(conversation)

        await session.flush()

        conversation_id = conversation.id

    try:

        yield conversation_id

    finally:

        async with AsyncSessionLocal.begin() as session:

            await session.execute(
                delete(NDREvent).where(
                    NDREvent.id == ndr_id
                )
            )

        await engine.dispose()


async def test_concurrent_confirmation(
    test_conversation,
):

    payload = delivery_payload()

    operation_ids = await asyncio.gather(
        *[
            queue_confirmed_operation(
                test_conversation,
                "reattempt",
                payload,
            )
            for _ in range(5)
        ]
    )

    assert len(set(operation_ids)) == 1


async def test_conflicting_operation(
    test_conversation,
):

    await queue_confirmed_operation(
        test_conversation,
        "reattempt",
        delivery_payload(),
    )

    with pytest.raises(OperationConflict):

        await queue_confirmed_operation(
            test_conversation,
            "rto",
            {"reason": "customer_refused"},
        )


async def test_lost_response_and_replay(
    test_conversation,
):

    keys = []
    effects = set()

    def mock_tms(request):

        key = request.headers["Idempotency-Key"]

        keys.append(key)

        if key not in effects:

            effects.add(key)

            raise httpx.ReadError(
                "Response lost after commit",
                request=request,
            )

        return httpx.Response(
            200,
            json={"status": "scheduled"},
        )

    operation_id = await queue_confirmed_operation(
        test_conversation,
        "reattempt",
        delivery_payload(),
    )

    async with httpx.AsyncClient(
        base_url="https://test.invalid",
        transport=httpx.MockTransport(mock_tms),
    ) as http:

        pool = FastTestClientPool(http)

        first = await execute_operation(
            operation_id,
            TEST_KEY,
            pool,
        )

        second = await execute_operation(
            operation_id,
            TEST_KEY,
            pool,
        )

    assert first["status"] == "succeeded"

    assert second["status"] == "succeeded"

    assert len(effects) == 1

    assert len(keys) == 2

    assert len(set(keys)) == 1


async def test_uncertain_write_recovery(
    test_conversation,
):

    keys = []
    effects = set()

    def mock_tms(request):

        key = request.headers["Idempotency-Key"]

        keys.append(key)
        effects.add(key)

        if len(keys) <= 2:

            raise httpx.ReadError(
                "Temporary lost response",
                request=request,
            )

        return httpx.Response(
            200,
            json={"status": "scheduled"},
        )

    operation_id = await queue_confirmed_operation(
        test_conversation,
        "reattempt",
        delivery_payload(),
    )

    async with httpx.AsyncClient(
        base_url="https://test.invalid",
        transport=httpx.MockTransport(mock_tms),
    ) as http:

        first = await execute_operation(
            operation_id,
            TEST_KEY,
            FastTestClientPool(http),
        )

        assert first["status"] == "uncertain"

        recovered = await execute_operation(
            operation_id,
            TEST_KEY,
            FastTestClientPool(http),
        )

    assert recovered["status"] == "succeeded"

    assert len(set(keys)) == 1

    assert len(effects) == 1
