"""Single-writer private DuckDB snapshots, with readers serving the prior generation.

Postgres extracts stream through bounded CSV batches rather than row-by-row
DuckDB inserts. Publishing waits only for short reads of the same store.
"""

import csv
import hashlib
import logging
import os
from pathlib import Path
import tempfile
import threading
import time
from uuid import uuid4
from zoneinfo import ZoneInfo

import duckdb
from sqlalchemy import text

from ..db import Session
from ..integrations.datasets import dataset_routes
from .sources import SOURCES

VERSION = "retail-v4"
_registry_lock = threading.Lock()
_locks = {}
writer = threading.RLock()
readers = threading.BoundedSemaphore(2)


def store_lock(tenant, store):
    with _registry_lock:
        return _locks.setdefault((tenant, store), threading.RLock())


def filename(tenant, store):
    root = Path(os.getenv("ANALYTICS_DATA_DIR", "/tmp/franquiliza-analytics"))
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    root.chmod(0o700)
    identity = hashlib.sha256((tenant + ":" + store).encode()).hexdigest()
    return root / f"{VERSION}-{identity}.duckdb"


def connect_readonly(path):
    return duckdb.connect(
        str(path),
        read_only=True,
        config={
            "memory_limit": "128MB",
            "threads": "1",
            "enable_external_access": "false",
        },
    )


def load_table(db, con, directory, name, schema, query, params, remaining):
    con.execute(f"CREATE TABLE {name} ({schema})")  # names/schemas are code constants
    path = directory / (name + ".csv")
    marker = "null-" + uuid4().hex
    count = 0
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", newline="") as output:
        rows = db.execute(text(query), params, execution_options={"yield_per": 500})
        csv_rows = csv.writer(output)
        csv_rows.writerow(rows.keys())
        for row in rows:
            count += 1
            if count > remaining:
                raise ValueError("Analytics snapshot row budget exceeded")
            values = [marker if value is None else str(value) for value in row]
            if any(value is not None and str(value) == marker for value in row):
                raise ValueError("Analytics null marker collision")
            csv_rows.writerow(values)
    try:
        con.execute(
            f"COPY {name} FROM ? (FORMAT CSV, HEADER true, NULL ?)", [str(path), marker]
        )
    finally:
        path.unlink(missing_ok=True)
    return count


def snapshot(tenant, store, force=False, session_factory=None):
    path = filename(tenant, store)
    # Warm requests never rebuild on the request path. The service refresh loop
    # owns freshness; a failed refresh keeps its honest original timestamp.
    if path.exists() and not force:
        return path
    with writer:
        if path.exists() and not force:
            return path
        temporary = path.with_name(path.stem + ".building.duckdb")
        temporary.unlink(missing_ok=True)
        try:
            with (
                (session_factory or Session)() as db,
                tempfile.TemporaryDirectory(
                    prefix="bi-load-", dir=path.parent
                ) as directory,
                duckdb.connect(str(temporary)) as con,
            ):
                temporary.chmod(0o600)
                con.execute("SET memory_limit='128MB'")
                con.execute("SET threads=1")
                db.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                )
                db.execute(text("SET LOCAL statement_timeout='30s'"))
                store_row = (
                    db.execute(
                        text(
                            "SELECT timezone,settings FROM stores WHERE id=:store AND tenant_id=:tenant"
                        ),
                        {"tenant": tenant, "store": store},
                    )
                    .mappings()
                    .one()
                )
                timezone = store_row["timezone"]
                ZoneInfo(timezone)
                basis = store_row["settings"].get("bi_revenue_basis", "legacy_bi_net")
                if basis not in ("legacy_bi_net", "commercial_net"):
                    raise ValueError("Unknown store revenue basis")
                params = {"tenant": tenant, "store": store, "timezone": timezone}
                remaining = int(os.getenv("ANALYTICS_MAX_SOURCE_ROWS", "2000000"))
                for name, (schema, query) in SOURCES.items():
                    remaining -= load_table(
                        db, con, Path(directory), name, schema, query, params, remaining
                    )
                con.execute("""CREATE TABLE bi_dataset_routes(
                    connection_id VARCHAR,resource VARCHAR,source_connection_id VARCHAR)""")
                routes = dataset_routes(db, tenant, store)
                if routes:
                    con.executemany(
                        "INSERT INTO bi_dataset_routes VALUES (?,?,?)",
                        [tuple(row) for row in routes],
                    )
                con.execute("""CREATE TABLE bi_meta(tenant_id VARCHAR,store_id VARCHAR,
                    timezone VARCHAR,revenue_basis VARCHAR,built_at TIMESTAMPTZ)""")
                con.execute(
                    "INSERT INTO bi_meta VALUES (?,?,?,?,current_timestamp)",
                    [tenant, store, timezone, basis],
                )
                from .inventory_materialization import materialize_inventory

                materialize_inventory(
                    con,
                    store_row["settings"].get("inventory_health_policy"),
                    store_row["settings"].get("bi_cost_currency", "BRL"),
                )
                con.execute("ANALYZE")
            with store_lock(tenant, store):
                os.replace(temporary, path)
        except Exception:
            temporary.unlink(missing_ok=True)
            temporary.with_suffix(temporary.suffix + ".wal").unlink(missing_ok=True)
            # No source payloads, SQL parameters or DB exceptions in public errors.
            logging.warning(
                "Analytics snapshot refresh failed; preserving prior snapshot"
            )
            if not path.exists():
                raise
    return path


def freshness(path):
    return {"analytics_stale": time.time() - path.stat().st_mtime > 600}
