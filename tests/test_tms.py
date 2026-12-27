import asyncio
from datetime import date

import httpx
import pytest

from app.integrations.tms import SlidingWindowLimiter, TMSClient, TMSClientPool, TMSError, retry_after, validate_slot


def make_client(http):
    return TMSClient(http, "test-key", SlidingWindowLimiter(), attempts=3, backoff=0)


async def test_lost_write_response_deduplicates():
    """The server commits a write, then the connection breaks before the reply."""
    effects, keys = set(), []

    def server(request):
        key = request.headers["Idempotency-Key"]
        keys.append(key)
        if key not in effects:
            effects.add(key)
            raise httpx.ReadError("response lost", request=request)
        return httpx.Response(200, json={"status": "scheduled"})

    async with httpx.AsyncClient(base_url="https://test.invalid", transport=httpx.MockTransport(server)) as http:
        client = make_client(http)
        for _ in range(2):  # include a second call from a recovered operation
            result = await client.request("POST", "/v1/shipments/A/reattempt", payload={"slot": "morning"}, operation_id="op-1")
            assert result["status"] == "scheduled"
    assert len(keys) == 3 and len(set(keys)) == len(effects) == 1


async def test_retry_500_then_success():
    calls = 0

    def server(request):
        nonlocal calls
        calls += 1
        assert request.headers["Authorization"] == "Bearer test-key"
        return httpx.Response(500 if calls == 1 else 200, json={})

    async with httpx.AsyncClient(base_url="https://test.invalid", transport=httpx.MockTransport(server)) as http:
        await make_client(http).shipment("A")
    assert calls == 2


async def test_429_then_success():
    calls = 0

    def server(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(base_url="https://test.invalid", transport=httpx.MockTransport(server)) as http:
        await make_client(http).shipment("A")
    assert calls == 2


async def test_permanent_400_not_retried_or_leaked():
    calls = 0

    def server(request):
        nonlocal calls
        calls += 1
        return httpx.Response(400, text="sensitive response")

    async with httpx.AsyncClient(base_url="https://test.invalid", transport=httpx.MockTransport(server)) as http:
        with pytest.raises(TMSError) as exc:
            await make_client(http).shipment("A")
    assert calls == 1 and exc.value.status == 400
    assert "sensitive" not in str(exc.value)


async def test_write_exhaustion_is_uncertain():
    def server(request):
        return httpx.Response(500)

    async with httpx.AsyncClient(base_url="https://test.invalid", transport=httpx.MockTransport(server)) as http:
        with pytest.raises(TMSError) as exc:
            await make_client(http).opt_out("A", "op-2")
    assert exc.value.uncertain


async def test_write_requires_stable_id():
    async with httpx.AsyncClient(base_url="https://test.invalid", trust_env=False) as http:
        with pytest.raises(ValueError):
            await make_client(http).request("POST", "/v1/shipments/A/rto")


async def test_pagination_uses_next_page():
    pages = []

    def server(request):
        page = int(request.url.params["page"])
        pages.append(page)
        assert request.url.params["per_page"] == "50"
        return httpx.Response(200, json={"items": [], "next_page": 3 if page == 1 else None})

    async with httpx.AsyncClient(base_url="https://test.invalid", transport=httpx.MockTransport(server)) as http:
        result = [page async for page in make_client(http).iter_ndr_pages()]
    assert pages == [1, 3] and len(result) == 2


async def test_pagination_rejects_loop():
    async with httpx.AsyncClient(base_url="https://test.invalid", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"next_page": 1}))) as http:
        with pytest.raises(TMSError):
            _ = [page async for page in make_client(http).iter_ndr_pages()]


async def test_rate_limit_and_tenant_isolation():
    limiter = SlidingWindowLimiter(limit=2, window=0.025)
    await asyncio.gather(limiter.acquire(), limiter.acquire(), limiter.acquire())
    assert len(limiter.starts) <= 2
    async with httpx.AsyncClient(trust_env=False) as http:
        pool = TMSClientPool(http)
        assert pool.for_key("A").limiter is pool.for_key("A").limiter
        assert pool.for_key("A").limiter is not pool.for_key("B").limiter


@pytest.mark.parametrize("day,slot", [("2026-12-20", "morning"), ("2026-12-25", "morning"), ("2026-12-22", "night")])
def test_bad_slot(day, slot):
    with pytest.raises(ValueError):
        validate_slot(day, slot, today=date(2026, 12, 21))


def test_good_slot_and_sunday():
    validate_slot("2026-12-24", "evening", today=date(2026, 12, 21))
    with pytest.raises(ValueError):
        validate_slot("2026-12-27", "morning", today=date(2026, 12, 25))


async def test_invalid_pincode_never_calls_api():
    async with httpx.AsyncClient(base_url="https://test.invalid", trust_env=False) as http:
        with pytest.raises(ValueError):
            await make_client(http).pincode("80001")


def test_retry_after():
    assert retry_after("3", 0.5) == 3
    assert retry_after("invalid", 0.5) == 0.5
