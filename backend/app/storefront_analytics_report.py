"""Bounded store reports for consented storefront visits."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import text

from .auth import authorize, identity
from .db import Store, now, tenant_session
from .storefront_analytics_config import enabled
from .storefront_geo import configured as geo_configured

router = APIRouter(prefix="/api/v1")
WINDOW_DAYS = 31

_COHORT = """
WITH cohort AS (
    SELECT id, geo_status, country, region, city
    FROM storefront_visits
    WHERE tenant_id = :tenant AND store_id = :store AND NOT revoked
      AND started_at >= :lower AND started_at < :upper
), activity AS (
    SELECT e.visit_id, e.seq, e.kind, e.active_ms, e.elapsed_ms, e.data
    FROM cohort c JOIN storefront_activity e ON e.visit_id = c.id
    WHERE e.tenant_id = :tenant AND e.store_id = :store
)
"""


def rows(db, scope, query):
    return [dict(row) for row in db.execute(text(_COHORT + query), scope).mappings()]


def report(db, scope):
    funnel = rows(db, scope, """
        , visits AS (
            SELECT c.id, max(active_ms) AS active_ms, max(elapsed_ms) AS elapsed_ms,
              min(seq) FILTER (WHERE kind = 'cart_add') AS add_seq,
              max(seq) FILTER (WHERE kind IN ('whatsapp_cart_summary','whatsapp_cart_drawer')) AS cart_handoff_seq,
              bool_or(kind = 'product_open') AS opened,
              bool_or(kind = 'whatsapp_product') AS product_handoff,
              bool_or(kind IN ('search_used','filter_applied','sort_changed')) AS refined
            FROM cohort c LEFT JOIN activity e ON e.visit_id = c.id GROUP BY c.id
        )
        SELECT count(*) AS visits, count(*) FILTER (WHERE opened) AS opened,
          count(*) FILTER (WHERE add_seq IS NOT NULL) AS cart,
          count(*) FILTER (WHERE cart_handoff_seq IS NOT NULL OR product_handoff) AS whatsapp,
          count(*) FILTER (WHERE cart_handoff_seq IS NOT NULL) AS whatsapp_cart,
          count(*) FILTER (WHERE product_handoff) AS whatsapp_product,
          count(*) FILTER (WHERE cart_handoff_seq > add_seq) AS cart_then_whatsapp,
          count(*) FILTER (WHERE refined) AS refined,
          CASE WHEN count(*) FILTER (WHERE active_ms > 0) >= 3 THEN
            round(percentile_cont(0.5) WITHIN GROUP (ORDER BY active_ms) FILTER (WHERE active_ms > 0))::int
          END AS median_active_ms,
          CASE WHEN count(*) FILTER (WHERE elapsed_ms > 0) >= 3 THEN
            round(percentile_cont(0.5) WITHIN GROUP (ORDER BY elapsed_ms) FILTER (WHERE elapsed_ms > 0))::int
          END AS median_elapsed_ms
        FROM visits
    """)[0]
    timing = rows(db, scope, """
        SELECT CASE WHEN count(DISTINCT visit_id) FILTER (WHERE kind = 'product_detail_time') >= 3 THEN
            round(percentile_cont(0.5) WITHIN GROUP (ORDER BY (data->>'duration_ms')::int)
              FILTER (WHERE kind = 'product_detail_time'))::int END AS median_detail_ms,
          CASE WHEN count(DISTINCT visit_id) FILTER (WHERE kind = 'product_open' AND data ? 'since_filter_ms') >= 3 THEN
            round(percentile_cont(0.5) WITHIN GROUP (ORDER BY (data->>'since_filter_ms')::int)
              FILTER (WHERE kind = 'product_open' AND data ? 'since_filter_ms'))::int END AS median_filter_to_open_ms
        FROM activity
    """)[0]
    products = rows(db, scope, """
        , product_counts AS (
            SELECT CASE WHEN kind = 'whatsapp_product' THEN 'product_open' ELSE kind END AS kind,
              data->>'group' AS product, max(data->>'name') AS label, count(DISTINCT visit_id) AS value
            FROM activity
            WHERE kind IN ('product_open','whatsapp_product','product_scroll_pause','product_initial_view')
            GROUP BY 1, data->>'group'
            UNION ALL
            SELECT 'cart_add', data->>'product', max(concat_ws(' · ', data->>'name', nullif(data->>'variant',''))),
              count(DISTINCT visit_id)
            FROM activity WHERE kind IN ('cart_add', 'cart_quantity') AND (data->>'quantity')::int > (data->>'previous')::int
            GROUP BY data->>'product'
        ), ranked AS (
            SELECT *, row_number() OVER (PARTITION BY kind ORDER BY value DESC, label, product) AS rank
            FROM product_counts
        )
        SELECT kind, label, value FROM ranked WHERE rank <= 8 ORDER BY kind, rank
    """)
    filters = rows(db, scope, """
        SELECT kind, data->>'filter' AS filter, coalesce(data->>'label', data->>'sort') AS label, count(*) AS value
        FROM activity WHERE kind IN ('filter_applied','filter_cleared','sort_changed','search_used','search_cleared')
        GROUP BY 1, 2, 3 ORDER BY value DESC, kind, filter, label LIMIT 12
    """)
    geo = rows(db, scope, """
        SELECT country, region, city, count(*) AS value FROM cohort WHERE geo_status = 'approximate'
        GROUP BY 1,2,3 HAVING count(*) >= 3 ORDER BY value DESC, country, region, city LIMIT 10
    """)
    geo_coverage = rows(db, scope, """
        SELECT count(*) FILTER (WHERE geo_status = 'approximate') AS approximate,
          count(*) FILTER (WHERE geo_status <> 'approximate') AS unknown FROM cohort
    """)[0]
    return dict(summary={**funnel, **timing}, products=products, filters=filters, geo=geo, geo_coverage=geo_coverage)


@router.get("/stores/{store_id}/storefront/analytics")
def storefront_report(
    store_id: str, response: Response, start: date | None = None, end: date | None = None,
    claims=Depends(identity),
):
    response.headers["Cache-Control"] = "private, no-store"
    access = authorize(claims, store_id, "storefront_analytics:read")
    with tenant_session(access, repeatable_read=True) as db:
        store = db.get(Store, access.store_id)
        zone = ZoneInfo(store.timezone)
        today = now().astimezone(zone).date()
        earliest = today - timedelta(days=WINDOW_DAYS - 1)
        result = {"enabled": enabled(store), "today": today, "earliest": earliest}
        if not result["enabled"]:
            return result
        start = start or today - timedelta(days=6)
        end = end or today
        if not earliest <= start <= end <= today:
            raise HTTPException(422, "Escolha um período dos últimos 31 dias.")
        scope = dict(
            tenant=access.tenant_id, store=access.store_id,
            lower=datetime.combine(start, time.min, zone),
            upper=datetime.combine(end + timedelta(days=1), time.min, zone),
        )
        return {**result, "geo_available": geo_configured(), **report(db, scope)}
