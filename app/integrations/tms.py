"""TMS transport boundary. No customer payloads or credentials are logged."""
from __future__ import annotations

import asyncio
import hashlib
import random
import time
from collections import deque
from datetime import date, datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, AsyncIterator
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

BASE_URL = "https://d2fx6o52qv8n2b.cloudfront.net"


class TMSError(Exception):
    """Sanitized integration error; never includes a response body or API key."""

    def __init__(self, status: int | None, *, uncertain: bool = False):
        self.status = status
        self.uncertain = uncertain
        super().__init__(f"TMS request failed (status={status}, uncertain={uncertain})")


class SlidingWindowLimiter:
    """Permit at most `limit` request starts within any `window` seconds."""

    def __init__(self, limit: int = 30, window: float = 60.0):
        if limit < 1 or window <= 0:
            raise ValueError("Invalid limiter configuration")
        self.limit, self.window = limit, window
        self.starts: deque[float] = deque()
        self.lock = asyncio.Lock()
        self.blocked_until = 0.0

    async def acquire(self) -> None:
        while True:
            async with self.lock:
                now = time.monotonic()
                while self.starts and now - self.starts[0] >= self.window:
                    self.starts.popleft()
                cooldown = max(0.0, self.blocked_until - now)
                if len(self.starts) < self.limit and not cooldown:
                    self.starts.append(now)
                    return
                window_wait = (self.window - (now - self.starts[0])) if len(self.starts) >= self.limit else 0.0
                delay = max(cooldown, window_wait, 0.001)
            await asyncio.sleep(delay)

    async def defer(self, seconds: float) -> None:
        async with self.lock:
            self.blocked_until = max(self.blocked_until, time.monotonic() + seconds)


class TMSClientPool:
    """Share an HTTP client and a limiter per tenant key inside one process/event loop."""

    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self.limiters: dict[str, SlidingWindowLimiter] = {}

    def for_key(self, api_key: str) -> TMSClient:
        digest = hashlib.sha256(api_key.encode()).hexdigest()
        limiter = self.limiters.setdefault(digest, SlidingWindowLimiter())
        return TMSClient(self.http, api_key, limiter)


def retry_after(value: str | None, fallback: float) -> float:
    """Support both HTTP Retry-After formats, using a fallback if absent."""
    if value:
        try:
            return max(0.0, float(value))
        except ValueError:
            try:
                target = parsedate_to_datetime(value)
                return max(0.0, (target - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError, OverflowError):
                pass
    return fallback


def validate_slot(day: str, slot: str, *, today: date | None = None) -> None:
    """Business rule from the pilot brief: IST, 0–3 days ahead, no Sunday."""
    today = today or datetime.now(ZoneInfo("Asia/Kolkata")).date()
    requested = date.fromisoformat(day)
    if day != requested.isoformat() or not today <= requested <= today + timedelta(days=3):
        raise ValueError("Date must be today to three days ahead (IST)")
    if requested.weekday() == 6:
        raise ValueError("Sunday deliveries are not permitted")
    if slot not in {"morning", "afternoon", "evening"}:
        raise ValueError("Invalid delivery slot")


class TMSClient:
    def __init__(self, http: httpx.AsyncClient, api_key: str, limiter: SlidingWindowLimiter, *, attempts: int = 5, backoff: float = 0.5):
        if not api_key or attempts < 1 or backoff < 0:
            raise ValueError("Invalid TMS client configuration")
        self.http, self.limiter = http, limiter
        self.headers = {"Authorization": f"Bearer {api_key}"}
        self.attempts, self.backoff = attempts, backoff

    async def request(self, method: str, path: str, *, params: dict | None = None, payload: dict | None = None, operation_id: str | None = None) -> Any:
        write = method.upper() != "GET"
        if write and not operation_id:
            raise ValueError("Every write needs a persistent operation ID")
        headers = dict(self.headers)
        if operation_id:
            
            headers["Idempotency-Key"] = hashlib.sha256(f"{method}:{path}:{operation_id}".encode()).hexdigest()
        last_status = None
        uncertain = False
        for attempt in range(self.attempts):
            await self.limiter.acquire()
            delay = self.backoff * (2 ** attempt) * random.uniform(0.8, 1.2)
            try:
                response = await self.http.request(method, path, params=params, json=payload, headers=headers)
            except httpx.TransportError:
                uncertain |= write
            else:
                last_status = response.status_code
                if 200 <= last_status < 300:
                    if not response.content:
                        return {}
                    try:
                        return response.json()
                    except ValueError:
                        
                        uncertain |= write
                elif last_status == 429:
                    delay = retry_after(response.headers.get("Retry-After"), max(delay, 1.0))
                    await self.limiter.defer(delay)
                elif last_status >= 500 or last_status == 408:
                    uncertain |= write
                else:
                    raise TMSError(last_status, uncertain=uncertain)
            if attempt + 1 < self.attempts:
                await asyncio.sleep(delay)
        raise TMSError(last_status, uncertain=uncertain)

    async def ndr_page(self, *, page: int = 1, status: str = "open", awb: str | None = None) -> dict:
        params: dict[str, Any] = {"status": status, "page": page, "per_page": 50}
        if awb:
            params["awb"] = awb
        result = await self.request("GET", "/v1/ndr", params=params)
        if not isinstance(result, dict) or "next_page" not in result:
            raise TMSError(None)
        return result

    async def iter_ndr_pages(self, *, status: str = "open", start_page: int = 1) -> AsyncIterator[dict]:
        """Yield raw pages until the server's next_page is null; detect loops."""
        page = start_page
        seen: set[int] = set()
        while page is not None:
            if not isinstance(page, int) or isinstance(page, bool) or page < 1 or page in seen:
                raise TMSError(None)
            seen.add(page)
            result = await self.ndr_page(page=page, status=status)
            yield result
            page = result["next_page"]

    @staticmethod
    def shipment_path(awb: str) -> str:
        return "/v1/shipments/" + quote(awb, safe="")

    async def shipment(self, awb: str) -> dict:
        return await self.request("GET", self.shipment_path(awb))

    async def pincode(self, pin: str) -> dict:
        if len(pin) != 6 or not pin.isascii() or not pin.isdigit() or pin.startswith("0"):
            raise ValueError("Invalid Indian pincode format")
        return await self.request("GET", f"/v1/pincodes/{pin}")

    async def reattempt(self, awb: str, day: str, slot: str, operation_id: str, note: str = "Customer confirmed") -> dict:
        validate_slot(day, slot)
        return await self.request("POST", self.shipment_path(awb) + "/reattempt", payload={"date": day, "slot": slot, "note": note}, operation_id=operation_id)

    async def update_address(self, awb: str, address: dict, operation_id: str) -> dict:
        required = ("line1", "landmark", "city", "pincode")
        if any(not isinstance(address.get(field), str) or not address[field].strip() for field in required):
            raise ValueError("Incomplete address")
        
        return await self.request("POST", self.shipment_path(awb) + "/address", payload={field: address[field] for field in required}, operation_id=operation_id)

    async def prepaid(self, awb: str, operation_id: str) -> dict:
        return await self.request("POST", self.shipment_path(awb) + "/payment-mode", payload={"mode": "prepaid"}, operation_id=operation_id)

    async def rto(self, awb: str, operation_id: str, reason: str = "customer_refused") -> dict:
        return await self.request("POST", self.shipment_path(awb) + "/rto", payload={"reason": reason}, operation_id=operation_id)

    async def opt_out(self, awb: str, operation_id: str) -> dict:
        return await self.request("POST", self.shipment_path(awb) + "/opt-out", payload={}, operation_id=operation_id)
