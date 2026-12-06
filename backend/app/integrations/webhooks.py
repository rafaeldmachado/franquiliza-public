"""Durable notification hints. Only authenticated ERP re-reads change business data."""

import hashlib
import hmac
import os
import re
import secrets
from datetime import timedelta
from urllib.parse import urlsplit
from uuid import UUID

from cryptography.fernet import Fernet
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import case, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from starlette.concurrency import run_in_threadpool

from ..db import Connection, Session, engine, now, uid
from ..erp_models import WebhookInbox, WebhookSubscription, SyncStream
from . import varejonline as vo
from .client import (
    ERPError,
    ReconnectRequired,
    RetryLater,
    StreamUnavailable,
    VarejonlineClient,
    connection_lock_key,
)
from .storage import persist_page, scope
from .webhook_health import count_receipt, count_rejection

router = APIRouter()
# Dependencies also invalidate derived stock, pricing and financial projections.
EVENTS = {
    "PRODUTOS": ("products", ("products", "inventory_current")),
    "TERCEIROS": ("parties", ("parties",)),
    "TABELAPRECOPRODUTO": ("prices", ("price_lists",)),
    "PEDIDOCOMPRA": ("purchase_orders", ("purchase_orders", "inventory_current")),
    "ORCAMENTO": ("quotes", ("quotes", "inventory_current", "reservations")),
    "PEDIDO": (
        "sales_orders",
        (
            "sales_orders",
            "outbound_movements",
            "receivables",
            "inventory_current",
            "reservations",
        ),
    ),
    "LOTE_PEDIDO": ("sales_batches", ("sales_orders", "outbound_movements")),
    "NOTAFISCAL": ("goods_invoices", ("goods_invoices", "inventory_current")),
    "NOTAFISCALSERVICO": ("service_invoices", ("service_invoices",)),
    "BAIXAPARCELAPAGAR": ("payables", ("payables",)),
    "BAIXAPARCELARECEBER": ("receivables", ("receivables",)),
    "ACAOPROMOCIONAL": ("promotions", ("promotions", "price_lists")),
    "VOUCHERS": ("vouchers", ("vouchers",)),
    "ENTRADA": (
        "inbound_movements",
        (
            "inbound_movements",
            "sales_returns",
            "inventory_current",
            "inventory_history",
            "costs",
        ),
    ),
    "SAIDA": (
        "outbound_movements",
        (
            "outbound_movements",
            "sales_orders",
            "inventory_current",
            "inventory_history",
            "costs",
        ),
    ),
}


class Notification(BaseModel):
    # Provider metadata can grow independently of the four notification hints.
    # Discard unknown fields; only authenticated ERP re-reads supply business data.
    model_config = ConfigDict(extra="ignore")
    object: str = Field(max_length=2048)
    webhookEvent: str = Field(max_length=80)
    eventType: str = Field(max_length=10)
    contractId: UUID


def public_base():
    value = os.getenv("ERP_WEBHOOK_PUBLIC_BASE_URL", "").rstrip("/")
    if not value:
        return None
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ERPError("invalid_webhook_public_base")
    return value


def desired_events(connection, shared=()):
    if connection.provider != "varejonline" or not connection.config.get(
        "webhooks_enabled", True
    ):
        return set()
    enabled = set(connection.config.get("resources", vo.DEFAULT_RESOURCES))
    return {
        event
        for event, (resource, _) in EVENTS.items()
        if resource not in shared
        and (
            resource in enabled
            or (resource == "prices" and "price_lists" in enabled)
            or (resource == "sales_batches" and "sales_orders" in enabled)
        )
    }


def prepare_subscriptions(db, connection, shared=()):
    base = public_base()
    existing = db.scalars(
        select(WebhookSubscription).where(
            WebhookSubscription.connection_id == connection.id
        )
    ).all()
    wanted = desired_events(connection, shared)
    for subscription in existing:
        if subscription.event not in wanted and subscription.status not in (
            "disabled",
            "disabling",
        ):
            subscription.status = "disabling"
            subscription.available_at = now()
        elif (
            base
            and subscription.event in wanted
            and (
                subscription.callback_base != base or subscription.status == "disabled"
            )
        ):
            # Retire an old URL before registering the new one; remote contracts are base-scoped.
            subscription.status = "disabling" if subscription.remote_id else "pending"
            subscription.available_at = now()
    if connection.config.get("retry_webhooks"):
        for subscription in existing:
            if subscription.status == "failed":
                subscription.status = (
                    "pending" if subscription.event in wanted else "disabling"
                )
                subscription.attempts = 0
                subscription.available_at = now()
        from sqlalchemy import update

        db.execute(
            update(WebhookInbox)
            .where(
                WebhookInbox.connection_id == connection.id,
                WebhookInbox.status == "failed",
            )
            .values(status="pending", attempts=0, available_at=now())
        )
        connection.config = {
            k: v for k, v in connection.config.items() if k != "retry_webhooks"
        }
    current = {s.event for s in existing}
    for event in wanted - current if base else ():
        secret = secrets.token_urlsafe(32)
        db.add(
            WebhookSubscription(
                **scope(connection),
                event=event,
                secret_hash=hashlib.sha256(secret.encode()).hexdigest(),
                encrypted_secret=Fernet(os.environ["CREDENTIAL_KEY"].encode())
                .encrypt(secret.encode())
                .decode(),
                callback_base=base,
            )
        )


def resolve_object(event, value):
    """Parse a provider URL into a registry resource and ID; never follow that URL."""
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or parsed.hostname
        not in ("erp.varejonline.com.br", "integrador.varejonline.com.br")
        or parsed.port not in (None, 443)
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("invalid_object_origin")
    path = parsed.path.rstrip("/")
    if event not in EVENTS:
        raise ValueError("unsupported_event")
    name = EVENTS[event][0]
    if name == "prices":
        match = re.fullmatch(
            r"/apps/api/tabelas-preco/([0-9]{1,100})/produtos/([0-9]{1,100})", path
        )
        if not match:
            raise ValueError("invalid_price_object")
        return path, "prices:" + match[1], match[2]
    expected = (
        "lotes-pedidos" if name == "sales_batches" else vo.resource_for(name).path
    )
    # The documented batch API uses lote-pedidos; accept only its two known spellings.
    if name == "sales_batches":
        expected = r"pedidos/lote"
    match = re.fullmatch("/apps/api/" + expected + r"/([0-9]{1,100})", path)
    if not match:
        raise ValueError("event_object_mismatch")
    return path, name, match[1]


def accept_notification(tenant_id, subscription_id, secret, payload):
    with Session.begin() as db:
        db.execute(
            text("SELECT set_config('app.tenant_id', :tenant, true)"),
            {"tenant": tenant_id},
        )
        subscription = db.get(WebhookSubscription, subscription_id)
        supplied_hash = hashlib.sha256(secret.encode()).hexdigest()
        if (
            not subscription
            or subscription.tenant_id != tenant_id
            or not hmac.compare_digest(supplied_hash, subscription.secret_hash)
        ):
            raise HTTPException(404)
        if subscription.status in ("disabled", "disabling"):
            count_receipt(db, subscription, "ignored", 204)
            return
        if (
            subscription.status != "active"
            or subscription.remote_id != str(payload.contractId)
            or subscription.event != payload.webhookEvent
        ):
            raise HTTPException(403, "Contrato inválido")
        allowed_types = (
            ("PUT",)
            if subscription.event.startswith("BAIXAPARCELA")
            else ("POST", "PUT")
        )
        if payload.eventType not in allowed_types:
            raise HTTPException(422, "Tipo de evento não suportado")
        try:
            path, _, _ = resolve_object(payload.webhookEvent, payload.object)
        except (ValueError, TypeError):
            raise HTTPException(422, "Objeto do evento inválido") from None
        connection = db.get(Connection, subscription.connection_id)
        # Configuration removal is authoritative, even before the worker unsubscribes remotely.
        if subscription.event not in desired_events(connection):
            count_receipt(db, subscription, "ignored", 204)
            return
        received = now()
        statement = insert(WebhookInbox).values(
            id=uid(),
            **scope(connection),
            subscription_id=subscription.id,
            object_path=path,
            event_type=payload.eventType,
            payload=payload.model_dump(mode="json"),
            generation=1,
            processed_generation=0,
            status="pending",
            attempts=0,
            received_at=received,
            available_at=received + timedelta(milliseconds=250),
        )
        db.execute(
            statement.on_conflict_do_update(
                index_elements=["subscription_id", "object_path", "event_type"],
                set_={
                    "generation": WebhookInbox.generation + 1,
                    "payload": statement.excluded.payload,
                    "received_at": received,
                    "error": None,
                    "status": case(
                        (WebhookInbox.status == "running", "running"), else_="pending"
                    ),
                    "attempts": case(
                        (WebhookInbox.status == "running", WebhookInbox.attempts),
                        else_=0,
                    ),
                    "available_at": received + timedelta(milliseconds=250),
                },
            )
        )
        subscription.last_received_at = received
        count_receipt(db, subscription, "accepted", 204)


@router.post(
    "/api/v1/webhooks/varejonline/{tenant_id}/{subscription_id}/{secret}",
    status_code=204,
)
async def receive(tenant_id: str, subscription_id: UUID, secret: str, request: Request):
    try:
        return await receive_notification(tenant_id, subscription_id, secret, request)
    except HTTPException as error:
        await run_in_threadpool(
            count_rejection, tenant_id, str(subscription_id), secret, error
        )
        raise


async def receive_notification(
    tenant_id: str, subscription_id: UUID, secret: str, request: Request
):
    if len(tenant_id) > 100:
        raise HTTPException(404)
    if (
        len(secret) > 100
        or request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "application/json"
    ):
        raise HTTPException(415)
    chunks = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > 16384:
            raise HTTPException(413)
        chunks.append(chunk)
    try:
        payload = Notification.model_validate_json(b"".join(chunks))
    except ValidationError:
        raise HTTPException(422, "Notificação inválida") from None
    await run_in_threadpool(
        accept_notification, tenant_id, str(subscription_id), secret, payload
    )
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


def wake_streams(db, connection, names):
    from .adapters import get_adapter

    from .datasets import shared_resources

    adapter = get_adapter(connection.provider)
    for name in set(names) - shared_resources(db, connection.id):
        if not adapter.is_enabled(connection, name):
            continue
        statement = insert(SyncStream).values(
            id=uid(),
            **scope(connection),
            resource=name,
            watermark=None,
            offset=0,
            cursor={},
            rows=0,
            quarantine_count=0,
            status="pending",
            next_poll_at=now(),
        )
        db.execute(
            statement.on_conflict_do_update(
                index_elements=["connection_id", "resource"],
                set_={
                    "next_poll_at": now(),
                    "status": case(
                        (SyncStream.status == "running", "running"), else_="pending"
                    ),
                },
            )
        )


def reconcile_interval(db, connection, resource):
    if resource.name.startswith("prices:"):
        covered_events = ["TABELAPRECOPRODUTO"]
    elif resource.name not in vo.RESOURCES:
        return max(resource.interval, connection.interval_seconds)
    else:
        covered_events = [
            event for event, (name, _) in EVENTS.items() if name == resource.name
        ]
    active = db.scalar(
        select(WebhookSubscription.id).where(
            WebhookSubscription.connection_id == connection.id,
            WebhookSubscription.status == "active",
            WebhookSubscription.event.in_(covered_events),
        )
    )
    return max(
        resource.interval,
        connection.interval_seconds,
        connection.config.get("reconciliation_seconds", 900) if active else 0,
    )


def process_registration(subscription_id, factory):
    with Session() as db:
        subscription = db.get(WebhookSubscription, subscription_id)
        connection_id = subscription.connection_id
        status, remote_id = subscription.status, subscription.remote_id
        event = subscription.event
        base = public_base()
        callback = (
            subscription.callback_base
            + "/api/v1/webhooks/varejonline/"
            + subscription.tenant_id
            + "/"
            + subscription.id
            + "/"
            + Fernet(os.environ["CREDENTIAL_KEY"].encode())
            .decrypt(subscription.encrypted_secret.encode())
            .decode()
        )
    with factory(connection_id) as client:
        if status == "disabling":
            if remote_id:
                client.manage_webhook("DELETE", "webhook/" + str(UUID(remote_id)))
            with Session.begin() as db:
                subscription = db.get(WebhookSubscription, subscription_id)
                connection = db.get(Connection, connection_id)
                subscription.remote_id = None
                subscription.status = (
                    "pending"
                    if base and event in desired_events(connection)
                    else "disabled"
                )
                if base:
                    subscription.callback_base = base
                subscription.attempts = 0
                subscription.error = None
            return
        if status == "active":
            try:
                remote = client.manage_webhook("GET", "webhook/" + str(UUID(remote_id)))
                if (
                    remote.get("url") != callback
                    or remote.get("event") != event
                    or str(remote.get("uuid")) != remote_id
                ):
                    raise ERPError("webhook_contract_drift")
            except StreamUnavailable as error:
                if error.code != "http_404":
                    raise
                with Session.begin() as db:
                    subscription = db.get(WebhookSubscription, subscription_id)
                    subscription.status = "pending"
                    subscription.remote_id = None
                    subscription.available_at = now()
                return
            with Session.begin() as db:
                db.get(WebhookSubscription, subscription_id).available_at = (
                    now() + timedelta(hours=6)
                )
            return
        types = ["PUT"] if event.startswith("BAIXAPARCELA") else ["POST", "PUT"]
        remote_id = client.manage_webhook(
            "POST", "webhook", {"event": event, "types": types, "url": callback}
        )
    with Session.begin() as db:
        subscription = db.get(WebhookSubscription, subscription_id)
        subscription.remote_id = remote_id
        subscription.status = "active"
        subscription.registered_at = now()
        subscription.available_at = now() + timedelta(hours=6)
        subscription.error = None
        subscription.attempts = 0


def process_delivery(inbox_id, factory):
    from .datasets import shared_resources

    with Session.begin() as db:
        inbox = db.scalar(
            select(WebhookInbox).where(WebhookInbox.id == inbox_id).with_for_update()
        )
        generation = inbox.generation
        inbox.status = "running"
        inbox.lease_until = now() + timedelta(minutes=5)
        inbox.attempts += 1
        connection_id = inbox.connection_id
        subscription = db.get(WebhookSubscription, inbox.subscription_id)
        event = subscription.event
        _, name, external_id = resolve_object(event, inbox.payload["object"])
        needs_fetch = name != "sales_batches" and name not in shared_resources(
            db, connection_id
        )
    item = None
    if needs_fetch:
        with factory(connection_id) as client:
            item = client.fetch_one(vo.resource_for(name), external_id)
    with Session.begin() as db:
        inbox = db.get(WebhookInbox, inbox_id)
        connection = db.get(Connection, connection_id)
        if item is not None and name not in shared_resources(db, connection_id):
            resource = vo.resource_for(name)
            if vo.external_key(resource, item) != external_id:
                raise ERPError("webhook_object_identity_mismatch")
            persist_page(db, connection, resource, [item])
        names = list(EVENTS[event][1])
        # Refresh all known price-list children after table/product price notifications.
        if event in ("TABELAPRECOPRODUTO", "ACAOPROMOCIONAL"):
            names += db.scalars(
                select(SyncStream.resource).where(
                    SyncStream.connection_id == connection_id,
                    SyncStream.resource.like("prices:%"),
                )
            ).all()
        wake_streams(db, connection, names)
        inbox.processed_generation = generation
        inbox.status = "pending" if inbox.generation > generation else "completed"
        inbox.processed_at = now()
        inbox.available_at = now()
        inbox.attempts = 0
        inbox.lease_until = None
        inbox.error = None


def fair_candidates(db, query, model, order, limit):
    # One candidate per connection prevents a locked tenant's backlog from filling
    # every slot and starving other tenants, even with multiple worker replicas.
    ranked = query.add_columns(
        order.label("due"),
        func.row_number()
        .over(partition_by=model.connection_id, order_by=(order, model.id))
        .label("rank"),
    ).subquery()
    return db.execute(
        select(ranked.c.id, ranked.c.connection_id)
        .where(ranked.c.rank == 1)
        .order_by(ranked.c.due, ranked.c.id)
        .limit(limit)
    ).all()


def process_one(factory=VarejonlineClient):
    """One management task or notification per call; polling still gets a turn."""
    with Session() as db:
        registration_query = (
            select(WebhookSubscription.id, WebhookSubscription.connection_id)
            .join(Connection, Connection.id == WebhookSubscription.connection_id)
            .where(
                WebhookSubscription.status.in_(("pending", "disabling", "active")),
                WebhookSubscription.available_at <= now(),
                Connection.status == "connected",
                or_(
                    Connection.paused.is_(False),
                    WebhookSubscription.status == "disabling",
                ),
            )
        )
        registration = fair_candidates(
            db,
            registration_query,
            WebhookSubscription,
            WebhookSubscription.available_at,
            50,
        )
        delivery_query = (
            select(WebhookInbox.id, WebhookInbox.connection_id)
            .join(Connection, Connection.id == WebhookInbox.connection_id)
            .join(
                WebhookSubscription,
                WebhookSubscription.id == WebhookInbox.subscription_id,
            )
            .where(
                Connection.status == "connected",
                Connection.paused.is_(False),
                WebhookSubscription.status == "active",
                or_(
                    (WebhookInbox.status == "pending")
                    & (WebhookInbox.available_at <= now()),
                    (WebhookInbox.status == "running")
                    & (WebhookInbox.lease_until < now()),
                ),
            )
        )
        deliveries = fair_candidates(
            db, delivery_query, WebhookInbox, WebhookInbox.received_at, 100
        )
    for is_registration, candidates in ((True, registration), (False, deliveries)):
        for task_id, connection_id in candidates:
            with engine.connect() as guard:
                key = connection_lock_key(connection_id)
                if not guard.scalar(
                    text("SELECT pg_try_advisory_lock(:key)"), {"key": key}
                ):
                    continue
                guard.commit()
                try:
                    # Recheck after acquiring the guard; another worker may have completed the task.
                    with Session() as db:
                        task = db.get(
                            WebhookSubscription if is_registration else WebhookInbox,
                            task_id,
                        )
                        if task.status not in (
                            ("pending", "disabling", "active")
                            if is_registration
                            else ("pending", "running")
                        ):
                            continue
                        if (
                            task.status == "running"
                            and task.lease_until
                            and task.lease_until >= now()
                        ):
                            continue
                        if task.available_at > now():
                            continue
                        current_connection = db.get(Connection, connection_id)
                        if current_connection.status != "connected" or (
                            current_connection.paused
                            and not (is_registration and task.status == "disabling")
                        ):
                            continue
                    try:
                        if is_registration:
                            process_registration(task_id, factory)
                        else:
                            process_delivery(task_id, factory)
                    except Exception as error:
                        with Session.begin() as db:
                            task = db.get(
                                WebhookSubscription
                                if is_registration
                                else WebhookInbox,
                                task_id,
                            )
                            code = (
                                error.code
                                if isinstance(error, ERPError)
                                else type(error).__name__
                            )
                            task.error = code
                            if isinstance(error, RetryLater) and not is_registration:
                                task.attempts = max(0, task.attempts - 1)
                            if not isinstance(error, RetryLater):
                                if is_registration:
                                    task.attempts += 1
                                if task.attempts >= 5 or (
                                    isinstance(error, ReconnectRequired)
                                    or (
                                        isinstance(error, StreamUnavailable)
                                        and error.code == "http_403"
                                    )
                                ):
                                    task.status = "failed"
                            task.available_at = now() + timedelta(
                                seconds=error.seconds
                                if isinstance(error, RetryLater)
                                else min(1800, 30 * 2**task.attempts)
                            )
                            if not is_registration:
                                task.lease_until = None
                                if task.status != "failed":
                                    task.status = "pending"
                            if isinstance(error, ReconnectRequired):
                                db.get(
                                    Connection, connection_id
                                ).status = "reconnect_required"
                    return True
                finally:
                    guard.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
                    guard.commit()
    return False
