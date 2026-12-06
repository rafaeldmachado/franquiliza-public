"""Store-scoped catalog snapshots published by the ERP worker."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class StorefrontCatalogState(Base):
    __tablename__ = "storefront_catalog_state"
    __table_args__ = (
        ForeignKeyConstraint(
            ("store_id", "tenant_id"),
            ("stores.id", "stores.tenant_id"),
            ondelete="CASCADE",
        ),
        UniqueConstraint("store_id", "tenant_id", name="uq_storefront_catalog_scope"),
        Index(
            "ix_storefront_catalog_pending",
            "requested_at",
            "store_id",
            postgresql_where=text("published_revision IS DISTINCT FROM revision"),
        ),
    )
    store_id: Mapped[str] = mapped_column(primary_key=True)
    tenant_id: Mapped[str]
    revision: Mapped[str]
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    published_revision: Mapped[str | None]
    scope: Mapped[dict | None] = mapped_column(JSONB)
    facet_options: Mapped[dict | None] = mapped_column(JSONB)


class StorefrontCatalogVariant(Base):
    __tablename__ = "storefront_catalog_variants"
    __table_args__ = (
        ForeignKeyConstraint(
            ("store_id", "tenant_id"),
            ("storefront_catalog_state.store_id", "storefront_catalog_state.tenant_id"),
            ondelete="CASCADE",
        ),
    )
    store_id: Mapped[str] = mapped_column(primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str]
    product_id: Mapped[str]
    record_id: Mapped[str]
    connection_id: Mapped[str | None]
    external_id: Mapped[str | None]
    group_key: Mapped[str]
    stock: Mapped[Decimal] = mapped_column(Numeric(28, 8))
    has_photo: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    name_rank: Mapped[int]
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    search_terms: Mapped[list[str]] = mapped_column(ARRAY(Text))
    facets: Mapped[dict] = mapped_column(JSONB)


class StorefrontCatalogField(Base):
    __tablename__ = "storefront_catalog_fields"
    __table_args__ = (
        ForeignKeyConstraint(
            ("store_id", "tenant_id"),
            ("stores.id", "stores.tenant_id"),
            ondelete="CASCADE",
        ),
    )

    store_id: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    tenant_id: Mapped[str]
