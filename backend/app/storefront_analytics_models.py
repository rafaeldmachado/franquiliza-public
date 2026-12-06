"""Database metadata for first-party storefront analytics."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKeyConstraint, Index, SmallInteger, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class StorefrontVisit(Base):
    __tablename__ = "storefront_visits"
    __table_args__ = (
        ForeignKeyConstraint(("store_id", "tenant_id"), ("stores.id", "stores.tenant_id"), ondelete="CASCADE"),
        Index("ix_storefront_visits_report", "tenant_id", "store_id", "started_at", postgresql_where=text("NOT revoked")),
        Index("ix_storefront_visits_retention", "started_at"),
        Index("ix_storefront_visits_pending_geo", "started_at", postgresql_where=text("geo_status = 'pending'")),
    )
    tenant_id: Mapped[str] = mapped_column(primary_key=True)
    store_id: Mapped[str] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(server_default=text("false"))
    batch_count: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    geo_status: Mapped[str] = mapped_column(String(20))
    country: Mapped[str | None] = mapped_column(String(2))
    region: Mapped[str | None] = mapped_column(String(80))
    city: Mapped[str | None] = mapped_column(String(80))


class StorefrontActivity(Base):
    __tablename__ = "storefront_activity"
    __table_args__ = (
        ForeignKeyConstraint(
            ("tenant_id", "store_id", "visit_id"),
            ("storefront_visits.tenant_id", "storefront_visits.store_id", "storefront_visits.id"),
            ondelete="CASCADE",
        ),
        CheckConstraint("seq BETWEEN 1 AND 120"),
        Index("ix_storefront_activity_export", "export_day", "kind", postgresql_where=text("export_day IS NOT NULL")),
    )
    tenant_id: Mapped[str] = mapped_column(primary_key=True)
    store_id: Mapped[str] = mapped_column(primary_key=True)
    visit_id: Mapped[UUID] = mapped_column(primary_key=True)
    seq: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    elapsed_ms: Mapped[int]
    active_ms: Mapped[int]
    data: Mapped[dict] = mapped_column(JSONB)
    export_day: Mapped[date | None] = mapped_column(Date)


class StorefrontAnalyticsLimit(Base):
    __tablename__ = "storefront_analytics_limits"
    __table_args__ = (Index("ix_storefront_analytics_limit_period", "period"),)
    bucket: Mapped[str] = mapped_column(primary_key=True)
    period: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    count: Mapped[int]


class StorefrontAnalyticsExport(Base):
    __tablename__ = "storefront_analytics_exports"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    status: Mapped[str] = mapped_column(String(12))
