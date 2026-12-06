"""Rebuild canonical data from retained source records without calling the ERP.

python -m app.integrations.replay --connection-id UUID [--resource products]
"""

import argparse
from sqlalchemy import select, text
from ..db import Connection, Session, engine
from ..erp_models import SourceRecord
from .adapters import get_adapter
from .client import connection_lock_key
from .storage import persist_page


def replay(connection_id, resource=None):
    count = errors = 0
    with engine.connect() as guard:
        key = connection_lock_key(connection_id)
        if not guard.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}):
            raise RuntimeError("connection_busy")
        guard.commit()
        try:
            cursor = ""
            while True:
                with Session.begin() as db:
                    connection = db.get(Connection, connection_id)
                    if connection is None:
                        raise ValueError("unknown_connection")
                    adapter = get_adapter(connection.provider)
                    query = select(SourceRecord).where(
                        SourceRecord.connection_id == connection_id,
                        SourceRecord.id > cursor,
                    )
                    if resource:
                        query = query.where(SourceRecord.resource == resource)
                    records = db.scalars(
                        query.order_by(SourceRecord.id).limit(200)
                    ).all()
                    if not records:
                        return count, errors
                    cursor = records[-1].id
                    grouped = {}
                    for record in records:
                        grouped.setdefault(record.resource, []).append(record.payload)
                    for name, payloads in grouped.items():
                        rows, quarantined = persist_page(
                            db,
                            connection,
                            adapter.resource_for(name),
                            payloads,
                            force=True,
                        )
                        count += rows
                        errors += quarantined
        finally:
            guard.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
            guard.commit()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection-id", required=True)
    parser.add_argument("--resource")
    args = parser.parse_args()
    count, errors = replay(args.connection_id, args.resource)
    print(f"replayed={count} quarantined={errors}")
