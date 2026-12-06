"""Explicit demo fixture, never invoked by production startup."""

from datetime import date, timedelta
import json
from pathlib import Path
from sqlalchemy import select
from .db import (
    Base,
    engine,
    Session,
    Tenant,
    Store,
    Membership,
    Record,
    StorefrontBrand,
)

Base.metadata.create_all(engine)
with Session.begin() as db:
    if not db.get(Tenant, "demo"):
        db.add(Tenant(id="demo", name="Grupo Machado"))
        db.flush()
        storefront = json.loads((Path(__file__).with_name("config_data") / "demo-store.json").read_text())
        if not db.get(StorefrontBrand, storefront["storefront_brand_id"]):
            storefront["storefront_brand_id"] = None
        db.add(Store(id="alphaville", tenant_id="demo", **storefront))
        db.flush()
        for subject, name, role in [
            ("demo-owner", "Rafael Machado", "owner"),
            ("ana", "Ana Silva", "salesperson"),
            ("bia", "Beatriz Costa", "salesperson"),
            ("clara", "Clara Santos", "salesperson"),
        ]:
            db.add(
                Membership(
                    subject=subject,
                    name=name,
                    role=role,
                    tenant_id="demo",
                    store_id="alphaville",
                )
            )
        for i in range(28):
            for j in range(3):
                db.add(
                    Record(
                        tenant_id="demo",
                        store_id="alphaville",
                        kind="sale",
                        source_id=f"demo-{i}-{j}",
                        data={
                            "date": str(date.today() - timedelta(days=i)),
                            "seller": ["ana", "bia", "clara"][j],
                            "customer": f"customer-{i % 8}",
                            "net": 320 + (i * 137 + j * 97) % 1200,
                            "units": 3 + (i + j) % 5,
                        },
                    )
                )
        products = json.loads((Path(__file__).with_name("config_data") / "demo-products.json").read_text())
        for i, product in enumerate(products):
            db.add(Record(
                tenant_id="demo",
                store_id="alphaville",
                kind="product",
                source_id=f"demo-{i}",
                data=product,
            ))
        db.add(
            Record(
                tenant_id="demo",
                store_id="alphaville",
                kind="target",
                source_id=date.today().strftime("%Y-%m"),
                data={"amount": 85000},
            )
        )
