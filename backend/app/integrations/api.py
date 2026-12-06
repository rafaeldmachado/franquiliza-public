"""Store-scoped canonical reads and integration controls. Source payloads require ERP administration."""

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AfterValidator, BaseModel, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import aliased

from ..auth import identity, authorize
from ..db import Connection, Job, tenant_session, now
from ..erp_models import (
    Document,
    DocumentLine,
    InventoryBalance,
    Location,
    Obligation,
    Party,
    Payment,
    PaymentComponent,
    PriceList,
    PricingRule,
    FinanceEntry,
    Price,
    Reservation,
    Settlement,
    SourceRecord,
    SyncStream,
)
from . import varejonline
from .adapters import get_adapter
from .client import connection_lock_key
from .datasets import shared_resources, VISIBLE_PARTIES, VISIBLE_STREAMS, VisibleProduct, VisibleProductSource

router = APIRouter(prefix="/api/v1/stores/{store_id}")
MODELS = {
    "products": VisibleProduct,
    "parties": aliased(Party, VISIBLE_PARTIES, adapt_on_names=True),
    "locations": Location,
    "documents": Document,
    "document-lines": DocumentLine,
    "inventory-balances": InventoryBalance,
    "reservations": Reservation,
    "obligations": Obligation,
    "settlements": Settlement,
    "payments": Payment,
    "prices": Price,
    "price-lists": PriceList,
    "pricing-rules": PricingRule,
    "payment-components": PaymentComponent,
    "finance-entries": FinanceEntry,
}


def validate_resources(values: list[str]) -> list[str]:
    if len(set(values)) != len(values) or any(
        v not in varejonline.RESOURCES for v in values
    ):
        raise ValueError("Select unique supported resources")
    return values


ResourceSelection = Annotated[
    list[str], Field(min_length=1, max_length=100), AfterValidator(validate_resources)
]


class ERPConfig(BaseModel):
    resources: ResourceSelection = Field(
        default_factory=lambda: list(varejonline.DEFAULT_RESOURCES)
    )
    initial_since: datetime = datetime(1900, 1, 1, tzinfo=timezone.utc)
    fetch_invoice_xml: bool = True
    webhooks_enabled: bool = True
    reconciliation_seconds: int = Field(default=900, ge=60, le=86400)

    @field_validator("initial_since")
    @classmethod
    def valid_since(cls, value):
        if value.tzinfo is None or value > now():
            raise ValueError("initial_since must be a past timestamp with timezone")
        return value


class ConnectionSettings(BaseModel):
    paused: bool | None = None
    interval_seconds: int | None = Field(default=None, ge=60, le=86400)
    config: ERPConfig | None = None
    resources: ResourceSelection | None = None


class SyncInput(BaseModel):
    resource: str | None = Field(default=None, max_length=150)
    full_refresh: bool = False


def connection_for(db, access, connection_id, *, lock=False):
    query = select(Connection).where(
        Connection.id == connection_id,
        Connection.tenant_id == access.tenant_id,
        Connection.store_id == access.store_id,
    )
    if lock:
        # Match worker lock ordering, and never wait behind a long running import.
        if not db.scalar(
            text("SELECT pg_try_advisory_xact_lock(:key)"),
            {"key": connection_lock_key(connection_id)},
        ):
            raise HTTPException(409, "Sincronização em andamento; tente novamente")
        query = query.with_for_update()
    connection = db.scalar(query)
    if not connection:
        raise HTTPException(404)
    return connection


def serialize(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: serialize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [serialize(item) for item in value]
    return value


def row_data(row):
    return serialize(
        {column.name: getattr(row, column.name) for column in row.__table__.columns}
    )


@router.get("/erp/resources")
def resources(store_id: str, c=Depends(identity)):
    authorize(c, store_id, "connections:write")
    return {
        "provider": "varejonline",
        "resources": [
            {
                "name": r.name,
                "canonical": r.canonical,
                "incremental": r.incremental,
                "interval_seconds": r.interval,
                "scope": "branch" if r.branch_required else "company_reference",
            }
            for r in varejonline.RESOURCES.values()
        ],
    }


@router.get("/erp/{domain}")
def canonical_list(
    store_id: str,
    domain: str,
    connection_id: str | None = None,
    after: UUID | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    kind: str | None = None,
    direction: str | None = None,
    status: str | None = None,
    document_id: UUID | None = None,
    obligation_id: UUID | None = None,
    since: date | None = None,
    until: date | None = None,
    c=Depends(identity),
):
    access = authorize(c, store_id, "erp:read")
    model = MODELS.get(domain)
    if model is None:
        raise HTTPException(404)
    with tenant_session(access) as db:
        query = select(model).where(
            model.tenant_id == access.tenant_id, model.store_id == store_id
        )
        # Hide stale projections when their latest source version is quarantined.
        source_key = (
            model.document_id
            if model is DocumentLine
            else model.obligation_id
            if model in (Settlement, PaymentComponent)
            else model.id
        )
        if domain not in ("products", "parties") and model is not FinanceEntry:
            query = query.join(SourceRecord, SourceRecord.id == source_key).where(
                SourceRecord.mapping_error.is_(None)
            )
        if connection_id:
            if not hasattr(model, "connection_id"):
                raise HTTPException(422, "Filtro incompatível com o recurso")
            query = query.where(model.connection_id == connection_id)
        if after:
            query = query.where(model.id > str(after))
        for field, value in (
            ("kind", kind),
            ("direction", direction),
            ("status", status),
            ("document_id", str(document_id) if document_id else None),
            ("obligation_id", str(obligation_id) if obligation_id else None),
        ):
            if value is not None:
                if not hasattr(model, field):
                    raise HTTPException(422, "Filtro incompatível com o recurso")
                query = query.where(getattr(model, field) == value)
        if since or until:
            date_field = getattr(
                model,
                "business_date",
                getattr(model, "due_date", getattr(model, "as_of", None)),
            )
            if date_field is None:
                raise HTTPException(422, "Filtro de data incompatível com o recurso")
            if since:
                query = query.where(date_field >= since)
            if until:
                query = query.where(date_field <= until)
        if domain == "parties" and not connection_id:
            query = query.ext(distinct_on(model.id)).order_by(
                model.id, model.connection_id
            )
        else:
            query = query.order_by(model.id)
        rows = db.scalars(query.limit(limit + 1)).all()
        return {
            "items": [row_data(row) for row in rows[:limit]],
            "next_cursor": rows[limit - 1].id if len(rows) > limit else None,
        }


@router.get("/erp/sources/{source_id}")
def source_detail(store_id: str, source_id: UUID, c=Depends(identity)):
    access = authorize(c, store_id, "connections:write")
    with tenant_session(access) as db:
        record = db.scalar(
            select(SourceRecord).where(
                SourceRecord.id == str(source_id),
                SourceRecord.tenant_id == access.tenant_id,
                SourceRecord.store_id == store_id,
                SourceRecord.resource.not_in(("parties", "products", "services")),
            )
        )
        if record:
            return row_data(record)
        product = db.scalar(select(VisibleProductSource).where(
            VisibleProductSource.id == str(source_id),
            VisibleProductSource.tenant_id == access.tenant_id,
            VisibleProductSource.store_id == store_id,
        ))
        if product is not None:
            return row_data(product)
        party = (
            db.execute(
                text("""
            SELECT * FROM erp_party_sources WHERE tenant_id=:tenant AND store_id=:store AND id=:id
            ORDER BY connection_id LIMIT 1
        """),
                {"tenant": access.tenant_id, "store": store_id, "id": str(source_id)},
            )
            .mappings()
            .first()
        )
        if not party:
            raise HTTPException(404)
        return serialize(dict(party))


@router.get("/connections/{connection_id}/streams")
def stream_status(
    store_id: str,
    connection_id: str,
    after: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=100, ge=1, le=200),
    group: Literal["fiscal_files", "price_items"] | None = None,
    issues_only: bool = False,
    enabled_only: bool = False,
    order: Literal["id", "status"] = "id",
    c=Depends(identity),
):
    access = authorize(c, store_id, "connections:write")
    with tenant_session(access) as db:
        connection = connection_for(db, access, connection_id)
        from .health import status_priority, page_after, page_cursor, stream_retry_at

        stream = VISIBLE_STREAMS.c
        rank = status_priority(stream.status, stream.error, stream.quarantine_count)
        query = select(
            VISIBLE_STREAMS,
            rank.label("status_order"),
            stream_retry_at(connection).label("next_retry_at"),
        ).where(
            stream.connection_id == connection_id,
            stream.tenant_id == access.tenant_id,
            stream.store_id == store_id,
        )
        if enabled_only:
            query = query.where(
                get_adapter(connection.provider).enabled_streams(
                    connection, stream.resource
                )
            )
        if group:
            from .health import group_filter

            query = query.where(group_filter(group))
        if issues_only:
            from sqlalchemy import or_

            query = query.where(
                or_(
                    stream.error.is_not(None),
                    stream.status.in_(("failed", "completed_with_errors")),
                    stream.quarantine_count > 0,
                )
            )
        if after and order == "id":
            try:
                after = str(UUID(after))
            except ValueError:
                raise HTTPException(422, "Cursor inválido") from None
        query = page_after(query, rank, stream.id, after, order)
        ordering = (rank, stream.id) if order == "status" else (stream.id,)
        rows = [
            serialize(dict(row))
            for row in db.execute(query.order_by(*ordering).limit(limit + 1)).mappings()
        ]
        return {
            "items": rows[:limit],
            "next_cursor": page_cursor(rows[limit - 1], "id", order)
            if len(rows) > limit
            else None,
        }


@router.get("/connections/{connection_id}/streams/summary")
def stream_health_summary(
    store_id: str,
    connection_id: str,
    after: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=100, ge=1, le=200),
    order: Literal["resource", "status"] = "resource",
    c=Depends(identity),
):
    from .health import stream_summary

    access = authorize(c, store_id, "connections:write")
    with tenant_session(access) as db:
        connection = connection_for(db, access, connection_id)
        return stream_summary(
            db,
            access.tenant_id,
            store_id,
            connection,
            after=after,
            limit=limit,
            order=order,
        )


@router.patch("/connections/{connection_id}")
def configure_connection(
    store_id: str, connection_id: str, p: ConnectionSettings, c=Depends(identity)
):
    access = authorize(c, store_id, "connections:write")
    with tenant_session(access, write=True) as db:
        connection = connection_for(db, access, connection_id, lock=True)
        if p.paused is not None:
            connection.paused = p.paused
        if p.interval_seconds is not None:
            connection.interval_seconds = p.interval_seconds
        if p.config is not None:
            changed_since = (
                datetime.fromisoformat(
                    connection.config.get(
                        "initial_since", "1900-01-01T00:00:00+00:00"
                    ).replace("Z", "+00:00")
                )
                != p.config.initial_since
            )
            connection.config = {
                **p.config.model_dump(mode="json"),
                **(
                    {"source": connection.config["source"]}
                    if "source" in connection.config
                    else {}
                ),
            }
            if changed_since:
                for stream in db.scalars(
                    select(SyncStream).where(SyncStream.connection_id == connection_id)
                ):
                    stream.watermark = None
                    stream.cycle_started_at = None
                    stream.offset = 0
                    stream.cursor = {}
                    stream.last_page_hash = None
                    stream.next_poll_at = now()
                    stream.status = "pending"
        if p.resources is not None:
            connection.config = {**connection.config, "resources": p.resources}
        from ..main import audit

        audit(
            db,
            access,
            "connection.configured",
            {
                "connection_id": connection_id,
                **p.model_dump(include={"resources"}, exclude_none=True),
            },
        )
    return {"ok": True}


def queue_stream_refresh(db, connection, name, *, full_refresh=False):
    stream = db.scalar(select(SyncStream).where(
        SyncStream.connection_id == connection.id, SyncStream.resource == name,
    ))
    if stream is None:
        stream = SyncStream(
            tenant_id=connection.tenant_id, store_id=connection.store_id,
            connection_id=connection.id, resource=name,
        )
        db.add(stream)
    if full_refresh:
        stream.watermark = None
        stream.cycle_started_at = None
        stream.offset = 0
        stream.cursor = {}
        stream.last_page_hash = None
    stream.status = "pending"
    stream.next_poll_at = now()
    stream.error = None
    for job in db.scalars(select(Job).where(
        Job.connection_id == connection.id, Job.resource == name, Job.status == "pending",
    )):
        job.available_at = now()
        job.attempts = 0


@router.post("/connections/{connection_id}/sync")
def request_sync(store_id: str, connection_id: str, p: SyncInput, c=Depends(identity)):
    access = authorize(c, store_id, "connections:write")
    with tenant_session(access, write=True) as db:
        connection = connection_for(db, access, connection_id, lock=True)
        if connection.status != "connected":
            raise HTTPException(409, "Autorize a conexão antes de sincronizar")
        from ..worker import enabled_resources, is_enabled

        shared = shared_resources(db, connection.id)
        if p.resource in shared:
            raise HTTPException(
                409, "Este recurso é sincronizado pela origem compartilhada"
            )
        names = [p.resource] if p.resource else enabled_resources(connection)
        for name in names:
            if name in shared:
                continue
            try:
                varejonline.resource_for(name)
            except ValueError:
                raise HTTPException(422, "Recurso desconhecido") from None
            if not is_enabled(connection, name):
                raise HTTPException(422, "Recurso desabilitado")
            # Pending retries are made immediately eligible, retaining their cursor.
            queue_stream_refresh(db, connection, name, full_refresh=p.full_refresh)
        from ..main import audit

        audit(
            db,
            access,
            "connection.sync_requested",
            {"connection_id": connection_id, **p.model_dump()},
        )
    return {"ok": True}


@router.get("/connections/{connection_id}/webhooks")
def webhook_status(store_id: str, connection_id: str, c=Depends(identity)):
    from .webhook_health import webhook_report

    access = authorize(c, store_id, "connections:write")
    with tenant_session(access) as db:
        connection_for(db, access, connection_id)
        return webhook_report(db, access.tenant_id, store_id, connection_id)


@router.post("/connections/{connection_id}/webhooks/retry")
def retry_webhooks(store_id: str, connection_id: str, c=Depends(identity)):
    access = authorize(c, store_id, "connections:write")
    with tenant_session(access, write=True) as db:
        connection = connection_for(db, access, connection_id, lock=True)
        if connection.status != "connected":
            raise HTTPException(409, "Autorize a conexão antes de sincronizar")
        # Subscription mutation is worker-only. A connection setting requests recovery.
        connection.config = {**connection.config, "retry_webhooks": True}
    return {"ok": True}
