"""Durable counters shared by API processes and restarts."""

from sqlalchemy import text


def spend(db, bucket, period, limit, count=1):
    if count > limit:
        return False
    return db.scalar(
        text("""
            INSERT INTO storefront_analytics_limits (bucket, period, count)
            VALUES (:bucket, :period, :count)
            ON CONFLICT (bucket, period) DO UPDATE
            SET count = storefront_analytics_limits.count + EXCLUDED.count
            WHERE storefront_analytics_limits.count <= :limit - EXCLUDED.count
            RETURNING count
        """),
        dict(bucket=bucket, period=period, count=count, limit=limit),
    ) is not None
