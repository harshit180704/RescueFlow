import hashlib
import hmac
import re
from datetime import datetime

from sqlalchemy.dialects.postgresql import insert

from app.database import AsyncSessionLocal
from app.models import NDREvent


REMARK_CATEGORIES = {
    "phone switched off, no answer at door": "unreachable",
    "customer asked to come later": "requested_later",
    "customer did not have cash": "cash_unavailable",
    "pincode mismatch": "pincode_mismatch",
    "address incomplete, house number missing": "missing_house_number",
    "could not locate, landmark needed": "missing_landmark",
    "refused at door": "refused",
    "customer says not ordered": "not_ordered",
}


def tenant_fingerprint(api_key: str) -> str:
    return hashlib.sha256(api_key.encode()).hexdigest()


def customer_fingerprint(
    phone: str | None,
    tenant_id: str,
    secret: str,
) -> str | None:

    if not phone:
        return None

    normalized = re.sub(r"\D", "", phone)

    if len(normalized) == 12 and normalized.startswith("91"):
        normalized = normalized[2:]

    if len(normalized) != 10:
        return None

    value = f"{tenant_id}:{normalized}"

    return hmac.new(
        secret.encode(),
        value.encode(),
        hashlib.sha256,
    ).hexdigest()


def normalize_event(
    event: dict,
    tenant_id: str,
    pii_secret: str,
) -> dict:

    customer = event.get("customer") or {}
    address = event.get("address") or {}

    language = customer.get("preferred_language")

    if language not in {"en", "hi", "hinglish", "ta"}:
        language = None

    remark = event.get("courier_remark", "")

    return {
        "tenant_id": tenant_id,
        "ndr_id": event["ndr_id"],
        "awb": event["awb"],
        "brand": event["brand"],
        "reason_code": event["reason_code"],
        "remark_category": REMARK_CATEGORIES.get(
            remark.strip().lower()
        ),
        "attempt_no": event["attempt_no"],
        "attempted_at": datetime.fromisoformat(
            event["attempted_at"].replace("Z", "+00:00")
        ),
        "payment_mode": event["payment_mode"],
        "cod_amount": event["cod_amount"],
        "customer_ref": customer_fingerprint(
            customer.get("phone"),
            tenant_id,
            pii_secret,
        ),
        "preferred_language": language,
        "city": address.get("city", "Unknown"),
    }


async def ingest_ndr_events(
    tms_client,
    api_key: str,
    pii_secret: str,
) -> dict:

    tenant_id = tenant_fingerprint(api_key)

    stats = {
        "pages": 0,
        "received": 0,
        "inserted": 0,
        "duplicates": 0,
    }

    async for page in tms_client.iter_ndr_pages():

        events = page["data"]

        stats["pages"] += 1
        stats["received"] += len(events)

        if not events:
            continue

        records = [
            normalize_event(
                event,
                tenant_id,
                pii_secret,
            )
            for event in events
        ]

        statement = (
            insert(NDREvent)
            .values(records)
            .on_conflict_do_nothing(
                constraint="uq_tenant_ndr"
            )
            .returning(NDREvent.id)
        )

        async with AsyncSessionLocal.begin() as session:
            result = await session.execute(statement)
            inserted = len(result.scalars().all())

        stats["inserted"] += inserted
        stats["duplicates"] += len(records) - inserted

        print(
            f"Page {stats['pages']} | "
            f"Received: {len(records)} | "
            f"Inserted: {inserted} | "
            f"Duplicates: {len(records) - inserted}"
        )

    return stats