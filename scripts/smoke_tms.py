"""Read-only live schema probe. Print shapes, never raw shipment records."""
import asyncio
import os

import httpx
from dotenv import load_dotenv

from app.integrations.tms import BASE_URL, TMSClientPool


def shape(value):
    if isinstance(value, dict):
        return {k: shape(v) for k, v in value.items()}
    if isinstance(value, list):
        return [shape(value[0])] if value else []
    return type(value).__name__


async def main():
    load_dotenv()
    key = os.environ.get("TMS_API_KEY")
    if not key:
        raise SystemExit("Set TMS_API_KEY in your local .env")
    async with httpx.AsyncClient(base_url=os.getenv("TMS_BASE_URL", BASE_URL), timeout=15) as http:
        client = TMSClientPool(http).for_key(key)
        page = await client.ndr_page()
        print("NDR page shape:", shape(page))
        for value in page.values():
            if isinstance(value, list) and value and isinstance(value[0], dict) and value[0].get("awb"):
                print("Shipment shape:", shape(await client.shipment(value[0]["awb"])))
                break
        # Public test pincode, not a customer's address.
        print("Pincode shape:", shape(await client.pincode("110001")))


if __name__ == "__main__":
    asyncio.run(main())
