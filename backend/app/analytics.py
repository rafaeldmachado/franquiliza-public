"""Compatibility metrics backed by the same private canonical DuckDB snapshots."""

from datetime import datetime, timezone
import time
from .db import Session
from .bi.snapshot import (
    snapshot as build_snapshot,
    store_lock,
    connect_readonly,
    readers,
)


def snapshot(tenant_id, store_id, force=False):
    return build_snapshot(tenant_id, store_id, force, session_factory=Session)


def dashboard(tenant_id, store_id, start, end, seller=None):
    path = snapshot(tenant_id, store_id)
    with readers, store_lock(tenant_id, store_id), connect_readonly(path) as con:
        return query(con, start, end, seller, path)


def query(con, start, end, seller, path):
    # Restricted views keep salesperson self-access inside the analytical query.
    if seller:
        con.execute(
            "CREATE TEMP VIEW scoped AS SELECT * FROM sales WHERE seller = "
            + "'"
            + seller.replace("'", "''")
            + "'"
        )
    else:
        con.execute("CREATE TEMP VIEW scoped AS SELECT * FROM sales")
    totals = con.execute(
        "SELECT coalesce(sum(amount),0), count(*) FILTER (WHERE amount>0), coalesce(sum(units),0), count(*) FILTER (WHERE customer != '') FROM scoped WHERE day BETWEEN ? AND ?",
        [start, end],
    ).fetchone()
    daily = con.execute(
        "SELECT CAST(day AS VARCHAR),sum(amount) FROM scoped WHERE day BETWEEN ? AND ? GROUP BY day ORDER BY day",
        [start, end],
    ).fetchall()
    sellers = con.execute(
        "SELECT seller,sum(amount),count(*),sum(units) FROM scoped WHERE day BETWEEN ? AND ? GROUP BY seller ORDER BY sum(amount) DESC",
        [start, end],
    ).fetchall()
    revenue, count, units, registered = totals
    return {
        "revenue": revenue,
        "transactions": count,
        "units": units,
        "ticket": revenue / count if count else 0,
        "pa": units / count if count else 0,
        "registration_rate": registered / count if count else 0,
        "daily": [{"date": d, "value": v} for d, v in daily],
        "sellers": [
            {"name": s, "revenue": v, "transactions": n, "units": u}
            for s, v, n, u in sellers
        ],
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "snapshot_at": datetime.fromtimestamp(
            path.stat().st_mtime, timezone.utc
        ).isoformat(),
        "analytics_stale": time.time() - path.stat().st_mtime > 600,
    }
