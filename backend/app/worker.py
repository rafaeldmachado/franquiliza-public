"""PostgreSQL-backed ERP queue: bounded jobs, page commits and per-connection locks.

Bounded worker slots parallelize connections. PostgreSQL SKIP LOCKED, leases and
session advisory locks serialize each account and provide crash recovery.
"""

import logging
import os
import random
import signal
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event

from sqlalchemy import case, exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert

from .bank_balance_sync import sync_one as sync_bank_balances
from .db import Connection, Job, Session, engine, now, uid
from .erp_models import COMPLETED_WITHOUT_XML, RateLimit, SyncStream
from .integrations.adapters import get_adapter
from .integrations.client import (
    ERPError,
    ReconnectRequired,
    RetryLater,
    StreamUnavailable,
    connection_lock_key,
    rate_key,
)
from .integrations.datasets import shared_resources
from .integrations.storage import digest, persist_page, scope
from .integrations.user_roster import publish_roster, stage_roster
from .integrations.varejonline import USER_ROSTER
from .storefront_index import queue_if_inventory_scope_changed, refresh_one_catalog
from .storefront_monitoring import run_monitoring, settings as monitoring_settings

log = logging.getLogger(__name__)
STOPPING = False
MONITORING_STOP = Event()
LEASE_SECONDS = 300


def fiscal_files(resource):
    return or_(
        resource.startswith("invoice_xml:", autoescape=True),
        resource.startswith("invoice_cancel_xml:", autoescape=True),
    )


def eligible_job():
    return or_(
        (Job.status == "pending") & (Job.available_at <= now()),
        (Job.status == "running") & (Job.lease_until < now()),
    )


def enabled_resources(connection):
    return tuple(
        connection.config.get(
            "resources", get_adapter(connection.provider).default_resources
        )
    )


def is_enabled(connection, name):
    return get_adapter(connection.provider).is_enabled(connection, name)


def schedule():
    with Session.begin() as db:
        connections = db.scalars(
            select(Connection)
            .where(Connection.paused.is_(False), Connection.status == "connected")
            .with_for_update(skip_locked=True)
        ).all()
        for connection in connections:
            adapter = get_adapter(connection.provider)
            from .integrations.webhooks import prepare_subscriptions

            shared = shared_resources(db, connection.id)
            prepare_subscriptions(db, connection, shared)
            seed = []
            configured = tuple(
                name for name in enabled_resources(connection) if name not in shared
            )
            existing = set(
                db.scalars(
                    select(SyncStream.resource).where(
                        SyncStream.connection_id == connection.id,
                        SyncStream.resource.in_(configured),
                    )
                )
            )
            for name in configured:
                # Reject unsupported provider names/configurations rather than execute arbitrary paths.
                adapter.resource_for(name)
                if name in existing:
                    continue
                seed.append(
                    dict(
                        id=uid(),
                        **scope(connection),
                        resource=name,
                        offset=0,
                        rows=0,
                        quarantine_count=0,
                        cursor={},
                        status="pending",
                        next_poll_at=now(),
                    )
                )
            if seed:
                db.execute(
                    insert(SyncStream)
                    .values(seed)
                    .on_conflict_do_nothing(
                        index_elements=["connection_id", "resource"]
                    )
                )
            streams = db.scalars(
                select(SyncStream)
                .where(
                    SyncStream.connection_id == connection.id,
                    SyncStream.next_poll_at <= now(),
                    SyncStream.status.in_(
                        [
                            "pending",
                            "partial",
                            "completed",
                            "completed_with_errors",
                            "failed",
                        ]
                    ),
                    adapter.enabled_streams(connection, SyncStream.resource),
                    SyncStream.resource.not_in(shared),
                    ~exists(
                        select(Job.id).where(
                            Job.connection_id == connection.id,
                            Job.resource == SyncStream.resource,
                            Job.status.in_(["pending", "running"]),
                        )
                    ),
                )
                .order_by(
                    case((fiscal_files(SyncStream.resource), 1), else_=0),
                    SyncStream.next_poll_at,
                    SyncStream.id,
                )
                .limit(100)
            ).all()
            for stream in streams:
                # The connection row lock serializes schedulers. The unique partial
                # index also protects against API retries and competing enqueue paths.
                statement = insert(Job).values(
                    id=uid(),
                    connection_id=connection.id,
                    resource=stream.resource,
                    status="pending",
                    attempts=0,
                    rows=0,
                    available_at=now(),
                )
                db.execute(
                    statement.on_conflict_do_nothing(
                        index_elements=["connection_id", "resource"],
                        index_where=text("status IN ('pending','running')"),
                    )
                )


def initial_watermark(connection):
    raw = connection.config.get("initial_since", "1900-01-01T00:00:00+00:00")
    result = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ERPError("initial_since_requires_timezone")
    return result.astimezone(timezone.utc)


def sync_job(job_id, client_factory=None):
    with Session.begin() as db:
        job = db.get(Job, job_id)
        connection = db.get(Connection, job.connection_id)
        adapter = get_adapter(connection.provider)
        if not job.resource:
            # Upgrade old/manual whole-connection jobs to independently scheduled streams.
            job.status = "completed"
            job.finished_at = now()
            job.lease_until = None
            return
        can_share = job.resource in adapter.shareable_resources
        if not is_enabled(connection, job.resource) or (
            can_share and job.resource in shared_resources(db, connection.id)
        ):
            job.status = "completed"
            job.finished_at = now()
            job.lease_until = None
            return
        resource = adapter.resource_for(job.resource)
        stream = db.scalar(
            select(SyncStream).where(
                SyncStream.connection_id == connection.id,
                SyncStream.resource == resource.name,
            )
        )
        if stream and stream.status == COMPLETED_WITHOUT_XML:
            # A queued job can survive the conversion of an earlier terminal response.
            job.status = "completed"
            job.finished_at = now()
            job.lease_until = None
            job.error = None
            return
        if not stream:
            stream = SyncStream(**scope(connection), resource=resource.name)
            db.add(stream)
            db.flush()
        if not stream.cycle_started_at:
            stream.cycle_started_at = now()
            stream.offset = 0
            stream.cursor = {}
            stream.rows = 0
            stream.quarantine_count = 0
            stream.last_page_hash = None
        stream.status = "running"
        stream.error = None
        connection_id, stream_id = connection.id, stream.id
    pages = max(1, min(100, int(os.getenv("ERP_PAGES_PER_JOB", "10"))))
    page_size = max(1, min(300, int(os.getenv("ERP_PAGE_SIZE", "300"))))
    began = time.monotonic()
    with (client_factory or adapter.client)(connection_id) as client:
        for _ in range(pages):
            if STOPPING or time.monotonic() - began > 90:
                break
            with Session() as db:
                connection = db.get(Connection, connection_id)
                stream = db.get(SyncStream, stream_id)
                if (
                    connection.paused
                    or connection.status != "connected"
                    or not is_enabled(connection, resource.name)
                    or (
                        can_share
                        and resource.name in shared_resources(db, connection_id)
                    )
                ):
                    break
                branch_id = connection.branch_id
                watermark = stream.watermark or initial_watermark(connection)
                cursor = stream.cursor
            # No SQL transaction remains open while the ERP is answering.
            page = adapter.fetch_page(
                client, resource, branch_id, watermark, cursor, page_size
            )
            payload = page.items
            page_hash = digest(payload)
            with Session.begin() as db:
                connection = db.get(Connection, connection_id)
                stream = db.get(SyncStream, stream_id)
                job = db.get(Job, job_id)
                if can_share and resource.name in shared_resources(db, connection_id):
                    break
                if payload and stream.last_page_hash == page_hash and not page.complete:
                    raise ERPError("pagination_stalled")
                if resource.name == USER_ROSTER:
                    count, quarantined = stage_roster(db, connection, stream, payload), 0
                    if page.complete:
                        publish_roster(db, connection, stream)
                else:
                    count, quarantined = persist_page(db, connection, resource, payload)
                job.rows += count
                job.lease_until = now() + timedelta(seconds=LEASE_SECONDS)
                stream.rows += count
                stream.quarantine_count += quarantined
                if page.complete:
                    stream.watermark = stream.cycle_started_at - timedelta(minutes=5)
                    stream.cycle_started_at = None
                    stream.offset = 0
                    stream.cursor = {}
                    stream.last_page_hash = None
                    if resource.singleton and not payload:
                        stream.status = COMPLETED_WITHOUT_XML
                    elif stream.quarantine_count:
                        stream.status = "completed_with_errors"
                    else:
                        stream.status = "completed"
                    stream.last_success_at = now()
                    from .integrations.webhooks import reconcile_interval

                    stream.next_poll_at = now() + timedelta(
                        seconds=reconcile_interval(db, connection, resource)
                    )
                    job.status = "completed"
                    job.finished_at = now()
                    job.lease_until = None
                    job.error = None
                    connection.checkpoints = {
                        **connection.checkpoints,
                        resource.name: stream.watermark.isoformat(),
                    }
                    # Dashboard freshness covers its three source streams. Restrict
                    # this query so XML discovery cannot grow its memory footprint.
                    states = db.scalars(
                        select(SyncStream).where(
                            SyncStream.connection_id == connection_id,
                            SyncStream.resource.in_(
                                ("products", "sales_orders", "inventory_current")
                            ),
                        )
                    ).all()
                    active = [
                        s
                        for s in states
                        if is_enabled(connection, s.resource)
                        and s.resource
                        in ("products", "sales_orders", "inventory_current")
                    ]
                    if active and all(s.last_success_at for s in active):
                        connection.last_sync = min(s.last_success_at for s in active)
                    if resource.name == "inventory_current":
                        queue_if_inventory_scope_changed(db, connection)
                    return
                # ORM normalization can produce short pages. Advance the requested
                # offset and stop only on an EMPTY page, as the provider documents.
                stream.cursor = page.cursor
                stream.offset = page.cursor.get("offset", stream.offset + len(payload))
                stream.last_page_hash = page_hash
    with Session.begin() as db:
        job = db.get(Job, job_id)
        stream = db.get(SyncStream, stream_id)
        stream.status = "partial"
        stream.next_poll_at = now()
        job.status = "completed"
        job.finished_at = now()
        job.lease_until = None


def fail_job(job_id, error):
    with Session.begin() as db:
        job = db.get(Job, job_id)
        connection = db.get(Connection, job.connection_id)
        stream = db.scalar(
            select(SyncStream).where(
                SyncStream.connection_id == connection.id,
                SyncStream.resource == job.resource,
            )
        )
        code = error.code if isinstance(error, ERPError) else type(error).__name__
        failed_at = now()
        job.error = code
        job.lease_until = None
        if isinstance(error, RetryLater):
            # Rate-limit waits are scheduling delays, not failed import attempts.
            job.attempts = max(0, job.attempts - 1)
            job.status = "pending"
            job.available_at = failed_at + timedelta(
                seconds=error.seconds + random.uniform(0, 2)
            )
        else:
            terminal = job.attempts >= 5 or isinstance(
                error, (ReconnectRequired, StreamUnavailable)
            )
            job.status = "failed" if terminal else "pending"
            if isinstance(error, StreamUnavailable):
                delay = 86400
            elif terminal:
                delay = 3600
            else:
                delay = 30 * 2**job.attempts
            job.available_at = failed_at + timedelta(
                seconds=delay + random.uniform(0, 5)
            )
            job.finished_at = failed_at if terminal else None
            if isinstance(error, ReconnectRequired):
                connection.status = "reconnect_required"
        if stream:
            if job.resource == USER_ROSTER:
                # After an interruption, reconcile from a fresh roster rather than
                # combining old staged users with later pages of a changing list.
                stream.cycle_started_at = None
                stream.cursor = {}
                stream.offset = 0
            stream.status = "failed" if job.status == "failed" else "partial"
            stream.error = code
            stream.next_poll_at = job.available_at
    log.warning("ERP job failed job=%s code=%s", job_id, code)


def tick(client_factory=None):
    with Session() as db:
        if db.scalar(
            select(RateLimit.id).where(
                RateLimit.id == rate_key(),
                RateLimit.blocked_until > func.clock_timestamp(),
            )
        ):
            return False
    schedule()
    from .integrations.webhooks import process_one

    did_work = bool(process_one(client_factory) if client_factory else process_one())
    if STOPPING:
        return did_work
    with Session() as db:
        oldest_per_connection = (
            select(
                Job.id,
                Job.connection_id,
                Job.available_at,
                func.row_number()
                .over(
                    partition_by=Job.connection_id, order_by=(Job.available_at, Job.id)
                )
                .label("rank"),
            )
            .join(Connection)
            .where(
                Connection.paused.is_(False),
                Connection.status == "connected",
                eligible_job(),
            )
            .subquery()
        )
        last_started = (
            select(Job.started_at)
            .where(
                Job.connection_id == oldest_per_connection.c.connection_id,
                Job.started_at.is_not(None),
            )
            .order_by(Job.started_at.desc(), Job.id.desc())
            .limit(1)
            .scalar_subquery()
        )
        candidates = db.execute(
            select(oldest_per_connection.c.id, oldest_per_connection.c.connection_id)
            .where(oldest_per_connection.c.rank == 1)
            .order_by(
                last_started.asc().nulls_first(),
                oldest_per_connection.c.available_at,
                oldest_per_connection.c.id,
            )
            .limit(100)
        ).all()
    for _, connection_id in candidates:
        # This lock survives page/token commits and dies with the worker connection.
        with engine.connect() as guard:
            key = connection_lock_key(connection_id)
            if not guard.scalar(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": key}
            ):
                continue
            guard.commit()
            try:
                with Session.begin() as db:
                    # Decide under the account guard, using durable history so
                    # replicas/restarts cannot repeatedly reset the XML turn.
                    latest = db.scalar(
                        select(Job.resource)
                        .where(
                            Job.connection_id == connection_id,
                            Job.started_at.is_not(None),
                        )
                        .order_by(Job.started_at.desc(), Job.id.desc())
                        .limit(1)
                    )
                    prefer_xml = latest is not None and not latest.startswith(
                        ("invoice_xml:", "invoice_cancel_xml:")
                    )
                    job = db.scalar(
                        select(Job)
                        .where(Job.connection_id == connection_id, eligible_job())
                        .order_by(
                            case(
                                (fiscal_files(Job.resource) == prefer_xml, 0), else_=1
                            ),
                            Job.available_at,
                            Job.id,
                        )
                        .limit(1)
                        .with_for_update(skip_locked=True)
                    )
                    if not job or (
                        job.status != "pending"
                        and not (
                            job.status == "running"
                            and job.lease_until
                            and job.lease_until < now()
                        )
                    ):
                        continue
                    if job.status == "pending" and job.available_at > now():
                        continue
                    job.status = "running"
                    job.started_at = now()
                    job.lease_until = now() + timedelta(seconds=LEASE_SECONDS)
                    job.attempts += 1
                    job_id = job.id
                try:
                    sync_job(job_id, client_factory)
                except Exception as error:
                    fail_job(job_id, error)
                return True
            finally:
                guard.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
                guard.commit()
    return did_work


def stop(*_):
    global STOPPING
    STOPPING = True
    MONITORING_STOP.set()


def run_worker():
    while not STOPPING:
        did_work = False
        try:
            did_work = tick()
        except Exception as error:
            # SQLAlchemy exceptions may contain credential bind parameters.
            log.warning("Worker cycle failed type=%s", type(error).__name__)
        try:
            if not STOPPING:
                did_work = sync_bank_balances() or did_work
        except Exception as error:
            log.warning("Bank balance cycle failed type=%s", type(error).__name__)
        try:
            if not STOPPING:
                did_work = refresh_one_catalog() or did_work
        except Exception as error:
            log.warning("Storefront index cycle failed type=%s", type(error).__name__)
        for _ in range(0 if did_work else 10):
            if STOPPING:
                break
            time.sleep(0.5)


def run():
    from .storefront_analytics_worker import run_analytics_maintenance

    concurrency = max(1, min(4, int(os.getenv("ERP_WORKER_CONCURRENCY", "2"))))
    monitoring = monitoring_settings()
    with ThreadPoolExecutor(
        max_workers=concurrency + bool(monitoring) + 1, thread_name_prefix="fq-worker"
    ) as pool:
        futures = [pool.submit(run_worker) for _ in range(concurrency)]
        pool.submit(run_analytics_maintenance, MONITORING_STOP)
        if monitoring:
            pool.submit(run_monitoring, monitoring, MONITORING_STOP)
        try:
            for future in futures:
                future.result()
        finally:
            MONITORING_STOP.set()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    run()
