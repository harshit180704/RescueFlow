import asyncio
import json
import os

import httpx

from dotenv import load_dotenv
from sqlalchemy import func, select

from app.database import AsyncSessionLocal, engine
from app.integrations.tms import BASE_URL, TMSClientPool
from app.ingestion import (
    ingest_ndr_events,
    tenant_fingerprint,
)
from app.models import NDREvent


async def main():
    load_dotenv()

    api_key = os.environ["TMS_API_KEY"]
    pii_secret = os.environ["PII_HASH_KEY"]

    if not api_key or len(pii_secret) < 32:
        raise ValueError("Missing or invalid environment configuration")

    try:
        async with httpx.AsyncClient(
            base_url=os.getenv(
                "TMS_BASE_URL",
                BASE_URL,
            ),
            timeout=15,
        ) as http:

            pool = TMSClientPool(http)
            tms = pool.for_key(api_key)

            stats = await ingest_ndr_events(
                tms,
                api_key,
                pii_secret,
            )

        async with AsyncSessionLocal() as session:
            count = await session.scalar(
                select(func.count())
                .select_from(NDREvent)
                .where(
                    NDREvent.tenant_id
                    == tenant_fingerprint(api_key)
                )
            )

        stats["total_stored"] = count

        print("\nIngestion summary:")
        print(json.dumps(stats, indent=2))

    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        raise SystemExit(
            f"Ingestion failed: {type(exc).__name__}"
        ) from None