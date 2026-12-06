"""Store-scoped WhatsApp routing and durable message outcomes."""

from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, now, uid


class Channel(Base):
    __tablename__ = "crm_channels"
    __table_args__ = (
        ForeignKeyConstraint(
            ("store_id", "tenant_id"), ("stores.id", "stores.tenant_id")
        ),
        UniqueConstraint("id", "tenant_id", "store_id"),
        UniqueConstraint("provider", "remote_id"),
        UniqueConstraint("tenant_id", "store_id", "provider"),
        Index(
            "uq_crm_meta_account",
            "account_id",
            unique=True,
            postgresql_where=text("provider = 'meta'"),
        ),
    )

    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    tenant_id: Mapped[str]
    store_id: Mapped[str]
    provider: Mapped[str]
    remote_id: Mapped[str]
    account_id: Mapped[str]
    status: Mapped[str]
    credentials: Mapped[str]
    settings: Mapped[dict] = mapped_column(JSONB, default=dict)


class Conversation(Base):
    __tablename__ = "crm_conversations"
    __table_args__ = (
        ForeignKeyConstraint(
            ("channel_id", "tenant_id", "store_id"),
            ("crm_channels.id", "crm_channels.tenant_id", "crm_channels.store_id"),
        ),
        UniqueConstraint("id", "tenant_id", "store_id", "channel_id"),
        UniqueConstraint("channel_id", "recipient"),
        Index("ix_crm_inbox", "tenant_id", "store_id", "last_at"),
        Index("ix_crm_conversation_customer", "tenant_id", "store_id", "customer_id"),
    )

    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    tenant_id: Mapped[str]
    store_id: Mapped[str]
    channel_id: Mapped[str]
    recipient: Mapped[str]
    phone: Mapped[str | None]
    customer_id: Mapped[str | None]
    assignee: Mapped[str | None]
    last_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_inbound: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_reply: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Message(Base):
    __tablename__ = "crm_messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ("conversation_id", "tenant_id", "store_id", "channel_id"),
            (
                "crm_conversations.id",
                "crm_conversations.tenant_id",
                "crm_conversations.store_id",
                "crm_conversations.channel_id",
            ),
        ),
        UniqueConstraint("channel_id", "remote_id"),
        UniqueConstraint("store_id", "operation_id"),
        Index("ix_crm_message_history", "conversation_id", "created_at", "id"),
        Index("ix_crm_contact_policy", "tenant_id", "store_id", "created_at"),
        Index("ix_crm_tenant_contact_policy", "tenant_id", "dedupe_key", "created_at"),
    )

    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    tenant_id: Mapped[str]
    store_id: Mapped[str]
    channel_id: Mapped[str]
    conversation_id: Mapped[str]
    remote_id: Mapped[str | None]
    operation_id: Mapped[str | None]
    direction: Mapped[str]
    intent: Mapped[str]
    status: Mapped[str]
    body: Mapped[str]
    actor: Mapped[str | None]
    dedupe_key: Mapped[str | None]
    customer_id: Mapped[str | None]
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Delivery(Base):
    __tablename__ = "crm_deliveries"
    __table_args__ = (
        ForeignKeyConstraint(
            ("channel_id", "tenant_id", "store_id"),
            ("crm_channels.id", "crm_channels.tenant_id", "crm_channels.store_id"),
        ),
        Index("ix_crm_delivery_message", "channel_id", "remote_id"),
    )

    channel_id: Mapped[str] = mapped_column(primary_key=True)
    fingerprint: Mapped[str] = mapped_column(primary_key=True)
    tenant_id: Mapped[str]
    store_id: Mapped[str]
    remote_id: Mapped[str]
    status: Mapped[str]
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    pricing: Mapped[dict] = mapped_column(JSONB, default=dict)


class EnrichmentAccount(Base):
    __tablename__ = "data_enrichment_accounts"

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    enabled: Mapped[bool]
    credentials: Mapped[str]


class EnrichmentSnapshot(Base):
    __tablename__ = "data_enrichment_snapshots"

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    identity_key: Mapped[str] = mapped_column(primary_key=True)
    payload: Mapped[str]
    query_id: Mapped[str | None]
    last_success: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EnrichmentAttempt(Base):
    __tablename__ = "data_enrichment_attempts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "operation_id"),
        Index("ix_enrichment_attempt_time", "tenant_id", "started_at"),
        Index("ix_enrichment_identity", "tenant_id", "identity_key", "started_at"),
    )

    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    identity_key: Mapped[str]
    operation_id: Mapped[str]
    provider: Mapped[str]
    dataset: Mapped[str]
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    status: Mapped[str]
    billable: Mapped[bool | None]
    query_id: Mapped[str | None]
