import asyncio

from sqlalchemy import inspect, text

from app.database import engine
from app.privacy import (
    encrypt_payload,
    decrypt_payload,
)


async def main():
    try:
        async with engine.connect() as connection:

            await connection.execute(text("SELECT 1"))

            tables = await connection.run_sync(
                lambda conn: inspect(conn).get_table_names()
            )

            required = {
                "ndr_events",
                "conversations",
                "messages",
                "operations",
                "timeline_events",
                "opt_outs",
            }

            missing = required - set(tables)

            assert not missing, (
                f"Missing tables: {sorted(missing)}"
            )

            print("All required tables exist")

        original = {
            "date": "2026-12-24",
            "slot": "morning",
        }

        encrypted = encrypt_payload(original)
        decrypted = decrypt_payload(encrypted)

        assert original == decrypted

        print("Encryption and decryption successful")

        print("Database persistence smoke test passed")

    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())