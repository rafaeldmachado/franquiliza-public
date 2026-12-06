"""Explicit first business onboarding from the deployment host."""

import argparse
import re
from sqlalchemy import select
from .db import Session, Tenant, Store, Membership

p = argparse.ArgumentParser()
for key in ("subject", "business", "store", "slug", "owner-name"):
    p.add_argument("--" + key, required=True)
a = p.parse_args()
if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", a.slug):
    raise SystemExit("Invalid store slug")
with Session.begin() as db:
    if db.scalar(select(Store).where(Store.slug == a.slug)):
        raise SystemExit("Store already exists; no changes made")
    tenant = Tenant(name=a.business)
    db.add(tenant)
    db.flush()
    store = Store(tenant_id=tenant.id, name=a.store, slug=a.slug)
    db.add(store)
    db.flush()
    db.add(
        Membership(
            tenant_id=tenant.id,
            store_id=store.id,
            subject=a.subject,
            name=a.owner_name,
            role="owner",
        )
    )
print("Business, store and owner membership created")
