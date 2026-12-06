from sqlalchemy import select

from .db import Event, Record, Store, uid


def rows(db, a, kind):
    return db.scalars(
        select(Record).where(
            Record.tenant_id == a.tenant_id,
            Record.store_id == a.store_id,
            Record.kind == kind,
        )
    ).all()


def audit(db, a, kind, data, key=None, subject=None):
    e = Event(
        tenant_id=a.tenant_id,
        store_id=a.store_id,
        subject=subject or a.subject,
        kind=kind,
        data={**data, "actor": a.subject},
        idempotency_key=key or uid(),
    )
    db.add(e)
    return e


def wire(r):
    return {"id": r.id, **r.data}


def lock_store(db, a):
    return db.scalar(
        select(Store)
        .where(Store.id == a.store_id, Store.tenant_id == a.tenant_id)
        .with_for_update()
    )
