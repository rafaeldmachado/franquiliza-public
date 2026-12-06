"""Bank observations are independent of ERP obligations and settlement schedules."""

from datetime import date, datetime
from decimal import Decimal
from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from .db import Base, now, uid

MONEY = Numeric(28, 8)


class BankBalanceFeed(Base):
    __tablename__ = "bank_balance_feeds"
    __table_args__ = (
        ForeignKeyConstraint(
            ["store_id", "tenant_id"], ["stores.id", "stores.tenant_id"]
        ),
        Index("ix_bank_balance_feeds_due", "next_poll_at"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(String)
    store_id: Mapped[str] = mapped_column(String)
    item_id: Mapped[str] = mapped_column(String(36), unique=True)
    provider: Mapped[str] = mapped_column(
        String(20), default="openi", server_default="openi"
    )
    label: Mapped[str] = mapped_column(String(80))
    account_suffix: Mapped[str | None] = mapped_column(String(4))
    certificate_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    credentials: Mapped[str | None]
    next_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None]


class BankAccount(Base):
    __tablename__ = "erp_bank_accounts"
    __table_args__ = (UniqueConstraint("id", "tenant_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    provider: Mapped[str]
    external_reference: Mapped[str | None]
    label: Mapped[str]
    currency: Mapped[str] = mapped_column(String(3))
    account_type: Mapped[str] = mapped_column(default="deposit")
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict)


class BankAccountAllocation(Base):
    """Explicit store attribution; a shared account is never counted in full per store."""

    __tablename__ = "erp_bank_account_allocations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "tenant_id"],
            ["erp_bank_accounts.id", "erp_bank_accounts.tenant_id"],
        ),
        ForeignKeyConstraint(
            ["store_id", "tenant_id"], ["stores.id", "stores.tenant_id"]
        ),
        UniqueConstraint("account_id", "store_id"),
        UniqueConstraint("account_id", "store_id", "tenant_id"),
        CheckConstraint("fraction > 0 AND fraction <= 1"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    account_id: Mapped[str] = mapped_column(String, index=True)
    store_id: Mapped[str] = mapped_column(String, index=True)
    fraction: Mapped[Decimal] = mapped_column(Numeric(12, 10))


class BankStatement(Base):
    """Immutable import and coverage evidence; a CSV/API page is not a starting balance."""

    __tablename__ = "erp_bank_statements"
    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "tenant_id"],
            ["erp_bank_accounts.id", "erp_bank_accounts.tenant_id"],
        ),
        UniqueConstraint("account_id", "content_hash"),
        UniqueConstraint("id", "account_id", "tenant_id"),
        CheckConstraint("coverage_end >= coverage_start"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    account_id: Mapped[str] = mapped_column(String, index=True)
    content_hash: Mapped[str]
    coverage_start: Mapped[date] = mapped_column(Date)
    coverage_end: Mapped[date] = mapped_column(Date)
    complete: Mapped[bool] = mapped_column(default=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    payload: Mapped[dict] = mapped_column(JSONB)


class BankTransaction(Base):
    __tablename__ = "erp_bank_transactions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "tenant_id"],
            ["erp_bank_accounts.id", "erp_bank_accounts.tenant_id"],
        ),
        ForeignKeyConstraint(
            ["statement_id", "account_id", "tenant_id"],
            [
                "erp_bank_statements.id",
                "erp_bank_statements.account_id",
                "erp_bank_statements.tenant_id",
            ],
        ),
        UniqueConstraint("account_id", "external_reference"),
        UniqueConstraint("id", "tenant_id"),
        UniqueConstraint("id", "account_id", "tenant_id"),
        ForeignKeyConstraint(
            ["reversal_of_id", "account_id", "tenant_id"],
            [
                "erp_bank_transactions.id",
                "erp_bank_transactions.account_id",
                "erp_bank_transactions.tenant_id",
            ],
        ),
        Index("ix_bank_transaction_date", "account_id", "booked_on", "id"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    account_id: Mapped[str] = mapped_column(String)
    statement_id: Mapped[str] = mapped_column(String)
    external_reference: Mapped[str]
    booked_on: Mapped[date] = mapped_column(Date)
    value_on: Mapped[date | None] = mapped_column(Date)
    signed_amount: Mapped[Decimal] = mapped_column(MONEY)
    status: Mapped[str] = mapped_column(default="posted")
    category: Mapped[str | None]
    reversal_of_id: Mapped[str | None] = mapped_column(
        ForeignKey("erp_bank_transactions.id")
    )
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class BankBalanceObservation(Base):
    __tablename__ = "erp_bank_balances"
    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "tenant_id"],
            ["erp_bank_accounts.id", "erp_bank_accounts.tenant_id"],
        ),
        UniqueConstraint("account_id", "as_of", "kind", "external_reference"),
        Index("ix_bank_balance_asof", "account_id", "as_of"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    account_id: Mapped[str] = mapped_column(String)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    kind: Mapped[
        str
    ]  # booked, reported, available, blocked, overdraft_limit: never sum these.
    amount: Mapped[Decimal] = mapped_column(MONEY)
    position: Mapped[
        str
    ]  # opening, closing, intraday; date-only transactions cannot roll an intraday anchor.
    includes_credit_limit: Mapped[bool | None]
    confirmed: Mapped[bool] = mapped_column(default=False)
    external_reference: Mapped[str]
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict)


class BankReconciliation(Base):
    """Many-to-many bank/payment allocations; proposals never settle an obligation."""

    __tablename__ = "erp_bank_reconciliations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["transaction_id", "account_id", "tenant_id"],
            [
                "erp_bank_transactions.id",
                "erp_bank_transactions.account_id",
                "erp_bank_transactions.tenant_id",
            ],
        ),
        ForeignKeyConstraint(
            ["account_id", "store_id", "tenant_id"],
            [
                "erp_bank_account_allocations.account_id",
                "erp_bank_account_allocations.store_id",
                "erp_bank_account_allocations.tenant_id",
            ],
        ),
        ForeignKeyConstraint(
            ["payment_id", "store_id", "tenant_id"],
            ["erp_payments.id", "erp_payments.store_id", "erp_payments.tenant_id"],
        ),
        ForeignKeyConstraint(
            ["payment_component_id", "store_id", "tenant_id"],
            [
                "erp_payment_components.id",
                "erp_payment_components.store_id",
                "erp_payment_components.tenant_id",
            ],
        ),
        UniqueConstraint("transaction_id", "payment_id"),
        UniqueConstraint("transaction_id", "payment_component_id"),
        CheckConstraint("(payment_id IS NULL) <> (payment_component_id IS NULL)"),
        CheckConstraint("amount > 0"),
        CheckConstraint(
            "status <> 'confirmed' OR (confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL)"
        ),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    store_id: Mapped[str] = mapped_column(String, index=True)
    account_id: Mapped[str] = mapped_column(String, index=True)
    transaction_id: Mapped[str] = mapped_column(String, index=True)
    payment_id: Mapped[str | None] = mapped_column(String)
    payment_component_id: Mapped[str | None] = mapped_column(String)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    status: Mapped[str] = mapped_column(default="proposed")
    method: Mapped[str]
    confirmed_by: Mapped[str | None]
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
