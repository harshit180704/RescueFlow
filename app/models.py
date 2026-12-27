from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class NDREvent(Base):
    __tablename__ = "ndr_events"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "ndr_id",
            name="uq_tenant_ndr",
        ),
        Index(
            "ix_ndr_tenant_awb",
            "tenant_id",
            "awb",
        ),
        Index(
            "ix_ndr_tenant_brand",
            "tenant_id",
            "brand",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )

    tenant_id: Mapped[str] = mapped_column(String(64))
    ndr_id: Mapped[str] = mapped_column(String(100))
    awb: Mapped[str] = mapped_column(String(100))

    brand: Mapped[str] = mapped_column(String(100))
    reason_code: Mapped[str] = mapped_column(String(50))

    remark_category: Mapped[str | None] = mapped_column(
        String(50)
    )

    attempt_no: Mapped[int] = mapped_column(Integer)

    attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True)
    )

    payment_mode: Mapped[str] = mapped_column(String(20))
    cod_amount: Mapped[int] = mapped_column(Integer)

    customer_ref: Mapped[str | None] = mapped_column(
        String(64)
    )

    preferred_language: Mapped[str | None] = mapped_column(
        String(10)
    )

    city: Mapped[str] = mapped_column(String(100))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid4,
    )

    ndr_event_id: Mapped[int] = mapped_column(
        ForeignKey("ndr_events.id", ondelete="CASCADE"),
        unique=True,
        index=True,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default="awaiting_reply",
    )

    language: Mapped[str] = mapped_column(
        String(10),
        default="en",
    )

    human_takeover: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
    )

    pending_action: Mapped[str | None] = mapped_column(
        String(30)
    )

    pending_payload: Mapped[bytes | None] = mapped_column(
        LargeBinary
    )

    encrypted_tms_key: Mapped[bytes | None] = mapped_column(LargeBinary)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    last_customer_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    reminder_sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    opted_out_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )

    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"),
        index=True,
    )

    sender: Mapped[str] = mapped_column(String(20))

    encrypted_content: Mapped[bytes] = mapped_column(
        LargeBinary
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class Operation(Base):
    __tablename__ = "operations"

    __table_args__ = (
        UniqueConstraint(
            "conversation_id",
            "scope",
            name="uq_conversation_operation_scope",
        ),
        CheckConstraint(
            "scope IN ('resolution', 'opt_out')",
            name="ck_operation_scope",
        ),
        CheckConstraint(
            "status IN ('pending', 'succeeded', 'failed', 'uncertain')",
            name="ck_operation_status",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid4,
    )

    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"),
        index=True,
    )

    scope: Mapped[str] = mapped_column(String(20))
    action: Mapped[str] = mapped_column(String(30))

    encrypted_payload: Mapped[bytes] = mapped_column(
        LargeBinary
    )

    encrypted_result: Mapped[bytes | None] = mapped_column(
    LargeBinary
    )

    status: Mapped[str] = mapped_column(
        String(20),
        default="pending",
        index=True,
    )

    attempt_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
    )

    last_error_status: Mapped[int | None] = mapped_column(
        Integer
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )


class TimelineEvent(Base):
    __tablename__ = "timeline_events"

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )

    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"),
        index=True,
    )

    event_type: Mapped[str] = mapped_column(String(50))

    source: Mapped[str] = mapped_column(String(20))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class OptOut(Base):
    __tablename__ = "opt_outs"

    tenant_id: Mapped[str] = mapped_column(
        String(64),
        primary_key=True,
    )

    customer_ref: Mapped[str] = mapped_column(
        String(64),
        primary_key=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
