"""Source freshness is independent of rebuilding the analytical file."""

from datetime import timedelta, timezone

from .presentation import one

RESOURCES = {
    "sales": {"sales_orders", "products", "parties", "sellers"},
    "sellers": {"sales_orders", "products", "parties", "sellers"},
    "inventory": {"products", "sales_orders", "inbound_movements"},
    "customers": {"sales_orders", "parties"},
    "marketing": {"sales_orders", "parties"},
    "purchases": {"purchase_orders", "inbound_movements", "parties"},
    "forecast": {"sales_orders", "products"},
    "working-capital": {"inventory_current", "products", "receivables", "payables"},
    "cash": {"receivables", "payables"},
    "receivables": {"receivables"},
    "payables": {"payables"},
}


def sales_history_through(con):
    """Return the last closed sales date from a successful, clean source sync."""
    coverage = one(
        con,
        """SELECT max(timezone(getvariable('bi_timezone'),last_success_at))::DATE AS day
        FROM bi_streams WHERE connection_id=getvariable('bi_source') AND resource='sales_orders'
        AND quarantine_count=0 AND status NOT IN ('failed','error','paused','backoff','partial','completed_with_errors')""",
    )["day"]
    if coverage is None:
        return None
    errors = one(
        con,
        """SELECT coalesce(sum(errors),0) AS count FROM bi_errors
        WHERE connection_id=getvariable('bi_source') AND resource='sales_orders'""",
    )["count"]
    undated = one(con, "SELECT count(*) AS count FROM s WHERE day IS NULL")["count"]
    return None if errors or undated else coverage - timedelta(days=1)


def source_quality(con, request, meta):
    topics = request.allowed_topics if request.topic == "overview" else [request.topic]
    expected = set().union(*(RESOURCES[topic] for topic in topics))
    if "inventory" in topics:
        expected.add(
            "inventory_history" if request.end < meta["today"] else "inventory_current"
        )
    source = one(
        con,
        """SELECT timezone('UTC',min(last_success_at)) AS last_success_at,
        count(*) AS streams,sum(quarantine_count) AS quarantined,
        count(*) FILTER(WHERE last_success_at IS NULL OR status IN ('failed','error','paused','backoff','partial','completed_with_errors')) AS incomplete,
        count(*) FILTER(WHERE next_poll_at<?) AS overdue
        FROM bi_streams WHERE connection_id=getvariable('bi_source')
        AND list_contains(CAST(? AS VARCHAR[]),resource)""",
        [meta["now"] - timedelta(minutes=10), sorted(expected)],
    )
    errors = one(
        con,
        """SELECT coalesce(sum(errors),0) AS count FROM bi_errors
        WHERE connection_id=getvariable('bi_source') AND list_contains(CAST(? AS VARCHAR[]),resource)""",
        [sorted(expected)],
    )["count"]
    source["partial"] = (
        source["streams"] < len(expected)
        or bool(source["incomplete"])
        or bool(source["quarantined"])
        or bool(errors)
    )
    source["stale"] = (
        not request.source_connected
        or bool(source["overdue"])
        or not source["last_success_at"]
    )
    if request.topic == "cash":
        bank = one(
            con,
            """SELECT timezone('UTC',max(updated_at)) AS latest FROM bi_finance
            WHERE currency=getvariable('bi_currency') AND kind IN ('bank_transaction','bank_balance')
            AND status IN ('posted','settled','confirmed','reconciled')""",
        )["latest"]
        if bank is not None:
            source["last_success_at"] = bank
            source["stale"] = (
                meta["now"] - bank.replace(tzinfo=timezone.utc)
            ).total_seconds() > 600
    if source["last_success_at"] is not None:
        source["last_success_at"] = source["last_success_at"].replace(
            tzinfo=timezone.utc
        )
    return source
