from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.ingestion import tenant_fingerprint
from app.integrations.tms import TMSClientPool, TMSError
from app.models import (
    Conversation,
    NDREvent,
    Operation,
    TimelineEvent,
    OptOut,
)
from app.privacy import encrypt_payload, decrypt_payload


async def dispatch_action(
    client,
    awb: str,
    action: str,
    payload: dict,
    operation_id: str,
) -> dict:

    if action == "reattempt":
        return await client.reattempt(
            awb=awb,
            day=payload["date"],
            slot=payload["slot"],
            operation_id=operation_id,
        )

    if action == "address_update":

        pin_result = await client.pincode(
            payload["pincode"]
        )

        if not (
            pin_result.get("valid") is True
            and pin_result.get("serviceable") is True
        ):
            raise ValueError("Pincode is not serviceable")

        return await client.update_address(
            awb=awb,
            address=payload,
            operation_id=operation_id,
        )

    if action == "prepaid":
        return await client.prepaid(
            awb=awb,
            operation_id=operation_id,
        )

    if action == "rto":
        return await client.rto(
            awb=awb,
            operation_id=operation_id,
            reason=payload.get(
                "reason",
                "customer_refused",
            ),
        )

    if action == "opt_out":
        return await client.opt_out(
            awb=awb,
            operation_id=operation_id,
        )

    raise ValueError("Unsupported operation")


def operation_response(operation: Operation) -> dict:

    return {
        "operation_id": str(operation.id),
        "action": operation.action,
        "status": operation.status,
        "result": (
            decrypt_payload(operation.encrypted_result)
            if operation.encrypted_result is not None
            else None
        ),
    }


async def execute_operation(
    operation_id: UUID,
    api_key: str,
    pool: TMSClientPool,
) -> dict:

    tenant_id = tenant_fingerprint(api_key)

    async with AsyncSessionLocal.begin() as session:

        conversation_id = await session.scalar(
            select(Operation.conversation_id)
            .where(Operation.id == operation_id)
        )

        if conversation_id is None:
            raise ValueError("Operation not found")

        row = (
            await session.execute(
                select(Conversation, NDREvent)
                .join(
                    NDREvent,
                    Conversation.ndr_event_id
                    == NDREvent.id,
                )
                .where(
                    Conversation.id == conversation_id,
                    NDREvent.tenant_id == tenant_id,
                )
                .with_for_update(of=Conversation)
            )
        ).one_or_none()

        if row is None:
            raise ValueError("Operation not found")

        conversation, ndr = row

        operation = await session.scalar(
            select(Operation)
            .where(Operation.id == operation_id)
            .with_for_update()
        )

        if operation is None:
            raise ValueError("Operation not found")

        if operation.status in {
            "succeeded",
            "failed",
        }:
            return operation_response(operation)

        was_uncertain = (
            operation.status == "uncertain"
        )

        opted_out = conversation.opted_out_at is not None

        if ndr.customer_ref:
            customer_opt_out = await session.get(
                OptOut,
                (tenant_id, ndr.customer_ref),
            )

            opted_out = opted_out or (
                customer_opt_out is not None
            )

        if opted_out and operation.action != "opt_out":

            operation.status = (
                "uncertain"
                if was_uncertain
                else "failed"
            )

            session.add(
                TimelineEvent(
                    conversation_id=conversation.id,
                    event_type="write_suppressed_opt_out",
                    source="system",
                )
            )

            return operation_response(operation)

        payload = decrypt_payload(
            operation.encrypted_payload
        )

        operation.attempt_count += 1

        session.add(
            TimelineEvent(
                conversation_id=conversation.id,
                event_type="tms_write_attempt",
                source="system",
            )
        )

        client = pool.for_key(api_key)

        try:

            result = await dispatch_action(
                client=client,
                awb=ndr.awb,
                action=operation.action,
                payload=payload,
                operation_id=str(operation.id),
            )

            if not isinstance(result, dict):
                raise TMSError(
                    None,
                    uncertain=True,
                )

            operation.status = "succeeded"

            operation.encrypted_result = (
                encrypt_payload(result)
            )

            operation.completed_at = datetime.now(
                timezone.utc
            )

            operation.last_error_status = None

            conversation.pending_action = None
            conversation.pending_payload = None

            if operation.action == "opt_out":

                conversation.status = "opted_out"

                conversation.opted_out_at = datetime.now(
                    timezone.utc
                )

            else:

                conversation.status = "resolved"

                conversation.resolved_at = datetime.now(
                    timezone.utc
                )

            event_type = (
                f"{operation.action}_succeeded"
            )

        except TMSError as exc:

            operation.last_error_status = exc.status

            if exc.uncertain or was_uncertain:

                operation.status = "uncertain"

            elif (
                exc.status is None
                or exc.status in {408, 429}
                or exc.status >= 500
            ):

                operation.status = "pending"

            else:

                operation.status = "failed"

            conversation.status = (
                "opted_out"
                if operation.action == "opt_out"
                else "needs_review"
            )

            event_type = (
                f"tms_write_{operation.status}"
            )

        except (ValueError, KeyError):

            operation.status = (
                "uncertain"
                if was_uncertain
                else "failed"
            )

            conversation.status = "needs_review"

            event_type = "tms_validation_failed"

        session.add(
            TimelineEvent(
                conversation_id=conversation.id,
                event_type=event_type,
                source="system",
            )
        )

        return operation_response(operation)