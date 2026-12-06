"""Provider-neutral relational core; JSONB holds additive domain attributes and source data.

Source references deliberately use {resource, external_id}: a restricted ERP account may
not expose the referenced object. They never silently join IDs from different connections.
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from .db import Base, now, uid

MONEY = Numeric(28, 8)
COMPLETED_WITHOUT_XML = "completed_without_xml"


class Scope:
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"), index=True)
    connection_id: Mapped[str] = mapped_column(ForeignKey("connections.id"), index=True)


class SourceRecord(Scope, Base):
    __tablename__ = "erp_source_records"
    __table_args__ = (
        UniqueConstraint("connection_id", "resource", "external_id"),
        UniqueConstraint("id", "connection_id", name="uq_source_connection"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True)
    resource: Mapped[str]
    external_id: Mapped[str]
    payload: Mapped[dict] = mapped_column(JSONB)
    payload_hash: Mapped[str]
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    schema_version: Mapped[int] = mapped_column(default=1)
    mapping_version: Mapped[int] = mapped_column(default=1)
    mapping_error: Mapped[str | None]


class SourceRevision(Scope, Base):
    __tablename__ = "erp_source_revisions"
    __table_args__ = (UniqueConstraint("source_id", "payload_hash"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    source_id: Mapped[str] = mapped_column(
        ForeignKey("erp_source_records.id"), index=True
    )
    payload_hash: Mapped[str]
    payload: Mapped[dict] = mapped_column(JSONB)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Canonical(Scope):
    id: Mapped[str] = mapped_column(
        ForeignKey("erp_source_records.id"), primary_key=True
    )
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict)
    references: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Product(Canonical, Base):
    __tablename__ = "erp_products"
    name: Mapped[str]
    sku: Mapped[str | None] = mapped_column(index=True)
    barcode: Mapped[str | None] = mapped_column(index=True)
    unit: Mapped[str | None]
    active: Mapped[bool | None] = mapped_column(Boolean)
    stock_control: Mapped[str | None]
    parent_external_id: Mapped[str | None]
    reference: Mapped[str | None] = mapped_column(index=True)
    # Open vocabulary: adding an offering/tracking type never requires a SQL enum migration.
    offering_type: Mapped[str] = mapped_column(
        default="good", server_default="good", index=True
    )
    tracking_mode: Mapped[str] = mapped_column(
        default="unknown", server_default="unknown"
    )
    variant_attributes: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    classifications: Mapped[list] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    saleable: Mapped[bool | None]
    is_parent: Mapped[bool | None]
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Party(Canonical, Base):
    __tablename__ = "erp_parties"
    name: Mapped[str]
    tax_id: Mapped[str | None] = mapped_column(index=True)
    roles: Mapped[list] = mapped_column(JSONB, default=list)


class Location(Canonical, Base):
    __tablename__ = "erp_locations"
    name: Mapped[str]
    tax_id: Mapped[str | None]
    location_type: Mapped[str] = mapped_column(default="branch")


class Document(Canonical, Base):
    """Intent (order), fulfillment (movement), return, and fiscal evidence stay distinct."""

    __tablename__ = "erp_documents"
    __table_args__ = (
        Index(
            "ix_erp_documents_scope_kind_date",
            "tenant_id",
            "store_id",
            "kind",
            "business_date",
            "id",
        ),
        CheckConstraint("direction IN ('inbound','outbound','none')"),
    )
    kind: Mapped[str] = mapped_column(index=True)
    operation: Mapped[str | None]
    direction: Mapped[str]
    status: Mapped[str]
    source_status: Mapped[str | None]
    number: Mapped[str | None]
    business_date: Mapped[date | None] = mapped_column(Date)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    currency: Mapped[str] = mapped_column(String(3), default="BRL")
    total: Mapped[Decimal | None] = mapped_column(MONEY)
    discount: Mapped[Decimal | None] = mapped_column(MONEY)
    tax: Mapped[Decimal | None] = mapped_column(MONEY)
    party_external_id: Mapped[str | None] = mapped_column(index=True)
    location_external_id: Mapped[str | None]
    fiscal_key: Mapped[str | None] = mapped_column(index=True)


# Return reconciliation uses a qualified upstream movement reference.
Index(
    "ix_erp_return_inbound_reference",
    Document.connection_id,
    Document.references["inbound_movement"]["external_id"].astext,
    postgresql_where=Document.kind == "sales_return",
)


class DocumentLine(Scope, Base):
    __tablename__ = "erp_document_lines"
    __table_args__ = (UniqueConstraint("document_id", "line_key"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("erp_documents.id", ondelete="CASCADE"), index=True
    )
    line_key: Mapped[str]
    product_external_id: Mapped[str | None] = mapped_column(index=True)
    description: Mapped[str | None]
    unit: Mapped[str | None]
    quantity: Mapped[Decimal | None] = mapped_column(MONEY)
    unit_price: Mapped[Decimal | None] = mapped_column(MONEY)
    total: Mapped[Decimal | None] = mapped_column(MONEY)
    discount: Mapped[Decimal | None] = mapped_column(MONEY)
    cost: Mapped[Decimal | None] = mapped_column(MONEY)
    seller_external_id: Mapped[str | None] = mapped_column(index=True)
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict)
    references: Mapped[dict] = mapped_column(JSONB, default=dict)


class InventoryBalance(Canonical, Base):
    __tablename__ = "erp_inventory_balances"
    __table_args__ = (
        Index(
            "ix_erp_balance_product_location",
            "connection_id",
            "product_external_id",
            "location_external_id",
            "as_of",
        ),
        Index(
            "ix_erp_balance_current_store_stock",
            "tenant_id",
            "store_id",
            "connection_id",
            "location_external_id",
            postgresql_include=["id", "product_external_id"],
            postgresql_where=text(
                "balance_type = 'operational_current' AND (on_hand >= 1 OR available > 0)"
            ),
        ),
    )
    product_external_id: Mapped[str]
    location_external_id: Mapped[str]
    balance_type: Mapped[str]  # physical_history versus operational_current
    as_of: Mapped[date | None] = mapped_column(Date)
    on_hand: Mapped[Decimal | None] = mapped_column(MONEY)
    reserved: Mapped[Decimal | None] = mapped_column(MONEY)
    in_transit: Mapped[Decimal | None] = mapped_column(MONEY)
    available: Mapped[Decimal | None] = mapped_column(MONEY)
    minimum: Mapped[Decimal | None] = mapped_column(MONEY)
    maximum: Mapped[Decimal | None] = mapped_column(MONEY)


class InventoryAggregate(Canonical, Base):
    """A measured group statistic; never fan an aggregate out into invented SKU balances."""

    __tablename__ = "erp_inventory_aggregates"
    __table_args__ = (
        Index("ix_inventory_aggregate_date", "connection_id", "as_of", "grain_key"),
    )
    location_external_id: Mapped[str]
    grain_key: Mapped[str]
    dimensions: Mapped[dict] = mapped_column(JSONB)
    as_of: Mapped[date] = mapped_column(Date)
    statistic: Mapped[str]  # point, opening, closing, daily_max, daily_min
    quantity_kind: Mapped[str]  # physical, available, positive_physical, reserved
    quantity: Mapped[Decimal] = mapped_column(MONEY)
    unit: Mapped[str | None]


class Reservation(Canonical, Base):
    __tablename__ = "erp_reservations"
    product_external_id: Mapped[str]
    location_external_id: Mapped[str]
    quantity: Mapped[Decimal] = mapped_column(MONEY)
    active: Mapped[bool]
    deleted: Mapped[bool]
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Obligation(Canonical, Base):
    """A payable/receivable installment, never confused with a cash movement."""

    __tablename__ = "erp_obligations"
    __table_args__ = (
        CheckConstraint("direction IN ('receivable','payable')"),
        Index(
            "ix_erp_obligation_due",
            "tenant_id",
            "store_id",
            "direction",
            "due_date",
            "id",
        ),
    )
    direction: Mapped[str]
    party_external_id: Mapped[str | None]
    location_external_id: Mapped[str | None]
    document_number: Mapped[str | None]
    installment_number: Mapped[int | None]
    installment_count: Mapped[int | None]
    issued_on: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3), default="BRL")
    principal: Mapped[Decimal] = mapped_column(MONEY)
    settled_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    outstanding: Mapped[Decimal | None] = mapped_column(MONEY)
    status: Mapped[str]


Index(
    "ix_obligation_provision",
    Obligation.connection_id,
    Obligation.references.op("->")("provision").op("->>")("external_id"),
)


class Payment(Canonical, Base):
    """An actual money movement, distinct from a title settlement or allocation."""

    __tablename__ = "erp_payments"
    __table_args__ = (CheckConstraint("direction IN ('incoming','outgoing')"),)
    direction: Mapped[str]
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str]
    method: Mapped[str | None]
    account_external_id: Mapped[str | None]
    party_external_id: Mapped[str | None]


class Settlement(Scope, Base):
    __tablename__ = "erp_settlements"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    obligation_id: Mapped[str] = mapped_column(
        ForeignKey("erp_obligations.id", ondelete="CASCADE"), index=True
    )
    settled_on: Mapped[date | None] = mapped_column(Date)
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    payment_id: Mapped[str | None] = mapped_column(
        ForeignKey("erp_payments.id"), index=True
    )
    principal_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    interest_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    discount_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    fee_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    # This is the ERP's current settlement aggregate, not an invented payment ledger.
    composition: Mapped[dict] = mapped_column(JSONB, default=dict)
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict)


class Price(Canonical, Base):
    __tablename__ = "erp_prices"
    product_external_id: Mapped[str] = mapped_column(index=True)
    price_list_external_id: Mapped[str]
    currency: Mapped[str] = mapped_column(String(3), default="BRL")
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    active: Mapped[bool | None]


class PriceList(Canonical, Base):
    __tablename__ = "erp_price_lists"
    name: Mapped[str]
    active: Mapped[bool]
    available: Mapped[bool]
    deleted: Mapped[bool]
    promotional: Mapped[bool]
    permanent: Mapped[bool]
    priority: Mapped[int]
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    location_ids: Mapped[list] = mapped_column(JSONB, default=list)
    customer_classes: Mapped[list] = mapped_column(JSONB, default=list)


class PricingRule(Canonical, Base):
    __tablename__ = "erp_pricing_rules"
    rule_type: Mapped[str]
    name: Mapped[str]
    active: Mapped[bool | None]
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    definition: Mapped[dict] = mapped_column(JSONB)


class PaymentComponent(Scope, Base):
    """Reported tender/allocation or expected card receipt, never an invented cash event."""

    __tablename__ = "erp_payment_components"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    obligation_id: Mapped[str] = mapped_column(
        ForeignKey("erp_obligations.id", ondelete="CASCADE"), index=True
    )
    component_key: Mapped[str]
    kind: Mapped[str]
    method: Mapped[str]
    gross: Mapped[Decimal | None] = mapped_column(MONEY)
    net: Mapped[Decimal | None] = mapped_column(MONEY)
    scheduled_on: Mapped[date | None] = mapped_column(Date)
    installment_number: Mapped[int | None]
    installment_count: Mapped[int | None]
    references: Mapped[dict] = mapped_column(JSONB, default=dict)
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict)


class FinanceEntry(Base):
    """Local/manual finance and bank imports do not require a fabricated ERP source."""

    __tablename__ = "erp_finance_entries"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"), index=True)
    entry_type: Mapped[str]
    direction: Mapped[str]
    currency: Mapped[str] = mapped_column(String(3), default="BRL")
    amount: Mapped[Decimal] = mapped_column(MONEY)
    business_date: Mapped[date] = mapped_column(Date, index=True)
    description: Mapped[str]
    status: Mapped[str]
    external_reference: Mapped[str | None]
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WebhookSubscription(Scope, Base):
    __tablename__ = "erp_webhook_subscriptions"
    __table_args__ = (UniqueConstraint("connection_id", "event"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    event: Mapped[str]
    remote_id: Mapped[str | None] = mapped_column(index=True)
    secret_hash: Mapped[str]
    encrypted_secret: Mapped[str]
    callback_base: Mapped[str]
    status: Mapped[str] = mapped_column(default="pending", index=True)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    attempts: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None]
    registered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WebhookReceiptCounter(Scope, Base):
    """Bounded ingress metadata: one counter per subscription and fixed outcome."""

    __tablename__ = "erp_webhook_receipt_counters"
    __table_args__ = (
        ForeignKeyConstraint(
            ["subscription_id", "connection_id"],
            ["erp_webhook_subscriptions.id", "erp_webhook_subscriptions.connection_id"],
            name="fk_webhook_counter_subscription",
        ),
    )
    subscription_id: Mapped[str] = mapped_column(String, primary_key=True)
    outcome: Mapped[str] = mapped_column(String(40), primary_key=True)
    http_status: Mapped[int]
    count: Mapped[int] = mapped_column(BigInteger, default=0)
    first_received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now
    )
    last_received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now
    )


class WebhookInbox(Scope, Base):
    __tablename__ = "erp_webhook_inbox"
    __table_args__ = (
        UniqueConstraint("subscription_id", "object_path", "event_type"),
        Index("ix_webhook_inbox_claim", "status", "available_at", "lease_until"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    subscription_id: Mapped[str] = mapped_column(
        ForeignKey("erp_webhook_subscriptions.id"), index=True
    )
    object_path: Mapped[str]
    event_type: Mapped[str]
    payload: Mapped[dict] = mapped_column(JSONB)
    generation: Mapped[int] = mapped_column(default=1)
    processed_generation: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(default="pending")
    attempts: Mapped[int] = mapped_column(default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None]


class SyncStream(Scope, Base):
    __tablename__ = "erp_sync_streams"
    __table_args__ = (UniqueConstraint("connection_id", "resource"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    resource: Mapped[str]
    watermark: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cycle_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cursor: Mapped[dict] = mapped_column(JSONB, default=dict)
    offset: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(default="pending")
    next_poll_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, index=True
    )
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rows: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None]
    last_page_hash: Mapped[str | None]
    quarantine_count: Mapped[int] = mapped_column(default=0)


class DatasetShare(Base):
    """A connection publishes one resource to a connection or brand."""

    __tablename__ = "erp_dataset_shares"
    __table_args__ = (
        CheckConstraint(
            "(target_connection_id IS NULL) <> (brand_id IS NULL)",
            name="ck_erp_dataset_share_audience",
        ),
        CheckConstraint(
            "source_connection_id <> target_connection_id",
            name="ck_erp_dataset_share_distinct_connection",
        ),
        UniqueConstraint("target_connection_id", "resource"),
        UniqueConstraint("source_connection_id", "resource", "brand_id"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    source_connection_id: Mapped[str] = mapped_column(ForeignKey("connections.id"))
    resource: Mapped[str]
    target_connection_id: Mapped[str | None] = mapped_column(
        ForeignKey("connections.id")
    )
    brand_id: Mapped[str | None] = mapped_column(ForeignKey("storefront_brands.id"))


class RateLimit(Base):
    __tablename__ = "erp_rate_limits"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    next_request_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now
    )
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# Guard lineage and tenant/store scope even against a worker programming mistake.
for _table in tuple(Base.metadata.tables.values()):
    if not _table.name.startswith("erp_") or "connection_id" not in _table.c:
        continue
    _table.append_constraint(
        ForeignKeyConstraint(
            ["connection_id", "tenant_id", "store_id"],
            ["connections.id", "connections.tenant_id", "connections.store_id"],
            name="fk_" + _table.name + "_scope",
        )
    )
    if "id" in _table.c and any(
        f.target_fullname == "erp_source_records.id" for f in _table.c.id.foreign_keys
    ):
        _table.append_constraint(
            ForeignKeyConstraint(
                ["id", "connection_id"],
                ["erp_source_records.id", "erp_source_records.connection_id"],
                name="fk_" + _table.name + "_source",
            )
        )
SourceRevision.__table__.append_constraint(
    ForeignKeyConstraint(
        ["source_id", "connection_id"],
        ["erp_source_records.id", "erp_source_records.connection_id"],
        name="fk_revision_source_connection",
    )
)
for _model in (Document, Obligation, Payment):
    _model.__table__.append_constraint(
        UniqueConstraint(
            "id", "connection_id", name="uq_" + _model.__tablename__ + "_connection"
        )
    )
DocumentLine.__table__.append_constraint(
    ForeignKeyConstraint(
        ["document_id", "connection_id"],
        ["erp_documents.id", "erp_documents.connection_id"],
        ondelete="CASCADE",
        name="fk_line_document_connection",
    )
)
Settlement.__table__.append_constraint(
    ForeignKeyConstraint(
        ["obligation_id", "connection_id"],
        ["erp_obligations.id", "erp_obligations.connection_id"],
        ondelete="CASCADE",
        name="fk_settlement_obligation_connection",
    )
)
Settlement.__table__.append_constraint(
    ForeignKeyConstraint(
        ["payment_id", "connection_id"],
        ["erp_payments.id", "erp_payments.connection_id"],
        name="fk_settlement_payment_connection",
    )
)
PaymentComponent.__table__.append_constraint(
    ForeignKeyConstraint(
        ["obligation_id", "connection_id"],
        ["erp_obligations.id", "erp_obligations.connection_id"],
        ondelete="CASCADE",
        name="fk_component_obligation_connection",
    )
)
WebhookSubscription.__table__.append_constraint(
    UniqueConstraint("id", "connection_id", name="uq_webhook_subscription_connection")
)
WebhookInbox.__table__.append_constraint(
    ForeignKeyConstraint(
        ["subscription_id", "connection_id"],
        ["erp_webhook_subscriptions.id", "erp_webhook_subscriptions.connection_id"],
        name="fk_webhook_inbox_connection",
    )
)

for _model in (Payment, PaymentComponent):
    _model.__table__.append_constraint(UniqueConstraint("id", "tenant_id"))
    _model.__table__.append_constraint(UniqueConstraint("id", "store_id", "tenant_id"))

from . import bank_models as bank_models  # noqa: E402,F401

ERP_TABLES = tuple(
    t.name for t in Base.metadata.sorted_tables if t.name.startswith("erp_")
)
