"""Scope-verified callback counters; never retain request bodies or secrets."""

import hashlib
import hmac
import logging
from sqlalchemy import select, text, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from ..db import Session, now
from ..erp_models import WebhookReceiptCounter as Counter, WebhookSubscription

log = logging.getLogger(__name__)
REJECTIONS = {
    (422, "Notificação inválida"): "invalid_notification",
    (422, "Objeto do evento inválido"): "invalid_object",
    (422, "Tipo de evento não suportado"): "invalid_event_type",
    (403, "Contrato inválido"): "contract_mismatch",
    (415, None): "unsupported_media_type",
    (413, None): "body_too_large",
}


def count_receipt(db, subscription, outcome, status):
    # Keep monitoring failures from rolling back the durable notification inbox.
    try:
        with db.begin_nested():
            statement = insert(Counter).values(
                tenant_id=subscription.tenant_id,
                store_id=subscription.store_id,
                connection_id=subscription.connection_id,
                subscription_id=subscription.id,
                outcome=outcome,
                http_status=status,
                count=1,
                first_received_at=now(),
                last_received_at=now(),
            )
            db.execute(
                statement.on_conflict_do_update(
                    index_elements=["subscription_id", "outcome"],
                    set_={
                        "count": Counter.count + 1,
                        "last_received_at": func.greatest(
                            Counter.last_received_at,
                            statement.excluded.last_received_at,
                        ),
                    },
                )
            )
    except SQLAlchemyError:
        log.warning("ERP webhook monitoring unavailable")


def count_rejection(tenant, subscription_id, secret, error):
    outcome = REJECTIONS.get((error.status_code, error.detail)) or {
        415: "unsupported_media_type",
        413: "body_too_large",
    }.get(error.status_code)
    if not outcome:
        return
    try:
        with Session.begin() as db:
            db.execute(
                text("SELECT set_config('app.tenant_id',:tenant,true)"),
                {"tenant": tenant},
            )
            subscription = db.get(WebhookSubscription, subscription_id)
            if (
                not subscription
                or subscription.tenant_id != tenant
                or not hmac.compare_digest(
                    subscription.secret_hash,
                    hashlib.sha256(secret.encode()).hexdigest(),
                )
            ):
                return
            count_receipt(db, subscription, outcome, error.status_code)
    except SQLAlchemyError:
        log.warning("ERP webhook monitoring unavailable")


def traffic(rows):
    accepted = [r for r in rows if r.outcome == "accepted"]
    rejected = [r for r in rows if r.http_status >= 400]
    latest_rejection = max(rejected, key=lambda r: r.last_received_at, default=None)
    return {
        "received": sum(r.count for r in rows),
        "accepted": sum(r.count for r in accepted),
        "rejected": sum(r.count for r in rejected),
        "ignored": sum(r.count for r in rows if r.outcome == "ignored"),
        "since": min((r.first_received_at for r in rows), default=None),
        "last_attempt_at": max((r.last_received_at for r in rows), default=None),
        "last_accepted_at": max((r.last_received_at for r in accepted), default=None),
        "last_rejected_at": latest_rejection.last_received_at
        if latest_rejection
        else None,
        "last_rejection_code": latest_rejection.outcome if latest_rejection else None,
        "last_rejection_status": latest_rejection.http_status
        if latest_rejection
        else None,
    }


def webhook_report(db, tenant, store, connection):
    import os
    from collections import defaultdict
    from ..erp_models import WebhookInbox

    def scope(model):
        return (
            model.tenant_id == tenant,
            model.store_id == store,
            model.connection_id == connection,
        )

    subscriptions = db.scalars(
        select(WebhookSubscription)
        .where(*scope(WebhookSubscription))
        .order_by(WebhookSubscription.event)
    ).all()
    counters = db.scalars(select(Counter).where(*scope(Counter))).all()
    by_subscription = defaultdict(list)
    for counter in counters:
        by_subscription[counter.subscription_id].append(counter)
    pending = WebhookInbox.status.in_(("pending", "running"))
    processing = (
        db.execute(
            select(
                WebhookInbox.subscription_id,
                func.count().filter(WebhookInbox.status == "pending").label("pending"),
                func.count().filter(WebhookInbox.status == "running").label("running"),
                func.count().filter(WebhookInbox.status == "failed").label("failed"),
                func.max(WebhookInbox.processed_at).label("last_processed_at"),
                func.min(WebhookInbox.received_at)
                .filter(pending)
                .label("oldest_pending_at"),
                func.min(WebhookInbox.available_at)
                .filter(
                    (WebhookInbox.status == "pending") & WebhookInbox.error.is_not(None)
                )
                .label("next_retry_at"),
                func.min(WebhookInbox.error)
                .filter(WebhookInbox.status.in_(("pending", "running", "failed")))
                .label("error"),
            )
            .where(*scope(WebhookInbox))
            .group_by(WebhookInbox.subscription_id)
        )
        .mappings()
        .all()
    )
    states = {r["subscription_id"]: dict(r) for r in processing}
    queue = db.execute(
        select(WebhookInbox.status, func.count())
        .where(*scope(WebhookInbox))
        .group_by(WebhookInbox.status)
    ).all()
    return {
        "configured": bool(os.getenv("ERP_WEBHOOK_PUBLIC_BASE_URL")),
        "subscriptions": [
            {
                "id": s.id,
                "event": s.event,
                "status": s.status,
                "error": s.error,
                "registered_at": s.registered_at,
                "last_received_at": s.last_received_at,
                "traffic": traffic(by_subscription[s.id]),
                "processing": {
                    k: v
                    for k, v in states.get(s.id, {}).items()
                    if k != "subscription_id"
                },
            }
            for s in subscriptions
        ],
        "inbox": dict(queue),
        "traffic": traffic(counters),
    }
