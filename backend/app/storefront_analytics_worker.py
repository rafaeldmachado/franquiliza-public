"""Storefront analytics retention and optional daily PostHog counts."""

import logging
import os
from datetime import datetime, time, timezone
from time import monotonic

from posthog import Posthog
from sqlalchemy import text

from .db import Session
from .storefront_analytics_config import POSTHOG_HOSTS

log = logging.getLogger(__name__)


def expire():
    with Session.begin() as db:
        for sql in (
            """DELETE FROM storefront_visits WHERE (tenant_id, store_id, id) IN (
                 SELECT tenant_id, store_id, id FROM storefront_visits
                 WHERE started_at < now() - interval '35 days' ORDER BY started_at LIMIT 500
               )""",
            """DELETE FROM storefront_analytics_limits WHERE (bucket, period) IN (
                 SELECT bucket, period FROM storefront_analytics_limits
                 WHERE (bucket <> 'geo:month' AND period < now() - interval '3 days')
                    OR period < now() - interval '65 days' ORDER BY period LIMIT 1000
               )""",
            "DELETE FROM storefront_analytics_exports WHERE day < current_date - 7",
            """UPDATE storefront_visits SET geo_status = 'unavailable' WHERE (tenant_id, store_id, id) IN (
                 SELECT tenant_id, store_id, id FROM storefront_visits
                 WHERE geo_status = 'pending' AND started_at < now() - interval '5 minutes'
                 ORDER BY started_at LIMIT 500
               )""",
        ):
            db.execute(text(sql))


def claim_counts():
    with Session.begin() as db:
        return db.execute(text("""
            WITH ready AS (
                SELECT export_day AS day, kind, count(*) AS volume
                FROM storefront_activity
                WHERE export_day BETWEEN (now() AT TIME ZONE 'UTC')::date - 3
                    AND (now() AT TIME ZONE 'UTC')::date - 2
                  AND kind <> 'presence'
                GROUP BY export_day, kind
                HAVING count(DISTINCT (tenant_id, store_id, visit_id)) >= 3
            ), claimed AS (
                INSERT INTO storefront_analytics_exports (day, kind, status)
                SELECT day, kind, 'claimed' FROM ready
                ON CONFLICT DO NOTHING RETURNING day, kind
            )
            SELECT ready.day, ready.kind, ready.volume FROM ready JOIN claimed USING (day, kind)
            ORDER BY ready.day, ready.kind
        """)).all()


def mark(day, kind, status):
    with Session.begin() as db:
        db.execute(text("""
            UPDATE storefront_analytics_exports SET status = :status WHERE day = :day AND kind = :kind
        """), dict(day=day, kind=kind, status=status))


def forward(client, counts, failed):
    for day, kind, volume in counts:
        failed.clear()
        captured = client.capture(
            "storefront_" + kind,
            distinct_id="franquiliza-storefront-daily",
            properties={"count": volume, "utc_day": day.isoformat()},
            timestamp=datetime.combine(day, time.min, timezone.utc),
            disable_geoip=True,
            options={"process_person_profile": False},
        )
        mark(day, kind, "sent" if captured and not failed else "unavailable")


def minimize(message):
    properties = message["properties"]
    message["properties"] = {
        "count": properties["count"], "utc_day": properties["utc_day"], "$geoip_disable": True,
    }
    return message


def posthog_client(key, host, failed):
    return Posthog(
        key, host=host, sync_mode=True, timeout=2, max_retries=0, before_send=minimize,
        on_error=lambda *_: failed.append(True), disable_geoip=True,
        enable_exception_autocapture=False, enable_local_evaluation=False,
    )


def run_analytics_maintenance(stop):
    key = os.getenv("STOREFRONT_POSTHOG_KEY")
    host = os.getenv("STOREFRONT_POSTHOG_HOST")
    failed = []
    client = posthog_client(key, host, failed) if key and host in POSTHOG_HOSTS else None
    try:
        next_export = 0
        while not stop.is_set():
            try:
                expire()
                if client and monotonic() >= next_export:
                    next_export = monotonic() + 3_600
                    forward(client, claim_counts(), failed)
            except Exception as error:
                log.warning("Storefront analytics maintenance failed type=%s", type(error).__name__)
            stop.wait(60)
    finally:
        if client:
            client.shutdown()
