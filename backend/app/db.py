import os
from contextlib import contextmanager
import simplejson
from functools import partial
from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import (
    create_engine,
    String,
    DateTime,
    JSON,
    UniqueConstraint,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Boolean,
    LargeBinary,
    Index,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

engine = create_engine(
    os.environ.get(
        "DATABASE_URL",
        "postgresql+psycopg://franquiliza:local@localhost:5432/franquiliza",
    ),
    pool_pre_ping=True,
    hide_parameters=True,
    json_serializer=partial(simplejson.dumps, use_decimal=True),
    json_deserializer=partial(simplejson.loads, use_decimal=True),
)
Session = sessionmaker(engine, expire_on_commit=False)


def uid():
    return str(uuid4())


def now():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    name: Mapped[str]
    modules: Mapped[list] = mapped_column(
        JSON, default=lambda: ["dashboard", "catalog", "queue", "shifts"]
    )


class StorefrontBrand(Base):
    __tablename__ = "storefront_brands"
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    theme: Mapped[dict] = mapped_column(JSON)
    asset_prefix: Mapped[str] = mapped_column(String(120))
    catalog_normalization: Mapped[dict | None] = mapped_column(JSON)
    catalog_behavior: Mapped[dict | None] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(Integer)


class StorefrontBrandChange(Base):
    __tablename__ = "storefront_brand_changes"
    brand_id: Mapped[str] = mapped_column(
        ForeignKey("storefront_brands.id"), primary_key=True
    )
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    subject: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Store(Base):
    __tablename__ = "stores"
    __table_args__ = (UniqueConstraint("id", "tenant_id", name="uq_store_tenant"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str]
    slug: Mapped[str] = mapped_column(String, unique=True)
    timezone: Mapped[str] = mapped_column(default="America/Sao_Paulo")
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    storefront_brand_id: Mapped[str | None] = mapped_column(
        ForeignKey("storefront_brands.id"), index=True
    )


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("subject", "tenant_id", "store_id"),
        UniqueConstraint("tenant_id", "store_id", "erp_user_key", name="uq_membership_erp_user"),
        CheckConstraint(
            "(erp_user_key IS NULL AND active) OR (erp_user_key IS NOT NULL AND store_id IS NOT NULL AND role <> 'owner')",
            name="ck_membership_erp_scope",
        ),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    subject: Mapped[str] = mapped_column(index=True)
    name: Mapped[str]
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    store_id: Mapped[str | None] = mapped_column(ForeignKey("stores.id"))
    role: Mapped[str]
    permissions: Mapped[list] = mapped_column(JSON, default=list)
    erp_user_key: Mapped[str | None]
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class Record(Base):
    __tablename__ = "records"
    __table_args__ = (
        UniqueConstraint("tenant_id", "store_id", "kind", "source_id"),
        UniqueConstraint("id", "tenant_id", "store_id", name="uq_record_store_scope"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"), index=True)
    kind: Mapped[str] = mapped_column(index=True)
    source_id: Mapped[str]
    data: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class StorefrontProductAsset(Base):
    __tablename__ = "storefront_product_assets"
    __table_args__ = (
        ForeignKeyConstraint(
            ("product_id", "tenant_id", "store_id"),
            ("records.id", "records.tenant_id", "records.store_id"),
            ondelete="CASCADE",
        ),
    )
    product_id: Mapped[str] = mapped_column(String, primary_key=True)
    tenant_id: Mapped[str]
    store_id: Mapped[str]
    source_url: Mapped[str | None] = mapped_column(String(2048))
    digest: Mapped[str | None] = mapped_column(String(64))
    content: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)


class StorefrontGalleryImage(Base):
    __tablename__ = "storefront_gallery_images"
    __table_args__ = (
        ForeignKeyConstraint(
            ("store_id", "tenant_id"), ("stores.id", "stores.tenant_id"),
            ondelete="CASCADE",
        ),
    )
    store_id: Mapped[str] = mapped_column(primary_key=True)
    tenant_id: Mapped[str]
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class StorefrontBrandMedia(Base):
    __tablename__ = "storefront_brand_media"
    brand_id: Mapped[str] = mapped_column(
        ForeignKey("storefront_brands.id"), primary_key=True
    )
    reference: Mapped[str] = mapped_column(String(100), primary_key=True)
    selector_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    data: Mapped[dict] = mapped_column(JSON)
    subject: Mapped[str]
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class StorefrontBrandImage(Base):
    __tablename__ = "storefront_brand_images"
    brand_id: Mapped[str] = mapped_column(
        ForeignKey("storefront_brands.id"), primary_key=True
    )
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    subject: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class StorefrontBrandImportKey(Base):
    __tablename__ = "storefront_brand_import_keys"
    brand_id: Mapped[str] = mapped_column(
        ForeignKey("storefront_brands.id"), primary_key=True
    )
    digest: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class StorefrontAssetKey(Base):
    __tablename__ = "storefront_asset_keys"
    __table_args__ = (
        ForeignKeyConstraint(
            ("store_id", "tenant_id"), ("stores.id", "stores.tenant_id")
        ),
    )
    store_id: Mapped[str] = mapped_column(String, primary_key=True)
    tenant_id: Mapped[str]
    subject: Mapped[str]
    digest: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (UniqueConstraint("tenant_id", "idempotency_key"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"), index=True)
    subject: Mapped[str]
    kind: Mapped[str]
    data: Mapped[dict] = mapped_column(JSON)
    idempotency_key: Mapped[str] = mapped_column(default=uid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Connection(Base):
    __tablename__ = "connections"
    __table_args__ = (
        UniqueConstraint("id", "tenant_id", "store_id", name="uq_connection_scope"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"))
    provider: Mapped[str] = mapped_column(default="varejonline")
    branch_id: Mapped[str]
    upstream_namespace: Mapped[str | None]
    credentials: Mapped[str] = mapped_column(default="")
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(default="disconnected")
    interval_seconds: Mapped[int] = mapped_column(Integer, default=180)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    checkpoints: Mapped[dict] = mapped_column(JSON, default=dict)
    last_sync: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index(
            "uq_erp_active_job",
            "connection_id",
            "resource",
            unique=True,
            postgresql_where=text("status IN ('pending','running')"),
        ),
        Index("ix_erp_job_claim", "status", "available_at", "lease_until"),
        Index(
            "ix_erp_job_last_started",
            "connection_id",
            text("started_at DESC"),
            text("id DESC"),
            postgresql_where=text("started_at IS NOT NULL"),
        ),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    connection_id: Mapped[str] = mapped_column(ForeignKey("connections.id"), index=True)
    resource: Mapped[str] = mapped_column(default="", server_default="")
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(default="pending")
    attempts: Mapped[int] = mapped_column(default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rows: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None]


class OAuthState(Base):
    __tablename__ = "oauth_states"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    connection_id: Mapped[str] = mapped_column(ForeignKey("connections.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


@contextmanager
def tenant_session(access, write=False, *, repeatable_read=False):
    with Session() as db:
        if repeatable_read:
            db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        db.execute(
            text(
                "SELECT set_config('app.tenant_id', :tenant, true), "
                "set_config('app.store_id', :store, true)"
            ),
            {"tenant": access.tenant_id, "store": access.store_id},
        )
        try:
            yield db
            if write:
                db.commit()
        except Exception:
            db.rollback()
            raise


# Register the integration schema with the shared SQLAlchemy metadata.
from . import erp_models as erp_models  # noqa: E402,F401
from . import storefront_index_models as storefront_index_models  # noqa: E402,F401
from . import crm_models as crm_models  # noqa: E402,F401
from . import storefront_analytics_models as storefront_analytics_models  # noqa: E402,F401

from . import storefront_customer_models as _storefront_customer_models  # noqa: F401, E402
