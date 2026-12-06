"""Bounded health projections: group object-level work before pagination."""

from sqlalchemy import DateTime, and_, case, func, literal, or_, select
from ..erp_models import COMPLETED_WITHOUT_XML, RateLimit
from .adapters import get_adapter
from .client import rate_key
from .datasets import VISIBLE_STREAMS

stream = VISIBLE_STREAMS.c

STREAM_GROUPS = {
    "fiscal_files": ("invoice_xml:", "invoice_cancel_xml:"),
    "price_items": ("prices:",),
}


def status_priority(status, error, quarantine):
    return case(
        (status == "failed", 0),
        (or_(status == "completed_with_errors", error.is_not(None), quarantine > 0), 1),
        (status == "running", 2),
        (status == "partial", 3),
        (status == "pending", 4),
        (status == "completed", 6),
        else_=5,
    )


def page_after(query, rank, key, after, order):
    if not after:
        return query
    if order != "status":
        return query.where(key > after)
    from fastapi import HTTPException

    try:
        priority, value = after.split(":", 1)
        priority = int(priority)
        if priority not in range(7) or not value:
            raise ValueError()
    except (ValueError, TypeError):
        raise HTTPException(422, "Cursor inválido") from None
    return query.where(or_(rank > priority, and_(rank == priority, key > value)))


def page_cursor(row, key, order):
    return f"{row['status_order']}:{row[key]}" if order == "status" else row[key]


def group_filter(group):
    return or_(
        *(
            stream.resource.startswith(prefix, autoescape=True)
            for prefix in STREAM_GROUPS[group]
        )
    )


def stream_retry_at(connection):
    if connection.paused or connection.status != "connected":
        return literal(None, type_=DateTime(timezone=True))
    return case(
        (
            and_(
                ~stream.shared,
                stream.status.in_(("failed", "partial")),
                stream.error.is_not(None),
                get_adapter(connection.provider).enabled_streams(
                    connection, stream.resource
                ),
            ),
            stream.next_poll_at,
        )
    )


def stream_summary(
    db, tenant, store, connection, *, after=None, limit=100, order="resource"
):
    resource = case(
        *((group_filter(group), literal(group)) for group in STREAM_GROUPS),
        else_=stream.resource,
    ).label("resource")
    status = stream.status
    completed = ("completed", "completed_with_errors", COMPLETED_WITHOUT_XML)
    counts = (
        select(
            resource,
            func.count().label("stream_count"),
            func.bool_or(stream.shared).label("shared"),
            func.count().filter(status.in_(completed)).label("completed_count"),
            func.count()
            .filter(status == COMPLETED_WITHOUT_XML)
            .label("without_xml_count"),
            func.count().filter(status == "running").label("running_count"),
            func.count().filter(status == "failed").label("failed_count"),
            func.count()
            .filter(status == "completed_with_errors")
            .label("warning_count"),
            func.count().filter(status == "partial").label("partial_count"),
            func.count()
            .filter(status.not_in((*completed, "running", "failed")))
            .label("pending_count"),
            func.sum(stream.rows).label("rows"),
            func.sum(stream.quarantine_count).label("quarantine_count"),
            func.max(stream.last_success_at).label("last_success_at"),
            func.min(stream_retry_at(connection)).label("next_retry_at"),
            func.min(stream.error).filter(status == "failed").label("failed_error"),
            func.min(stream.error).label("any_error"),
        )
        .where(
            stream.tenant_id == tenant,
            stream.store_id == store,
            stream.connection_id == connection.id,
            get_adapter(connection.provider).enabled_streams(
                connection, stream.resource
            ),
        )
        .group_by(resource)
        .subquery()
    )
    c = counts.c
    summary_status = case(
        (c.failed_count > 0, "failed"),
        (c.running_count > 0, "running"),
        (
            c.pending_count > 0,
            case(
                (or_(c.completed_count > 0, c.partial_count > 0), "partial"),
                else_="pending",
            ),
        ),
        (c.warning_count > 0, "completed_with_errors"),
        else_="completed",
    )
    error = case((c.failed_count > 0, c.failed_error), else_=c.any_error)
    rank = status_priority(summary_status, error, c.quarantine_count)
    query = select(
        c.resource,
        c.stream_count,
        c.shared,
        c.completed_count,
        c.without_xml_count,
        c.running_count,
        c.failed_count,
        c.pending_count,
        c.warning_count,
        c.rows,
        c.quarantine_count,
        c.last_success_at,
        c.next_retry_at,
        summary_status.label("status"),
        error.label("error"),
        rank.label("status_order"),
    )
    query = page_after(query, rank, c.resource, after, order)
    ordering = (rank, c.resource) if order == "status" else (c.resource,)
    entries = [
        dict(row)
        for row in db.execute(query.order_by(*ordering).limit(limit + 1)).mappings()
    ]
    # Job errors survive until the job succeeds; only the shared gate proves an
    # active provider cooldown. Do not mistake old per-file errors for a block.
    gate = db.execute(
        select(RateLimit.blocked_until, func.clock_timestamp().label("clock")).where(
            RateLimit.id == rate_key()
        )
    ).first()
    blocked_until = (
        gate.blocked_until
        if gate and gate.blocked_until and gate.blocked_until > gate.clock
        else None
    )
    return {
        "items": [
            {"id": "summary:" + row["resource"], **row} for row in entries[:limit]
        ],
        "next_cursor": page_cursor(entries[limit - 1], "resource", order)
        if len(entries) > limit
        else None,
        "rate_limit": {"blocked_until": blocked_until},
    }
