"""Explicit, first-party storefront event ingress."""

from datetime import timedelta
import hmac
import os
from threading import Lock
from time import monotonic
from typing import Annotated, Literal
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, UUID4, ValidationError
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from .db import Session, now
from .storefront import public_store_scope
from .storefront_analytics_config import enabled, export_support, read_proof, signature
from .storefront_analytics_limits import spend
from .storefront_geo import geo_status, mark_unavailable, queue_lookup, trusted_ip
from .storefront_presentation import label_for, presentation_for

router = APIRouter(prefix="/api/v1")
MAX_BODY = 16_384
VISIT_LIFETIME = timedelta(hours=2)
MAX_TIMING = int(VISIT_LIFETIME.total_seconds() * 1_000)
Timing = Annotated[int, Field(ge=0, le=MAX_TIMING)]
Token = Annotated[str, Field(max_length=1_100, pattern=r"^[A-Za-z0-9_-]+\.[0-9a-f]{64}$")]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Start(Payload):
    operation: Literal["start"]
    visit: UUID4
    consent: Literal["storefront-v1"]


class Authorized(Payload):
    visit: UUID4
    token: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Revoke(Authorized):
    operation: Literal["revoke"]


class Activity(Payload):
    seq: Annotated[int, Field(ge=1, le=120)]
    elapsed_ms: Timing
    active_ms: Timing


class Presence(Activity):
    kind: Literal["presence", "search_used", "search_cleared"]


class Sort(Activity):
    kind: Literal["sort_changed"]
    sort: Literal["default", "name", "newest", "best-sellers", "discount", "price-asc", "price-desc"]


class FilterApplied(Activity):
    kind: Literal["filter_applied"]
    ref: Token


class FilterCleared(Activity):
    kind: Literal["filter_cleared"]
    field: Annotated[str, Field(min_length=1, max_length=120)]


class ProductActivity(Activity):
    ref: Token


class ProductOpen(ProductActivity):
    kind: Literal["product_open", "whatsapp_product"]
    position: Annotated[int | None, Field(ge=1, le=10_000)] = None
    since_filter_ms: Timing | None = None


class VisibleProduct(ProductActivity):
    kind: Literal["product_initial_view", "product_scroll_pause", "product_detail_time"]
    duration_ms: Annotated[int, Field(ge=250, le=MAX_TIMING)]


class CartActivity(ProductActivity):
    kind: Literal["cart_add", "cart_remove", "cart_quantity"]
    source: Literal["catalog", "detail", "drawer"]
    previous: Annotated[int, Field(ge=0, le=9_999)]
    quantity: Annotated[int, Field(ge=0, le=9_999)]


class CartHandoff(Activity):
    kind: Literal["whatsapp_cart_drawer", "whatsapp_cart_summary"]
    lines: Annotated[int, Field(ge=1, le=500)]


Event = Annotated[
    Presence | Sort | FilterApplied | FilterCleared | ProductOpen | VisibleProduct | CartActivity | CartHandoff,
    Field(discriminator="kind"),
]


class Batch(Authorized):
    operation: Literal["events"]
    events: Annotated[list[Event], Field(min_length=1, max_length=16)]


payload_type = TypeAdapter(Annotated[Start | Batch | Revoke, Field(discriminator="operation")])


class IngressLimit:
    """Cheap process-level gate for invalid traffic before consuming the body or database."""

    def __init__(self):
        self.available = 60.0
        self.updated = monotonic()
        self.lock = Lock()

    def take(self):
        with self.lock:
            at = monotonic()
            self.available = min(60, self.available + (at - self.updated) * 30)
            self.updated = at
            if self.available < 1:
                return False
            self.available -= 1
            return True


ingress_limit = IngressLimit()


def invalid(status=422):
    return HTTPException(status, "Atividade da vitrine indisponível.", headers={"Cache-Control": "no-store"})


async def parse(request):
    origin = os.getenv("STOREFRONT_ANALYTICS_ORIGIN")
    if request.headers.get("sec-fetch-site") != "same-origin" or (
        origin and request.headers.get("origin") != origin
    ):
        raise invalid(403)
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
        raise invalid(415)
    size = request.headers.get("content-length")
    if size and (len(size) > 6 or not size.isdecimal() or int(size) > MAX_BODY):
        raise invalid(413)
    buffer = bytearray()
    try:
        async for chunk in request.stream():
            if len(buffer) + len(chunk) > MAX_BODY:
                raise invalid(413)
            buffer.extend(chunk)
    except ClientDisconnect:
        raise invalid(400) from None
    try:
        value = payload_type.validate_json(buffer)
    except (ValidationError, ValueError):
        raise invalid() from None
    if not isinstance(value, Revoke) and (
        request.headers.get("sec-gpc") == "1" or request.headers.get("dnt") == "1"
    ):
        raise invalid(403)
    return value


def scope_store(db, slug):
    store = public_store_scope(db, slug)
    db.execute(text("SELECT set_config('app.store_id', :store, true)"), {"store": store.id})
    return store


def start(db, scope, clock, address):
    created = db.scalar(text("""
        INSERT INTO storefront_visits (tenant_id, store_id, id, started_at, geo_status)
        VALUES (:tenant, :store, :visit, :clock, 'disabled')
        ON CONFLICT DO NOTHING RETURNING id
    """), dict(scope, clock=clock))
    if not created:
        visit = db.execute(text("""
            SELECT started_at, revoked FROM storefront_visits
            WHERE tenant_id = :tenant AND store_id = :store AND id = :visit
        """), scope).one()
        if visit.revoked or clock - visit.started_at > VISIT_LIFETIME:
            raise invalid(410)
        return False
    minute = clock.replace(second=0, microsecond=0)
    day = minute.replace(hour=0, minute=0)
    if not all(spend(db, bucket, period, limit) for bucket, period, limit in (
        ("start:minute", minute, 180), ("start:day", day, 2_500),
        ("start:store:minute:" + scope["store"], minute, 30),
        ("start:store:day:" + scope["store"], day, 500),
    )):
        raise invalid(429)
    status = geo_status(db, address)
    db.execute(text("""
        UPDATE storefront_visits SET geo_status = :status
        WHERE tenant_id = :tenant AND store_id = :store AND id = :visit
    """), dict(scope, status=status))
    return status == "pending"


def event_data(db, store, event, age_ms):
    if event.active_ms > event.elapsed_ms or event.elapsed_ms > age_ms + 15_000:
        raise invalid()
    result = event.model_dump(exclude={"seq", "kind", "active_ms", "elapsed_ms", "ref"}, exclude_none=True)
    if isinstance(event, ProductActivity):
        values = read_proof(store, "product", event.ref)
        if values is None:
            raise invalid()
        product, group, name, variant = values
        result.update(product=product, group=group or product, name=name, variant=variant)
    if isinstance(event, (FilterApplied, FilterCleared)):
        presentation = presentation_for(db, store)
        if isinstance(event, FilterApplied):
            values = read_proof(store, "facet", event.ref)
            if values is None:
                raise invalid()
            field, label = values
            result["label"] = label
        else:
            field = event.field
        if field not in (presentation.primary_filter, *presentation.secondary_filters):
            raise invalid()
        result.update(field=field, filter=label_for(field))
    if isinstance(event, Sort) and event.sort in ("discount", "price-asc", "price-desc"):
        if not store.settings.get("storefront", {}).get("show_prices", True):
            raise invalid()
    if isinstance(event, VisibleProduct):
        minimum = 250 if event.kind == "product_detail_time" else 1_500
        if not minimum <= event.duration_ms <= event.active_ms:
            raise invalid()
    if isinstance(event, ProductOpen) and (event.since_filter_ms or 0) > event.active_ms:
        raise invalid()
    if isinstance(event, CartActivity):
        possible = (
            (event.kind == "cart_add" and event.previous == 0 and event.quantity == 1)
            or (event.kind == "cart_remove" and event.previous > 0 and event.quantity == 0)
            or (event.kind == "cart_quantity" and min(event.previous, event.quantity) > 0
                and abs(event.quantity - event.previous) == 1)
        )
        if not possible:
            raise invalid()
    return result


def write_events(db, store, scope, events, clock, started_at):
    age_ms = int((clock - started_at).total_seconds() * 1_000)
    day = clock.replace(hour=0, minute=0, second=0, microsecond=0)
    values = [dict(
        seq=event.seq, kind=event.kind, elapsed_ms=event.elapsed_ms, active_ms=event.active_ms,
        data=event_data(db, store, event, age_ms),
    ) for event in events]
    inserted = db.scalar(text("""
        WITH inserted AS (
            INSERT INTO storefront_activity (tenant_id, store_id, visit_id, seq, kind, elapsed_ms, active_ms, data, export_day)
            SELECT :tenant, :store, :visit, item.seq, item.kind, item.elapsed_ms, item.active_ms, item.data, :export_day
            FROM jsonb_to_recordset(:events) AS item(seq integer, kind text, elapsed_ms integer, active_ms integer, data jsonb)
            ON CONFLICT DO NOTHING RETURNING 1
        ) SELECT count(*) FROM inserted
    """).bindparams(bindparam("events", type_=JSONB)), dict(
        scope, events=values, export_day=day.date() if export_support() else None,
    ))
    if inserted and not all(spend(db, bucket, day, limit, inserted) for bucket, limit in (
        ("events:day", 30_000), ("events:store:day:" + scope["store"], 5_000),
    )):
        raise invalid(429)


def process(slug, value, address):
    pending = False
    clock = now()
    with Session.begin() as db:
        store = scope_store(db, slug)
        if not enabled(store):
            raise invalid(404)
        scope = {"tenant": store.tenant_id, "store": store.id, "visit": value.visit}
        token = signature(store, "visit", str(value.visit))
        if isinstance(value, Start):
            pending = start(db, scope, clock, address)
        else:
            if not hmac.compare_digest(token, value.token):
                raise invalid(403)
            visit = db.execute(text("""
                SELECT started_at, revoked, batch_count FROM storefront_visits
                WHERE tenant_id = :tenant AND store_id = :store AND id = :visit FOR UPDATE
            """), scope).one_or_none()
            if isinstance(value, Revoke):
                db.execute(text("""
                    UPDATE storefront_visits SET revoked = true, geo_status = 'disabled',
                        country = NULL, region = NULL, city = NULL
                    WHERE tenant_id = :tenant AND store_id = :store AND id = :visit AND NOT revoked
                """), scope)
                db.execute(text("""
                    DELETE FROM storefront_activity WHERE tenant_id = :tenant AND store_id = :store AND visit_id = :visit
                """), scope)
            else:
                if not visit or visit.revoked or clock - visit.started_at > VISIT_LIFETIME:
                    raise invalid(410)
                if visit.batch_count >= 60:
                    raise invalid(429)
                write_events(db, store, scope, value.events, clock, visit.started_at)
                db.execute(text("""
                    UPDATE storefront_visits SET batch_count = batch_count + 1
                    WHERE tenant_id = :tenant AND store_id = :store AND id = :visit
                """), scope)
    if pending and not queue_lookup(scope, address):
        # A busy executor drops enrichment. The visit and its activity still count.
        mark_unavailable(scope)
    if isinstance(value, Start):
        return {"token": token}
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/public/stores/{slug}/analytics")
async def storefront_activity(slug: str, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if not ingress_limit.take():
        raise invalid(429)
    value = await parse(request)
    address = trusted_ip(request.headers) if isinstance(value, Start) else None
    return await run_in_threadpool(process, slug, value, address)
