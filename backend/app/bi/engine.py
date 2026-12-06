"""Bounded, scoped queries over private DuckDB snapshots; never accepts client SQL."""

from datetime import datetime, timezone
from decimal import localcontext
import threading
import time
from zoneinfo import ZoneInfo

from ..db import Session
from ..integrations.datasets import dataset_routes
from .contracts import ReportRequest
from .presentation import one, serializable
from .quality import source_quality
from .snapshot import snapshot, readers, store_lock, connect_readonly


class AnalyticsBusy(Exception):
    pass


def scope(con, request, meta):
    variables = {
        "source": request.connection_id,
        "currency": request.currency,
        "cost_currency": request.reference_cost_currency,
        "start": request.start,
        "end": request.end,
        "today": meta["today"],
        "inventory_date": meta["today"]
        if request.topic == "working-capital"
        else request.end,
        "seller_ids": request.seller_ids,
        "basis": meta["revenue_basis"],
        "search": request.search,
        "facet": request.facet,
        "unit": request.unit,
        "timezone": meta["timezone"],
        "assignment_seed": request.assignment_seed,
        "profile_fields": request.profile_dimensions,
        "count_units": request.count_units,
        "cooldown": request.cooldown,
        "actual_now": meta["actual_now"],
        "contact_pause": request.contact_pause,
    }
    for name, value in variables.items():
        # Names are code constants; values use driver binding, including lists.
        con.execute(f"SET VARIABLE bi_{name}=?", [value])
    con.execute("""CREATE TEMP VIEW all_sales AS SELECT *,
        CASE WHEN getvariable('bi_basis')='commercial_net' THEN commercial_net ELSE adjusted_net END AS revenue
        FROM bi_sales d WHERE connection_id=getvariable('bi_source')
        AND currency=getvariable('bi_currency')
        AND (getvariable('bi_seller_ids') IS NULL
             OR list_contains(CAST(getvariable('bi_seller_ids') AS VARCHAR[]), seller_id))""")
    con.execute("CREATE TEMP VIEW s AS SELECT * FROM all_sales WHERE NOT canceled")
    con.execute(
        "CREATE TEMP VIEW sellers_source AS SELECT * FROM bi_sellers WHERE connection_id=getvariable('bi_source')"
    )
    con.execute("""CREATE TEMP VIEW p AS SELECT * FROM bi_products
        WHERE connection_id=getvariable('bi_source')""")
    con.execute("""CREATE TEMP VIEW l AS SELECT d.* EXCLUDE(unit),
        coalesce(nullif(d.unit,''),p.unit) AS unit,
        CASE WHEN list_contains(CAST(getvariable('bi_count_units') AS VARCHAR[]),upper(coalesce(nullif(d.unit,''),p.unit)))
            THEN 'ITEM_COMERCIAL' ELSE coalesce(nullif(d.unit,''),p.unit) END AS analysis_unit FROM bi_lines d
        JOIN s ON s.id=d.document_id AND s.connection_id=d.connection_id
        LEFT JOIN p ON p.external_id=d.product_id AND p.resource=d.product_resource""")
    con.execute("""CREATE TEMP VIEW demand_lines AS SELECT d.document_id,d.product_id,
        d.product_resource,d.day,d.quantity,coalesce(nullif(d.unit,''),p.unit) AS unit
        FROM bi_lines d JOIN bi_sales sale ON sale.id=d.document_id AND NOT sale.canceled
        LEFT JOIN p ON p.external_id=d.product_id AND p.resource=d.product_resource
        WHERE sale.connection_id=getvariable('bi_source') AND sale.currency=getvariable('bi_currency')""")
    con.execute("""CREATE TEMP VIEW parties AS SELECT * FROM bi_parties
        WHERE connection_id=getvariable('bi_source')""")
    con.execute("""CREATE TEMP VIEW stock AS SELECT * EXCLUDE(position) FROM (
        SELECT i.*,p.name,p.sku,p.unit,p.reference_cost,p.tracking_mode,p.active,
        p.variants,p.classifications,
        row_number() OVER(PARTITION BY i.connection_id,i.product_id,i.location_id
        ORDER BY coalesce(i.as_of,i.observed_on) DESC,
        CASE WHEN i.kind='operational_current' THEN 0 ELSE 1 END,i.id DESC) AS position
        FROM bi_inventory i LEFT JOIN p ON p.external_id=i.product_id AND p.resource='products'
        WHERE i.connection_id=getvariable('bi_source')
        AND coalesce(i.as_of,i.observed_on)<=getvariable('bi_inventory_date')
        ) ranked WHERE position=1""")
    con.execute("""CREATE TEMP VIEW o AS SELECT * FROM bi_obligations
        WHERE connection_id=getvariable('bi_source') AND currency=getvariable('bi_currency')
        AND status NOT IN ('canceled','cancelled','void')""")
    con.execute("""CREATE TEMP VIEW r AS SELECT r.* FROM bi_receipts r JOIN o
        ON o.id=r.obligation_id AND o.connection_id=r.connection_id""")
    con.execute("""CREATE TEMP VIEW purchases AS SELECT * FROM bi_purchases
        WHERE connection_id=getvariable('bi_source') AND currency=getvariable('bi_currency')
        AND status NOT IN ('canceled','cancelled','void')""")


def query(con, request):
    # Import lazily so report definitions remain independent of service startup.
    from .queries import REPORTS, overview
    from .headlines import headlines

    meta = one(
        con,
        "SELECT tenant_id,store_id,timezone,revenue_basis,timezone('UTC',built_at) AS built_at FROM bi_meta",
    )
    meta["built_at"] = meta["built_at"].replace(tzinfo=timezone.utc)
    if (meta["tenant_id"], meta["store_id"]) != (request.tenant_id, request.store_id):
        raise ValueError("Analytics scope mismatch")
    actual_now = datetime.now(ZoneInfo(meta["timezone"]))
    now = (
        request.reference_at.astimezone(ZoneInfo(meta["timezone"]))
        if request.reference_at
        else actual_now
    )
    meta["today"], meta["now"], meta["actual_now"] = now.date(), now, actual_now
    if request.headlines_only:
        request = request.model_copy(
            update={
                "start": now.date().replace(day=1),
                "end": now.date(),
            }
        )
    scope(con, request, meta)
    source = source_quality(con, request, meta)
    undated = one(con, "SELECT count(*) AS count FROM s WHERE day IS NULL")["count"]
    if undated:
        source["partial"] = True
    meta["source_success_at"] = source["last_success_at"]
    if request.headlines_only:
        result = headlines(con, request, meta)
    else:
        result = (
            overview(con, request, meta)
            if request.topic == "overview"
            else REPORTS[request.topic](con, request, meta)
        )
        if request.topic == "customers":
            from .customers import known_cohort

            result["known_cohort"] = known_cohort(con, request.start, request.end)
    result["meta"] = {
        "topic": request.topic,
        "start": request.start,
        "end": request.end,
        "currency": request.currency,
        "timezone": meta["timezone"],
        "snapshot_at": meta["built_at"],
        "source_success_at": source["last_success_at"],
        "stale": (now - meta["built_at"]).total_seconds() > 600 or source["stale"],
        "partial": source["partial"],
        "revenue_basis": meta["revenue_basis"],
        "scope": "self" if request.seller_ids is not None else "store",
        "connection_id": request.connection_id,
        "reference_at": request.reference_at,
        "fixture": request.reference_at is not None,
    }
    if request.seller_ids == []:
        result["notes"].append(
            "Nenhum representante ERP está vinculado ao seu usuário nesta origem."
        )
    return serializable(result)


def dashboard(request: ReportRequest):
    if not readers.acquire(timeout=2):
        raise AnalyticsBusy("Analytics ocupado; tente novamente")
    started = time.monotonic()
    try:
        path = snapshot(request.tenant_id, request.store_id)
        with (
            store_lock(request.tenant_id, request.store_id),
            connect_readonly(path) as con,
        ):
            with Session() as db:
                routes = dataset_routes(db, request.tenant_id, request.store_id)
            if [tuple(row) for row in routes] != con.execute(
                "SELECT * FROM bi_dataset_routes ORDER BY connection_id,resource"
            ).fetchall():
                raise AnalyticsBusy("Aguardando atualização da origem compartilhada")
            timer = threading.Timer(5, con.interrupt)
            timer.daemon = True
            timer.start()
            try:
                with localcontext() as decimals:
                    decimals.prec = 50
                    result = query(con, request)
            finally:
                timer.cancel()
                timer.join()
        result["meta"]["query_ms"] = round((time.monotonic() - started) * 1000, 1)
        return result
    finally:
        readers.release()
