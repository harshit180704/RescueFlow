import asyncio

from sqlalchemy import text

from app.database import engine


async def main():
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text("SELECT 1")
            )

            assert result.scalar_one() == 1
            print("PostgreSQL connection successful")

            version = await connection.execute(
                text("SHOW server_version")
            )

            print("PostgreSQL version:", version.scalar_one())

    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())