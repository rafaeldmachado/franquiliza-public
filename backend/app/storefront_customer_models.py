"""Store-scoped browser registrations and product interest history."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKeyConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class StorefrontCustomer(Base):
    __tablename__ = "storefront_customers"
    __table_args__ = (
        ForeignKeyConstraint(
            ("store_id", "tenant_id"),
            ("stores.id", "stores.tenant_id"),
            ondelete="CASCADE",
        ),
        Index("ix_storefront_customers_phone", "tenant_id", "store_id", "phone_key"),
    )
    tenant_id: Mapped[str] = mapped_column(primary_key=True)
    store_id: Mapped[str] = mapped_column(primary_key=True)
    device: Mapped[str] = mapped_column(primary_key=True)
    phone_key: Mapped[str]
    phone_encrypted: Mapped[str]
    name_encrypted: Mapped[str | None]
    marketing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unsubscribed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StorefrontLike(Base):
    __tablename__ = "storefront_likes"
    __table_args__ = (
        ForeignKeyConstraint(
            ("tenant_id", "store_id", "device"),
            (
                "storefront_customers.tenant_id",
                "storefront_customers.store_id",
                "storefront_customers.device",
            ),
            ondelete="CASCADE",
        ),
        Index("ix_storefront_likes_product", "tenant_id", "store_id", "product"),
    )
    tenant_id: Mapped[str] = mapped_column(primary_key=True)
    store_id: Mapped[str] = mapped_column(primary_key=True)
    device: Mapped[str] = mapped_column(primary_key=True)
    product: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    unliked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
