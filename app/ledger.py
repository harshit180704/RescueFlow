from uuid import UUID

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import (
    Conversation,
    Operation,
    TimelineEvent,
)
from app.privacy import (
    encrypt_payload,
    decrypt_payload,
)


ALLOWED_ACTIONS = {
    "reattempt",
    "address_update",
    "prepaid",
    "rto",
    "opt_out",
}


class OperationConflict(Exception):
    pass


async def queue_confirmed_operation(
    conversation_id: UUID,
    action: str,
    payload: dict,
) -> UUID:

    if action not in ALLOWED_ACTIONS:
        raise ValueError("Unsupported TMS action")

    scope = (
        "opt_out"
        if action == "opt_out"
        else "resolution"
    )

    async with AsyncSessionLocal.begin() as session:

        conversation = await session.scalar(
            select(Conversation)
            .where(
                Conversation.id == conversation_id
            )
            .with_for_update()
        )

        if conversation is None:
            raise ValueError("Conversation not found")

        existing = await session.scalar(
            select(Operation).where(
                Operation.conversation_id
                == conversation_id,
                Operation.scope == scope,
            )
        )

        if existing is not None:

            same_payload = (
                decrypt_payload(
                    existing.encrypted_payload
                ) == payload
            )

            if (
                existing.action == action
                and same_payload
            ):
                return existing.id

            raise OperationConflict(
                "A different operation already exists"
            )

        operation = Operation(
            conversation_id=conversation_id,
            scope=scope,
            action=action,
            encrypted_payload=encrypt_payload(
                payload
            ),
            status="pending",
        )

        session.add(operation)

        await session.flush()

        session.add(
            TimelineEvent(
                conversation_id=conversation_id,
                event_type="operation_queued",
                source="system",
            )
        )

        return operation.id